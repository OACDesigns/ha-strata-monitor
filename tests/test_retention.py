"""Outage-retention harness for Strata Monitor, run inside the HA container.

Proves the integration's behaviour when the Strata server goes away (host
asleep, network down) and comes back:

  * the lifetime totals -- energy_total, gpu_cost_total, cost_total,
    cost_per_100k_tokens -- stay *available* and keep their last reading
    instead of flipping to "unavailable" and punching holes in the history
  * the connection diagnostic stays available and reports "unreachable"
    (it used to go unavailable itself, so "unreachable" never rendered)
  * every other sensor keeps the coordinator's default behaviour: unavailable
    while a poll is failing
  * the coordinator retains its snapshot across a failed poll, re-bases the
    energy window across the outage (no jump when the server returns), and
    the persisted totals are untouched by the outage
  * recovery writes fresh values with no gap
  * a price-entity update during an outage does not flip sensor
    availability: the price push used to go through
    async_set_updated_data, which forces the poll outcome back to
    "success" and resurrects every non-retained sensor with its stale
    pre-outage reading; electricity price entities update on a ~15-minute
    cadence, which is exactly the flicker period users reported

Part 1 is a pure entity-level check (a fake coordinator, no network): it pins
the exact availability / value semantics of every sensor description.
Part 2 drives the real DataUpdateCoordinator against the mock Strata server,
then swaps its API client for a dead port to simulate the outage.
Part 3 is the price-entity regression: with a price entity configured, a
price push while connected still updates the snapshot and notifies listeners
immediately, while a price push during an outage re-prices the snapshot
without resurrecting availability or accruing energy / cost across the
push -- and the pushed price survives recovery.

Uses synthetic entry ids and throwaway temp config directories, like the
other harnesses.

Run with: docker compose exec homeassistant python3 /tests/test_retention.py
Exit code 0 means every check passed.
"""

import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from types import MappingProxyType

import aiohttp

# Import homeassistant first: its __init__ aliases voluptuous -> probatio,
# exactly as it does before custom integrations load at runtime.
import homeassistant  # noqa: F401

# The integration lives at /config/custom_components inside the HA container;
# this harness only runs there (see tests/README.md).
sys.path.insert(0, "/config")

import custom_components.strata_monitor.coordinator as coord_mod
import custom_components.strata_monitor.sensor as sensor_mod
from custom_components.strata_monitor.api import StrataApi
from custom_components.strata_monitor.const import DOMAIN, TOKENS_PER_COST_UNIT

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import CoreState, Event, State

from custom_components.strata_monitor.coordinator import StrataData, StrataDataUpdateCoordinator
from custom_components.strata_monitor.sensor import StrataSensor

# The mock Strata server shipped with the dev stack.
MOCK_URL = "http://mock-strata:8080"
# A port nothing listens on: every connect is refused immediately, which is
# exactly what an asleep Strata host looks like to the API client.
DEAD_URL = "http://127.0.0.1:1"
# Synthetic config-entry id (HA issues ULIDs; this is a made-up placeholder
# so the fixture carries no real deployment identifiers).
ENTRY = "01ARZ3NDEKTSV4RRFFQ69G5FE"
# Fixed price for the whole run; cost math is asserted against it.
PRICE = 0.25
# One hour of fake time between polls: power[W] * 3600 s / 3_600_000 = kWh.
FAKE_HOUR = 3600.0
# Part three's price-entity fixture: its own synthetic entry id, a price
# entity seeded at 0.30, pushed 0.35 while connected and 0.40 during the
# outage. Every push is asserted against, so the numbers stay visible.
PRICE_ENTRY = "01ARZ3NDEKTSV4RRFFQ69G5FA"
PRICE_ENTITY = "sensor.electricity_price"
PRICE_SEEDED = 0.30
PRICE_PUSH_LIVE = 0.35
PRICE_PUSH_OUTAGE = 0.40

# The sensors whose last reading must survive an outage (sensor.py's contract).
RETAINED = ("energy_total", "gpu_cost_total", "cost_total", "cost_per_100k_tokens")
# A sample of sensors that must NOT be retained: they go unavailable while
# the server is down.
NON_RETAINED = ("gpu_util", "active_requests", "decode_rate", "requests_total")


class FakeClock:
    """Stand-in for the time module; the coordinator only uses monotonic()."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeConfig:
    """hass.config stand-in: the bits Store touches (config_dir, path, components)."""

    def __init__(self, config_dir: str) -> None:
        self.config_dir = config_dir
        self.components: set[str] = set()

    def path(self, *parts: str) -> str:
        return os.path.join(self.config_dir, *parts)


class FakeStates:
    """hass.states stand-in: the coordinator only ever .get()s entity ids
    (the price entity and, when configured, the external power sensor)."""

    def __init__(self) -> None:
        self._states: dict[str, State] = {}

    def get(self, entity_id: str) -> State | None:
        return self._states.get(entity_id)

    def set(self, entity_id: str, state: State) -> None:
        self._states[entity_id] = state


class FakeBus:
    """hass.bus stand-in: listens are no-ops that hand back an unsubscribe.

    async_listen must tolerate keyword arguments: HA's keyed state-change
    tracker passes event_filter= when it registers, and the coordinator's
    price-entity tracking goes through that tracker.
    """

    def async_listen(self, event_type, listener, **kwargs):
        return lambda: None

    def async_listen_once(self, event_type, listener, **kwargs):
        return lambda: None

    def async_fire(self, event_type, **kwargs):
        pass


class FakeHass:
    """Minimal hass for Store + DataUpdateCoordinator: file-backed storage,
    the real event loop for futures/timers, and nothing else."""

    def __init__(self, config_dir: str, loop: asyncio.AbstractEventLoop) -> None:
        self.config = FakeConfig(config_dir)
        self.data: dict = {}
        self.bus = FakeBus()
        self.states = FakeStates()
        self.loop = loop
        self.state = CoreState.running
        self.is_stopping = False
        self.is_running = True

    async def async_add_executor_job(self, target, *args):
        return await self.loop.run_in_executor(None, target, *args)

    def async_create_task(self, coro):
        return self.loop.create_task(coro)

    def async_create_background_task(self, coro, name):
        return self.loop.create_task(coro)


class FakeCoordinator:
    """Just enough coordinator for the entity-level checks: a snapshot slot,
    the last-poll outcome, the currency, and the device registration."""

    def __init__(self) -> None:
        self.data = None
        self.last_update_success = True
        self.currency = "EUR"

    @property
    def device_info(self):
        return {"identifiers": {(DOMAIN, ENTRY)}, "name": "Strata @ fake"}


def make_entry() -> ConfigEntry:
    return ConfigEntry(
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        data={
            "url": MOCK_URL,
            "api_key": None,
            "scan_interval": 3600,  # long interval: no timer fires mid-test
            "cost_per_kwh": PRICE,
            "currency": "EUR",
        },
        disabled_by=None,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id=ENTRY,
        minor_version=1,
        modified_at=None,
        options={},
        pref_disable_new_entities=None,
        pref_disable_polling=None,
        source="user",
        state=ConfigEntryState.LOADED,
        subentries_data=None,
        title=f"Strata @ {MOCK_URL}",
        unique_id=MOCK_URL,
        version=1,
    )


def make_price_entry() -> ConfigEntry:
    """The price-entity variant of make_entry: no fixed price, a price
    entity whose state is the price per kWh, and its own synthetic entry
    id so it cannot collide with parts one and two's storage."""
    return ConfigEntry(
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        data={
            "url": MOCK_URL,
            "api_key": None,
            "scan_interval": 3600,  # long interval: no timer fires mid-test
            "price_entity": PRICE_ENTITY,
            "currency": "EUR",
        },
        disabled_by=None,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id=PRICE_ENTRY,
        minor_version=1,
        modified_at=None,
        options={},
        pref_disable_new_entities=None,
        pref_disable_polling=None,
        source="user",
        state=ConfigEntryState.LOADED,
        subentries_data=None,
        title=f"Strata @ {MOCK_URL}",
        unique_id=MOCK_URL,
        version=1,
    )


def store_path(config_dir: str, entry_id: str) -> str:
    """Where HA's Store writes this entry's totals (no .json suffix)."""
    return os.path.join(config_dir, ".storage", f"{DOMAIN}.{entry_id}")


async def first_refresh(coord, entry):
    """Run the coordinator's first refresh the way HA sets an entry up.

    HA moves the entry to SETUP_IN_PROGRESS for the duration of setup --
    async_config_entry_first_refresh refuses to run in any other state --
    and leaves it LOADED once setup finished.
    """
    object.__setattr__(entry, "state", ConfigEntryState.SETUP_IN_PROGRESS)
    await coord.async_config_entry_first_refresh()
    object.__setattr__(entry, "state", ConfigEntryState.LOADED)


def build_sensors(coordinator, entry_id: str = ENTRY) -> dict[str, StrataSensor]:
    """One StrataSensor per description, keyed by sensor key."""
    return {d.key: StrataSensor(coordinator, entry_id, d) for d in sensor_mod.SENSOR_TYPES}


def price_event(old: float, new: float) -> Event:
    """An EVENT_STATE_CHANGED event carrying a price-entity push -- the
    shape HA's state-change tracker hands the coordinator's callback."""
    return Event(
        EVENT_STATE_CHANGED,
        {
            "entity_id": PRICE_ENTITY,
            "old_state": State(PRICE_ENTITY, str(old)),
            "new_state": State(PRICE_ENTITY, str(new)),
        },
    )


def fixture_data() -> StrataData:
    """A snapshot with known numbers, for the entity-level checks."""
    return StrataData(
        model="test-model",
        model_loaded=True,
        gpu_util=42.0,
        active_requests=2,
        decode_rate=15.0,
        gpu_power_w=200.0,
        prompt_tokens_total=1000,
        output_tokens_total=500,
        energy_kwh=0.5,
        gpu_cost_total=0.10,
        cost_total=0.125,
        tokens_tracked=1500,
    )


async def main():
    failures = []

    def check(name, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
        if not ok:
            failures.append(name)

    # --- 1. entity-level semantics, no network --------------------------------
    fake = FakeCoordinator()
    sensors = build_sensors(fake)

    check(
        "the retained set is exactly the four lifetime totals",
        set(sensor_mod._RETAINED_KEYS) == set(RETAINED),
        str(sorted(sensor_mod._RETAINED_KEYS)),
    )
    check(
        "every retained key exists in SENSOR_TYPES",
        all(k in sensors for k in RETAINED),
    )

    # Phase 1: pre-first-poll -- nothing polled yet, no snapshot.
    for key in RETAINED:
        check(
            f"{key}: available (unknown value) before the first poll",
            sensors[key].available and sensors[key].native_value is None,
            f"available={sensors[key].available} value={sensors[key].native_value!r}",
        )
    check(
        "connection: available before the first poll",
        sensors["connection"].available,
    )
    for key in NON_RETAINED:
        check(
            f"{key}: available (unknown value) before the first poll",
            sensors[key].available and sensors[key].native_value is None,
        )

    # Phase 2: a successful poll lands a snapshot.
    data = fixture_data()
    fake.data = data
    fake.last_update_success = True
    check(
        "energy_total reports the snapshot's energy",
        sensors["energy_total"].available and sensors["energy_total"].native_value == 0.5,
        f"{sensors['energy_total'].native_value!r}",
    )
    check(
        "cost_total reports the snapshot's cost in the entry's currency",
        sensors["cost_total"].native_value == 0.125
        and sensors["cost_total"].native_unit_of_measurement == "EUR",
        f"{sensors['cost_total'].native_value!r} {sensors['cost_total'].native_unit_of_measurement!r}",
    )
    check(
        "gpu_cost_total reports the snapshot's GPU-only cost",
        sensors["gpu_cost_total"].available and sensors["gpu_cost_total"].native_value == 0.10,
        f"{sensors['gpu_cost_total'].native_value!r}",
    )
    expected_ratio = 0.125 * TOKENS_PER_COST_UNIT / 1500
    check(
        "cost_per_100k_tokens divides cost by the tracked tokens",
        math.isclose(sensors["cost_per_100k_tokens"].native_value, expected_ratio, rel_tol=1e-9),
        f"{sensors['cost_per_100k_tokens'].native_value!r}",
    )
    check("connection reads 'connected'", sensors["connection"].native_value == "connected")

    # Phase 3: the poll fails -- the coordinator keeps the snapshot, exactly
    # as DataUpdateCoordinator._async_refresh does (data is never cleared).
    fake.last_update_success = False
    expected_values = {
        "energy_total": 0.5,
        "gpu_cost_total": 0.10,
        "cost_total": 0.125,
        "cost_per_100k_tokens": expected_ratio,
    }
    for key in RETAINED:
        check(
            f"{key}: stays available through the outage with its last value",
            sensors[key].available and sensors[key].native_value == expected_values[key],
            f"available={sensors[key].available} value={sensors[key].native_value!r}",
        )
    check(
        "connection: stays available and reports 'unreachable'",
        sensors["connection"].available and sensors["connection"].native_value == "unreachable",
        f"available={sensors['connection'].available} value={sensors['connection'].native_value!r}",
    )
    for key in NON_RETAINED:
        check(
            f"{key}: goes unavailable during the outage (default behaviour)",
            not sensors[key].available,
            f"available={sensors[key].available}",
        )

    # Phase 4: the server comes back with a fresh snapshot.
    fresh = StrataData(
        model="test-model",
        model_loaded=True,
        gpu_util=55.0,
        active_requests=1,
        decode_rate=20.0,
        gpu_power_w=250.0,
        prompt_tokens_total=2000,
        output_tokens_total=900,
        energy_kwh=0.9,
        gpu_cost_total=0.20,
        cost_total=0.30,
        tokens_tracked=2900,
    )
    fake.data = fresh
    fake.last_update_success = True
    check(
        "recovery: fresh values, everything available again",
        sensors["energy_total"].available
        and sensors["energy_total"].native_value == 0.9
        and sensors["gpu_cost_total"].native_value == 0.20
        and sensors["cost_total"].native_value == 0.30
        and sensors["connection"].native_value == "connected"
        and sensors["gpu_util"].available
        and sensors["gpu_util"].native_value == 55.0,
    )

    # --- 2. coordinator-level outage, real machinery ---------------------------
    loop = asyncio.get_running_loop()
    config_dir = tempfile.mkdtemp(prefix="strata-retention-")
    hass = FakeHass(config_dir, loop)

    # Real HTTP to the mock server; the session factory is the only hass
    # dependency the coordinator has for its API client.
    session = aiohttp.ClientSession()
    coord_mod.async_get_clientsession = lambda hass_arg, **kwargs: session
    # The fake clock replaces the time module *in the coordinator module
    # only*, so energy windows are exact while HTTP still runs on real time.
    clock = FakeClock()
    coord_mod.time = clock

    entry = make_entry()
    try:
        coord = StrataDataUpdateCoordinator(hass, entry)
        await coord.async_restore()
        await first_refresh(coord, entry)

        # Accumulate one hour of energy/cost so the outage has something to retain.
        # The mock's lifetime token counters are integers that tick with
        # real time; give them a moment to move so the priced token window
        # actually accrues between the two polls (production polls are
        # 10-30 s apart, so this only matters for the harness's fast loop).
        await asyncio.sleep(0.25)
        clock.advance(FAKE_HOUR)
        await coord.async_refresh()
        check(
            "the accrual poll succeeded and totals are non-zero",
            coord.last_update_success
            and coord.data.energy_kwh > 0.0
            and coord.data.cost_total is not None
            and coord.data.cost_total > 0.0,
            f"energy={coord.data.energy_kwh!r} cost={coord.data.cost_total!r}",
        )
        energy_before = coord.data.energy_kwh
        gpu_cost_before = coord.data.gpu_cost_total
        cost_before = coord.data.cost_total
        ratio_before = coord.data.cost_total * TOKENS_PER_COST_UNIT / coord.data.tokens_tracked

        # The outage: swap the API client for a port nothing listens on. Every
        # connect is refused at once -- the shape of an asleep Strata host.
        dead_api = StrataApi.create(session, DEAD_URL, None)
        live_api = coord._api
        coord._api = dead_api
        await coord.async_refresh()
        check(
            "the failed poll marks the coordinator unsuccessful",
            not coord.last_update_success,
        )
        check(
            "the failed poll retains the last snapshot (identity preserved)",
            coord.data is not None and coord.data.energy_kwh == energy_before,
            f"energy={coord.data.energy_kwh!r}",
        )
        check(
            "the outage re-bases the energy window (no integration across the gap)",
            coord._last_poll is None,
        )

        # The persisted totals must be untouched by the outage (no save happens
        # while the poll fails).
        with open(store_path(config_dir, ENTRY), encoding="utf-8") as f:
            stored = json.load(f)["data"]
        check(
            "the outage does not touch the persisted totals",
            stored["energy_kwh"] == energy_before
            and stored["gpu_cost_total"] == gpu_cost_before
            and stored["cost_total"] == coord._cost_total,  # raw accumulator (None without a sensor)
            f"stored={stored!r}",
        )

        # Sensors built against the *real* coordinator during the outage.
        outage_sensors = build_sensors(coord)
        for key in RETAINED:
            check(
                f"{key}: available with its last value during the real outage",
                outage_sensors[key].available,
                f"value={outage_sensors[key].native_value!r}",
            )
        check(
            "cost_total kept the exact pre-outage figure",
            outage_sensors["cost_total"].native_value == cost_before,
            f"{outage_sensors['cost_total'].native_value!r}",
        )
        check(
            "gpu_cost_total kept the exact pre-outage figure",
            outage_sensors["gpu_cost_total"].native_value == gpu_cost_before,
            f"{outage_sensors['gpu_cost_total'].native_value!r}",
        )
        check(
            "energy_total kept the exact pre-outage figure",
            outage_sensors["energy_total"].native_value == energy_before,
            f"{outage_sensors['energy_total'].native_value!r}",
        )
        check(
            "cost_per_100k kept the exact pre-outage ratio",
            math.isclose(outage_sensors["cost_per_100k_tokens"].native_value, ratio_before, rel_tol=1e-9),
            f"{outage_sensors['cost_per_100k_tokens'].native_value!r}",
        )
        check(
            "connection reports 'unreachable' during the outage",
            outage_sensors["connection"].available
            and outage_sensors["connection"].native_value == "unreachable",
            f"available={outage_sensors['connection'].available} value={outage_sensors['connection'].native_value!r}",
        )
        for key in NON_RETAINED:
            check(
                f"{key}: unavailable during the outage",
                not outage_sensors[key].available,
            )

        # Recovery: put the live client back and poll again.
        coord._api = live_api
        await coord.async_refresh()
        check(
            "recovery poll succeeds",
            coord.last_update_success and coord.data is not None,
        )
        check(
            "recovery re-bases: no energy was integrated across the outage gap",
            coord.data.energy_kwh == energy_before,
            f"energy={coord.data.energy_kwh!r} (was {energy_before!r})",
        )
        check(
            "connection reads 'connected' again",
            outage_sensors["connection"].native_value == "connected",
        )
        for key in NON_RETAINED:
            check(
                f"{key}: available again after recovery",
                outage_sensors[key].available,
            )

        # The next window accrues normally on top of the retained totals.
        clock.advance(FAKE_HOUR)
        await coord.async_refresh()
        kwh = coord.data.gpu_power_w * FAKE_HOUR / 3_600_000.0
        check(
            "the fresh window accrues energy on top of the retained total",
            math.isclose(coord.data.energy_kwh, energy_before + kwh, rel_tol=1e-9),
            f"energy={coord.data.energy_kwh!r}",
        )
        check(
            "cost accrues on top of the retained total",
            math.isclose(coord.data.cost_total, cost_before + kwh * PRICE, rel_tol=1e-9),
            f"cost={coord.data.cost_total!r}",
        )
        check(
            "gpu_cost accrues on top of the retained total",
            math.isclose(coord.data.gpu_cost_total, gpu_cost_before + kwh * PRICE, rel_tol=1e-9),
            f"gpu_cost={coord.data.gpu_cost_total!r}",
        )
    finally:
        # --- cleanup ---------------------------------------------------------------
        await session.close()
        shutil.rmtree(config_dir)

    # --- 3. price-entity push during an outage, real machinery ---------------------
    # The regression this pins: the price push used to go through
    # async_set_updated_data, which forces last_update_success back to True --
    # resurrecting every non-retained sensor with its stale pre-outage reading
    # on the price entity's ~15-minute update cadence, until the next failed
    # poll flipped them unavailable again. The fix re-prices the snapshot and
    # notifies the listeners directly, leaving the poll outcome alone.
    loop = asyncio.get_running_loop()
    config_dir = tempfile.mkdtemp(prefix="strata-price-")
    hass = FakeHass(config_dir, loop)
    hass.states.set(PRICE_ENTITY, State(PRICE_ENTITY, str(PRICE_SEEDED)))

    # Part two closed its session in its finally; this part gets its own.
    session = aiohttp.ClientSession()
    coord_mod.async_get_clientsession = lambda hass_arg, **kwargs: session
    clock = FakeClock()
    coord_mod.time = clock

    entry = make_price_entry()
    try:
        coord = StrataDataUpdateCoordinator(hass, entry)
        check(
            "the seeded price entity is read at construction",
            coord._price_per_kwh == PRICE_SEEDED,
            f"price={coord._price_per_kwh!r}",
        )
        check(
            "price-entity tracking registers without crashing",
            coord._price_entity_unsub is not None,
        )
        await coord.async_restore()
        await first_refresh(coord, entry)

        # Count listener notifications; polls notify too, so clear the list
        # right before each push to attribute notifications to the push.
        pushes = []

        def listener():
            pushes.append(1)

        coord.async_add_listener(listener)

        # One hour of accrual at the seeded price, so the outage has
        # something to retain. The mock's lifetime token counters are
        # integers that tick with real time; the small sleep lets them
        # move between the two polls (production polls are 10-30 s apart).
        await asyncio.sleep(0.25)
        clock.advance(FAKE_HOUR)
        await coord.async_refresh()
        check(
            "the accrual poll succeeded and totals are non-zero",
            coord.last_update_success
            and coord.data.energy_kwh > 0.0
            and coord.data.gpu_cost_total is not None
            and coord.data.gpu_cost_total > 0.0
            and coord.data.price_per_kwh == PRICE_SEEDED,
            f"energy={coord.data.energy_kwh!r} cost={coord.data.gpu_cost_total!r}",
        )
        energy_before = coord.data.energy_kwh
        gpu_cost_before = coord.data.gpu_cost_total
        cost_before = coord.data.cost_total
        ratio_before = coord.data.cost_total * TOKENS_PER_COST_UNIT / coord.data.tokens_tracked

        # A price push while connected: still re-prices the snapshot and
        # notifies the sensors immediately -- that behaviour must not change.
        pushes.clear()
        coord._async_price_entity_changed(price_event(PRICE_SEEDED, PRICE_PUSH_LIVE))
        check(
            "connected price push re-prices the snapshot immediately",
            coord._price_per_kwh == PRICE_PUSH_LIVE
            and coord.data.price_per_kwh == PRICE_PUSH_LIVE,
            f"price={coord.data.price_per_kwh!r}",
        )
        check(
            "connected price push notifies listeners immediately",
            len(pushes) == 1,
            f"notifications={len(pushes)}",
        )
        check(
            "connected price push keeps the poll outcome successful",
            coord.last_update_success,
        )

        # The outage: swap the API client for a port nothing listens on.
        # Every connect is refused at once -- the shape of an asleep host.
        dead_api = StrataApi.create(session, DEAD_URL, None)
        live_api = coord._api
        coord._api = dead_api
        await coord.async_refresh()
        check(
            "the failed poll marks the coordinator unsuccessful",
            not coord.last_update_success,
        )

        # --- the core regression: a price push during the outage -------------
        pushes.clear()
        coord._async_price_entity_changed(price_event(PRICE_PUSH_LIVE, PRICE_PUSH_OUTAGE))
        check(
            "outage price push does not flip the poll outcome (the regression)",
            not coord.last_update_success,
            f"last_update_success={coord.last_update_success}",
        )
        check(
            "outage price push re-prices the snapshot for the next window",
            coord._price_per_kwh == PRICE_PUSH_OUTAGE
            and coord.data.price_per_kwh == PRICE_PUSH_OUTAGE,
            f"price={coord.data.price_per_kwh!r}",
        )
        check(
            "outage price push still notifies listeners",
            len(pushes) == 1,
            f"notifications={len(pushes)}",
        )
        check(
            "outage price push accrues nothing (no energy or cost from the push)",
            coord.data.energy_kwh == energy_before
            and coord.data.gpu_cost_total == gpu_cost_before,
            f"energy={coord.data.energy_kwh!r} cost={coord.data.gpu_cost_total!r}",
        )
        outage_sensors = build_sensors(coord, PRICE_ENTRY)
        for key in RETAINED:
            check(
                f"{key}: available with its last value after the price push",
                outage_sensors[key].available,
                f"value={outage_sensors[key].native_value!r}",
            )
        check(
            "energy_total kept the exact pre-outage figure after the push",
            outage_sensors["energy_total"].native_value == energy_before,
            f"{outage_sensors['energy_total'].native_value!r}",
        )
        check(
            "gpu_cost_total kept the exact pre-outage figure after the push",
            outage_sensors["gpu_cost_total"].native_value == gpu_cost_before,
            f"{outage_sensors['gpu_cost_total'].native_value!r}",
        )
        check(
            "cost_total kept the exact pre-outage figure after the push",
            outage_sensors["cost_total"].native_value == cost_before,
            f"{outage_sensors['cost_total'].native_value!r}",
        )
        check(
            "cost_per_100k kept the exact pre-outage ratio after the push",
            math.isclose(
                outage_sensors["cost_per_100k_tokens"].native_value, ratio_before, rel_tol=1e-9
            ),
            f"{outage_sensors['cost_per_100k_tokens'].native_value!r}",
        )
        check(
            "connection still reports 'unreachable' after the price push",
            outage_sensors["connection"].available
            and outage_sensors["connection"].native_value == "unreachable",
            f"available={outage_sensors['connection'].available} value={outage_sensors['connection'].native_value!r}",
        )
        for key in NON_RETAINED:
            check(
                f"{key}: stays unavailable through the price push (no resurrection)",
                not outage_sensors[key].available,
                f"available={outage_sensors[key].available}",
            )

        # Recovery: the pushed price must survive (every successful poll
        # copies it onto the snapshot) and price the fresh window.
        coord._api = live_api
        await coord.async_refresh()
        check(
            "recovery poll succeeds",
            coord.last_update_success and coord.data is not None,
        )
        check(
            "recovery re-bases: no energy was integrated across the outage gap",
            coord.data.energy_kwh == energy_before,
            f"energy={coord.data.energy_kwh!r}",
        )
        check(
            "the price pushed during the outage survives recovery",
            coord.data.price_per_kwh == PRICE_PUSH_OUTAGE,
            f"price={coord.data.price_per_kwh!r}",
        )
        # The next window accrues at the price pushed during the outage.
        clock.advance(FAKE_HOUR)
        await coord.async_refresh()
        kwh = coord.data.gpu_power_w * FAKE_HOUR / 3_600_000.0
        check(
            "the fresh window accrues energy on top of the retained total",
            math.isclose(coord.data.energy_kwh, energy_before + kwh, rel_tol=1e-9),
            f"energy={coord.data.energy_kwh!r}",
        )
        check(
            "cost accrues at the price pushed during the outage",
            math.isclose(
                coord.data.gpu_cost_total, cost_before + kwh * PRICE_PUSH_OUTAGE, rel_tol=1e-9
            ),
            f"cost={coord.data.gpu_cost_total!r}",
        )
    finally:
        # --- cleanup ---------------------------------------------------------------
        await session.close()
        shutil.rmtree(config_dir)

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("All checks passed.")


asyncio.run(main())
