"""External power sensor harness for Strata Monitor, run inside the HA container.

Proves the optional whole-computer power sensor (issue #10) costs correctly:

  * with no external sensor, cost_total is the GPU-accrued figure (fallback)
  * with one, the external window feeds cost_total while gpu_cost_total
    stays GPU-only -- the two windows accrue independently
  * external cost accrues only while the model is loaded (a machine that is
    merely switched on is not doing inference); a not-loaded poll re-bases
    the external and token windows instead of integrating across it
  * an outage re-bases both windows: nothing is integrated across the gap
  * an unreadable power reading (unavailable/unknown) accrues nothing but
    does not corrupt the window either
  * without a price, monetary totals stay None -- never fabricated
  * reset zeroes both totals and re-bases both windows
  * the external accumulator persists and restores like the others

Unlike the other harnesses this one uses no network at all: the API client
is swapped for a stub that returns hand-built telemetry snapshots, so the
model-loaded flag, GPU power and token counters are exact fixtures. The
real parser, Store and DataUpdateCoordinator machinery still run.

Run with: docker compose exec homeassistant python3 /tests/test_external_power.py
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
from custom_components.strata_monitor.const import DOMAIN

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import CoreState

# Synthetic entry ids (HA issues ULIDs; these are made-up placeholders).
ENTRY_EXT = "01ARZ3NDEKTSV4RRFFQ69G5FA"  # external sensor configured
ENTRY_NOSENSOR = "01ARZ3NDEKTSV4RRFFQ69G5FB"  # fallback: GPU-only cost
# Synthetic URL of a Strata server: never dialled, the API is stubbed.
# 192.0.2.0/24 is RFC 5735 documentation space.
URL = "http://192.0.2.111:8080"
# Fixed price for the whole run; cost math is asserted against it.
PRICE = 0.25
# GPU power and external power in the fixtures (watts). One hour of fake
# time between polls: power[W] * 3600 s / 3_600_000 = kWh.
GPU_POWER_W = 150.0
EXT_POWER_W = 120.0
FAKE_HOUR = 3600.0
# The external power sensor's entity id (any id works; the coordinator
# only looks it up in hass.states).
POWER_ENTITY = "sensor.computer_power"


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


class FakeBus:
    """hass.bus stand-in: listens are no-ops that hand back an unsubscribe."""

    def async_listen(self, event_type, listener):
        return lambda: None

    def async_listen_once(self, event_type, listener):
        return lambda: None

    def async_fire(self, event_type, **kwargs):
        pass


class FakeState:
    """Minimal stand-in for a State object: _power_from_state reads .state."""

    def __init__(self, state: str) -> None:
        self.state = state


class FakeStates:
    """hass.states stand-in: a tiny registry of pre-set entity states."""

    def __init__(self) -> None:
        self._registry: dict[str, FakeState] = {}

    def set(self, entity_id: str, state: str) -> None:
        self._registry[entity_id] = FakeState(state)

    def get(self, entity_id: str):
        return self._registry.get(entity_id)


class FakeHass:
    """Minimal hass for Store + DataUpdateCoordinator: file-backed storage,
    the real event loop for futures/timers, a state registry for the power
    sensor, and nothing else."""

    def __init__(self, config_dir: str, loop: asyncio.AbstractEventLoop) -> None:
        self.config = FakeConfig(config_dir)
        self.data: dict = {}
        self.bus = FakeBus()
        self.loop = loop
        self.state = CoreState.running
        self.is_stopping = False
        self.is_running = True
        self.states = FakeStates()

    async def async_add_executor_job(self, target, *args):
        return await self.loop.run_in_executor(None, target, *args)

    def async_create_task(self, coro):
        return self.loop.create_task(coro)

    def async_create_background_task(self, coro, name):
        return self.loop.create_task(coro)


class StubApi:
    """Stand-in for StrataApi: hands back hand-built telemetry snapshots.

    The coordinator only calls async_get_telemetry(); returning None is the
    shape of an unreachable server (same as the real client's contract).
    """

    def __init__(self) -> None:
        self.snapshot = None
        self.unreachable = False

    async def async_get_telemetry(self):
        if self.unreachable:
            return None
        return self.snapshot


def snapshot(loaded: bool = True, gpu_power: float = GPU_POWER_W,
             prompt_tokens: int = 1000, output_tokens: int = 500) -> dict:
    """A minimal schema_version-1 telemetry snapshot with exact fixtures."""
    return {
        "schema_version": 1,
        "source": "server-v1",
        "sampled_at": 1_700_000_000.0,
        "instance": {"boot_time": 1_600_000_000.0, "server": "strata",
                     "id": "01ARZ3NDEKTSV4RRFFQ69G5FA", "state": "ready"},
        "model": {"id": "test-model", "loaded": loaded, "context": 8192},
        "work": {"active": 1, "queued": 0, "waiting": 0,
                 "occupied_slots": 1, "slots_effective": 4,
                 "slots_requested": 1, "max_queue": 0, "oldest_queue_s": 0.0,
                 "admission_rejected": 0, "queue_timeouts": 0},
        "rates": {"answer_tok_s": 40.0, "prefill_tok_s": 0.0},
        "devices": [{"name": "GPU 0", "util": 42.0, "mem_used": 8 << 30,
                     "mem_total": 24 << 30, "temp": 55.0, "power": gpu_power}],
        "ram": {"used": 8 << 30, "total": 32 << 30},
        "totals": {"since": 1_600_000_000, "requests": 10,
                   "prompt_tokens": prompt_tokens, "output_tokens": output_tokens},
    }


def make_entry(entry_id: str, power_sensor: str | None = None, priced: bool = True) -> ConfigEntry:
    data = {
        "url": URL,
        "api_key": None,
        "scan_interval": 3600,  # long interval: no timer fires mid-test
        "cost_per_kwh": PRICE if priced else None,
        "currency": "EUR",
    }
    if power_sensor is not None:
        data["power_sensor"] = power_sensor
    return ConfigEntry(
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        data=data,
        disabled_by=None,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id=entry_id,
        minor_version=1,
        modified_at=None,
        options={},
        pref_disable_new_entities=None,
        pref_disable_polling=None,
        source="user",
        state=ConfigEntryState.LOADED,
        subentries_data=None,
        title=f"Strata @ {URL}",
        unique_id=URL,
        version=1,
    )


def store_path(config_dir: str, entry_id: str) -> str:
    """Where HA's Store writes this entry's totals (no .json suffix)."""
    return os.path.join(config_dir, ".storage", f"{DOMAIN}.{entry_id}")


def read_store(config_dir: str, entry_id: str):
    """The persisted payload dict, or None if absent."""
    path = store_path(config_dir, entry_id)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("data")


async def first_refresh(coord, entry):
    """Run the coordinator's first refresh the way HA sets an entry up.

    HA moves the entry to SETUP_IN_PROGRESS for the duration of setup --
    async_config_entry_first_refresh refuses to run in any other state.
    ConfigEntry treats `state` as frozen against direct assignment, so the
    harness writes it the same way HA does internally (object.__setattr__).
    """
    object.__setattr__(entry, "state", ConfigEntryState.SETUP_IN_PROGRESS)
    await coord.async_config_entry_first_refresh()
    object.__setattr__(entry, "state", ConfigEntryState.LOADED)


async def new_coordinator(hass, entry, api):
    """A coordinator wired to the stub API (the real client is never built)."""
    coord = coord_mod.StrataDataUpdateCoordinator(hass, entry)
    coord._api = api
    await coord.async_restore()
    return coord


async def main():
    failures = []

    def check(name, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
        if not ok:
            failures.append(name)

    loop = asyncio.get_running_loop()
    config_dir = tempfile.mkdtemp(prefix="strata-extpower-")
    hass = FakeHass(config_dir, loop)

    # The fake clock replaces the time module *in the coordinator module
    # only*, so the integration windows are exact.
    clock = FakeClock()
    coord_mod.time = clock

    # The coordinator builds its API client in __init__; the session factory
    # is patched so a real client is never created -- the API is stubbed
    # anyway, and the session is closed at the end.
    session = aiohttp.ClientSession()
    coord_mod.async_get_clientsession = lambda hass_arg, **kwargs: session

    # The external sensor reads 120 W for the whole run unless a section
    # says otherwise.
    hass.states.set(POWER_ENTITY, str(EXT_POWER_W))

    # --- 1. no external sensor: cost_total falls back to the GPU figure ----
    api_ns = StubApi()
    api_ns.snapshot = snapshot()
    entry_ns = make_entry(ENTRY_NOSENSOR)
    coord_ns = await new_coordinator(hass, entry_ns, api_ns)
    await first_refresh(coord_ns, entry_ns)
    check(
        "no sensor: first poll re-bases, nothing accrues yet",
        coord_ns.data.gpu_cost_total is None and coord_ns.data.cost_total is None,
        f"gpu={coord_ns.data.gpu_cost_total!r} total={coord_ns.data.cost_total!r}",
    )
    check("no sensor: the external window stays inactive", coord_ns._last_ext_poll is None)
    clock.advance(FAKE_HOUR)
    await coord_ns.async_refresh()
    gpu_kwh = GPU_POWER_W * FAKE_HOUR / 3_600_000.0
    check(
        "no sensor: cost_total is the GPU-accrued figure",
        math.isclose(coord_ns.data.cost_total, gpu_kwh * PRICE, rel_tol=1e-9)
        and math.isclose(coord_ns.data.gpu_cost_total, gpu_kwh * PRICE, rel_tol=1e-9),
        f"gpu={coord_ns.data.gpu_cost_total!r} total={coord_ns.data.cost_total!r}",
    )

    # --- 2. external sensor configured: the two windows accrue independently
    api = StubApi()
    api.snapshot = snapshot()
    entry = make_entry(ENTRY_EXT, power_sensor=POWER_ENTITY)
    coord = await new_coordinator(hass, entry, api)
    await first_refresh(coord, entry)
    check(
        "external: first poll re-bases both windows",
        coord._last_poll is not None and coord._last_ext_poll is not None
        and coord._cost_total is None and coord.data.cost_total is None,
        f"cost={coord.data.cost_total!r} ext_poll={coord._last_ext_poll!r}",
    )

    # The server's lifetime counters move between polls; bump them so the
    # token window has a delta to integrate (1500 tokens).
    api.snapshot["totals"]["prompt_tokens"] = 2000
    api.snapshot["totals"]["output_tokens"] = 1000

    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    ext_kwh = EXT_POWER_W * FAKE_HOUR / 3_600_000.0  # 0.12 kWh
    gpu_kwh = GPU_POWER_W * FAKE_HOUR / 3_600_000.0  # 0.15 kWh
    check(
        "external: the external window feeds cost_total",
        math.isclose(coord._cost_total, ext_kwh * PRICE, rel_tol=1e-9),
        f"cost_total={coord._cost_total!r} (expected {ext_kwh * PRICE!r})",
    )
    check(
        "external: gpu_cost_total stays GPU-only (different figure)",
        math.isclose(coord.data.gpu_cost_total, gpu_kwh * PRICE, rel_tol=1e-9)
        and not math.isclose(coord.data.gpu_cost_total, coord.data.cost_total, rel_tol=1e-9),
        f"gpu={coord.data.gpu_cost_total!r} total={coord.data.cost_total!r}",
    )
    check(
        "external: energy stays GPU-only",
        math.isclose(coord.data.energy_kwh, gpu_kwh, rel_tol=1e-9),
        f"energy={coord.data.energy_kwh!r}",
    )
    # Tokens: baseline was None on the first poll, so this poll sets it --
    # the tracked window starts from zero.
    check(
        "external: token window accrues while the model is loaded",
        coord._last_tokens is not None and coord.data.tokens_tracked == 1500,
        f"tracked={coord.data.tokens_tracked!r} last={coord._last_tokens!r}",
    )

    # --- 3. model not loaded: external cost does not accrue -----------------
    api.snapshot = snapshot(loaded=False)
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "not loaded: no external accrual while the model is down",
        math.isclose(coord._cost_total, ext_kwh * PRICE, rel_tol=1e-9),
        f"cost_total={coord._cost_total!r}",
    )
    check(
        "not loaded: the external window re-bases",
        coord._last_ext_poll is None,
    )
    check(
        "not loaded: the token window re-bases too (cost/tokens cover the same period)",
        coord._last_tokens is None and coord.data.tokens_tracked == 1500,
        f"tracked={coord.data.tokens_tracked!r} last={coord._last_tokens!r}",
    )

    # Back to loaded: the re-based windows need one poll to re-establish.
    api.snapshot = snapshot(loaded=True)
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "reload: first loaded poll re-bases, no accrual across the gap",
        math.isclose(coord._cost_total, ext_kwh * PRICE, rel_tol=1e-9),
        f"cost_total={coord._cost_total!r}",
    )
    check(
        "reload: windows are live again",
        coord._last_ext_poll is not None and coord._last_tokens is not None,
    )

    # --- 4. an unreadable power reading accrues nothing ---------------------
    cost_before = coord._cost_total
    hass.states.set(POWER_ENTITY, "unavailable")
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "unreadable sensor: no accrual, but the window stays live",
        math.isclose(coord._cost_total, cost_before, rel_tol=1e-9)
        and coord._last_ext_poll is not None,
        f"cost_total={coord._cost_total!r}",
    )
    hass.states.set(POWER_ENTITY, str(EXT_POWER_W))
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "unreadable sensor: accrual resumes on the next readable poll",
        math.isclose(coord._cost_total, cost_before + ext_kwh * PRICE, rel_tol=1e-9),
        f"cost_total={coord._cost_total!r}",
    )

    # --- 5. an outage re-bases both windows (no integration across the gap) -
    api.unreachable = True
    await coord.async_refresh()
    check(
        "outage: the poll fails and both windows re-base",
        not coord.last_update_success and coord._last_poll is None and coord._last_ext_poll is None,
    )
    api.unreachable = False
    cost_before = coord._cost_total
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "outage: recovery re-bases instead of integrating the gap",
        math.isclose(coord._cost_total, cost_before, rel_tol=1e-9)
        and coord._last_ext_poll is not None,
        f"cost_total={coord._cost_total!r}",
    )
    clock.advance(FAKE_HOUR)
    await coord.async_refresh()
    check(
        "outage: the fresh window accrues on top of the retained total",
        math.isclose(coord._cost_total, cost_before + ext_kwh * PRICE, rel_tol=1e-9),
        f"cost_total={coord._cost_total!r}",
    )

    # --- 6. no price: monetary totals stay None, never fabricated -----------
    api_np = StubApi()
    api_np.snapshot = snapshot()
    entry_np = make_entry("01ARZ3NDEKTSV4RRFFQ69G5FC", power_sensor=POWER_ENTITY, priced=False)
    coord_np = await new_coordinator(hass, entry_np, api_np)
    await first_refresh(coord_np, entry_np)
    clock.advance(FAKE_HOUR)
    await coord_np.async_refresh()
    check(
        "unpriced: energy accrues but the monetary totals stay unknown",
        coord_np.data.energy_kwh > 0.0
        and coord_np.data.gpu_cost_total is None
        and coord_np.data.cost_total is None,
        f"energy={coord_np.data.energy_kwh!r} gpu={coord_np.data.gpu_cost_total!r} total={coord_np.data.cost_total!r}",
    )

    # --- 7. reset zeroes both totals and re-bases both windows --------------
    await coord.async_reset_totals()
    check(
        "reset: both monetary totals read an honest zero while priced",
        coord._gpu_cost_total == 0.0 and coord._cost_total == 0.0
        and coord.data.gpu_cost_total == 0.0 and coord.data.cost_total == 0.0,
        f"gpu={coord.data.gpu_cost_total!r} total={coord.data.cost_total!r}",
    )
    check(
        "reset: all three windows re-base",
        coord._last_poll is None and coord._last_ext_poll is None and coord._last_tokens is None
        and coord._tracked_tokens == 0,
    )
    persisted = read_store(config_dir, ENTRY_EXT)
    check(
        "reset: the zeros are persisted",
        persisted is not None
        and persisted["gpu_cost_total"] == 0.0
        and persisted["cost_total"] == 0.0,
        str(persisted),
    )

    # --- 8. the external accumulator persists and restores ------------------
    # Rebuild a live coordinator, accrue once, then reload from the store.
    api2 = StubApi()
    api2.snapshot = snapshot()
    coord2 = await new_coordinator(hass, entry, api2)
    await first_refresh(coord2, entry)
    clock.advance(FAKE_HOUR)
    await coord2.async_refresh()
    ext_before = coord2._cost_total
    gpu_before = coord2._gpu_cost_total
    check(
        "persistence: the external accumulator is non-zero after accrual",
        ext_before is not None and ext_before > 0.0 and gpu_before is not None and gpu_before > 0.0,
        f"cost={ext_before!r} gpu={gpu_before!r}",
    )
    # A fresh coordinator over the same entry restores both figures; the
    # windows themselves are not restored, so the first poll re-bases.
    api3 = StubApi()
    api3.snapshot = snapshot()
    coord3 = await new_coordinator(hass, entry, api3)
    check(
        "persistence: reload restores both the external and the GPU totals",
        math.isclose(coord3._cost_total, ext_before, rel_tol=1e-9)
        and math.isclose(coord3._gpu_cost_total, gpu_before, rel_tol=1e-9),
        f"cost={coord3._cost_total!r} gpu={coord3._gpu_cost_total!r}",
    )
    await coord3.async_refresh()  # re-bases both windows
    clock.advance(FAKE_HOUR)
    await coord3.async_refresh()
    check(
        "persistence: the restored windows continue accruing",
        math.isclose(coord3._cost_total, ext_before + ext_kwh * PRICE, rel_tol=1e-9)
        and math.isclose(coord3._gpu_cost_total, gpu_before + gpu_kwh * PRICE, rel_tol=1e-9),
        f"cost={coord3._cost_total!r} gpu={coord3._gpu_cost_total!r}",
    )

    # --- cleanup -------------------------------------------------------------
    await session.close()
    shutil.rmtree(config_dir)

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("All checks passed.")


asyncio.run(main())