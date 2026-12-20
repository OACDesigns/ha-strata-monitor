"""Persistence harness for Strata Monitor's running totals, run inside the HA container.

Proves the energy / cost accumulators survive restarts and entry reloads (the
per-entry HA Store in .storage/) and that the reset button zeroes them and
persists the reset:

  * restore from a missing / existing / corrupt / unreadable store
  * baseline save on the first poll, integration over a fake clock afterwards
  * per-entry store isolation (two Strata servers don't share totals)
  * reload simulation: a fresh coordinator continues from the persisted totals
  * the version-1 store (single GPU-based cost_total) migrates to the
    version-2 shape on load: the figure becomes gpu_cost_total, the new
    cost_total starts unknown, and the migrated store is rewritten
  * the reset button zeroes in-memory totals, pushes them to the sensors,
    persists the zeros, and re-bases both integration windows
  * removing the config entry deletes its store

Uses the real HA Store / StorageManager / DataUpdateCoordinator machinery
against the mock Strata server (http://mock-strata:8080) with a fake config
directory, a fake monotonic clock, and a patched session factory -- so the
persistence, the energy/cost math, and the wiring are exercised end-to-end
without booting all of Home Assistant.

Run with: docker compose exec homeassistant python3 /tests/test_persistence.py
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

import custom_components.strata_monitor as sm_init
import custom_components.strata_monitor.coordinator as coord_mod
from custom_components.strata_monitor.button import StrataResetTotalsButton
from custom_components.strata_monitor.const import DOMAIN, STORAGE_VERSION

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import CoreState
from homeassistant.helpers import issue_registry as issue_registry_mod
from homeassistant.helpers.storage import Store

# The mock Strata server shipped with the dev stack.
MOCK_URL = "http://mock-strata:8080"
# Synthetic config-entry ids (HA issues ULIDs; these are made-up placeholders
# so the fixtures carry no real deployment identifiers).
ENTRY_A = "01ARZ3NDEKTSV4RRFFQ69G5FA"  # main subject: save -> reload -> reset
ENTRY_B = "01ARZ3NDEKTSV4RRFFQ69G5FB"  # isolation: a *different* Strata server
ENTRY_C = "01ARZ3NDEKTSV4RRFFQ69G5FC"  # corrupt store file
ENTRY_D = "01ARZ3NDEKTSV4RRFFQ69G5FD"  # unreadable store path (a directory)
ENTRY_F = "01ARZ3NDEKTSV4RRFFQ69G5FF"  # hand-written version-1 store file
# Fixed price for the whole run; cost math is asserted against it.
PRICE = 0.25
# One hour of fake time between polls: power[W] * 3600 s / 3_600_000 = kWh.
FAKE_HOUR = 3600.0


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


class FakeHass:
    """Minimal hass for Store + DataUpdateCoordinator: file-backed storage,
    the real event loop for futures/timers, and nothing else."""

    def __init__(self, config_dir: str, loop: asyncio.AbstractEventLoop) -> None:
        self.config = FakeConfig(config_dir)
        self.data: dict = {}
        self.bus = FakeBus()
        self.loop = loop
        self.state = CoreState.running
        self.is_stopping = False
        self.is_running = True

    async def async_add_executor_job(self, target, *args):
        return await self.loop.run_in_executor(None, target, *args)

    def async_create_task(self, coro):
        return self.loop.create_task(coro)

    async def async_create_background_task(self, coro, name):
        return self.loop.create_task(coro)


def make_entry(entry_id: str) -> ConfigEntry:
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
        entry_id=entry_id,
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


def read_envelope(config_dir: str, entry_id: str):
    """(envelope, data) from the store file, or (None, None) if absent."""
    path = store_path(config_dir, entry_id)
    if not os.path.exists(path):
        return None, None
    with open(path, encoding="utf-8") as f:
        envelope = json.load(f)
    return envelope, envelope.get("data")


async def first_refresh(coord, entry):
    """Run the coordinator's first refresh the way HA sets an entry up.

    HA moves the entry to SETUP_IN_PROGRESS for the duration of setup --
    async_config_entry_first_refresh refuses to run in any other state --
    and leaves it LOADED once setup finished. ConfigEntry treats `state`
    as frozen against direct assignment, so the harness writes it the same
    way HA does internally (object.__setattr__, see _async_set_state).
    """
    object.__setattr__(entry, "state", ConfigEntryState.SETUP_IN_PROGRESS)
    await coord.async_config_entry_first_refresh()
    object.__setattr__(entry, "state", ConfigEntryState.LOADED)


async def main():
    failures = []

    def check(name, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
        if not ok:
            failures.append(name)

    loop = asyncio.get_running_loop()
    config_dir = tempfile.mkdtemp(prefix="strata-persist-")
    hass = FakeHass(config_dir, loop)

    # --- patches that let the coordinator run against the harness -----------
    # Real HTTP to the mock server; the session factory is the only hass
    # dependency the coordinator has for its API client.
    session = aiohttp.ClientSession()
    coord_mod.async_get_clientsession = lambda hass_arg, **kwargs: session
    # The fake clock replaces the time module *in the coordinator module
    # only*, so energy windows are exact while HTTP still runs on real time.
    clock = FakeClock()
    coord_mod.time = clock

    # --- 1. missing store restores to zero ----------------------------------
    entry_a = make_entry(ENTRY_A)
    coord_a = coord_mod.StrataDataUpdateCoordinator(hass, entry_a)
    await coord_a.async_restore()
    check(
        "missing store restores to zero",
        coord_a._energy_kwh == 0.0
        and coord_a._gpu_cost_total is None
        and coord_a._cost_total is None
        and coord_a._tracked_tokens == 0
        and coord_a._last_tokens is None,
    )

    # --- 2. first poll saves a baseline --------------------------------------
    await first_refresh(coord_a, entry_a)
    check("first refresh succeeded", coord_a.last_update_success is True)
    data1 = coord_a.data
    check(
        "first poll re-bases (nothing to integrate yet)",
        data1.energy_kwh == 0.0
        and data1.gpu_cost_total is None
        and data1.cost_total is None
        and data1.tokens_tracked == 0,
    )
    _, stored1 = read_envelope(config_dir, ENTRY_A)
    check("store file written after first poll", stored1 is not None)
    check(
        "stored payload matches the totals (version 2 shape)",
        stored1
        == {
            "energy_kwh": 0.0,
            "gpu_cost_total": None,
            "cost_total": None,
            "tracked_tokens": 0,
            "last_tokens": data1.prompt_tokens_total + data1.output_tokens_total,
        },
        str(stored1),
    )
    envelope, _ = read_envelope(config_dir, ENTRY_A)
    check(
        "envelope is keyed per entry at the current storage version",
        envelope.get("key") == f"{DOMAIN}.{ENTRY_A}"
        and envelope.get("version") == STORAGE_VERSION
        and STORAGE_VERSION == 2,
        str(envelope),
    )

    # --- 3. one fake hour later: energy, cost and tokens accrue --------------
    tokens1 = data1.prompt_tokens_total + data1.output_tokens_total
    clock.advance(FAKE_HOUR)
    await coord_a.async_refresh()
    check("second refresh succeeded", coord_a.last_update_success is True)
    data2 = coord_a.data
    expected_energy = data2.gpu_power_w * FAKE_HOUR / 3_600_000.0
    check(
        "energy integrates the reported power over the window",
        math.isclose(data2.energy_kwh, expected_energy, rel_tol=1e-9),
        f"{data2.energy_kwh!r} vs {expected_energy!r}",
    )
    check(
        "GPU cost accrues at the configured price (and is the total without an external sensor)",
        math.isclose(data2.gpu_cost_total, expected_energy * PRICE, rel_tol=1e-9)
        and math.isclose(data2.cost_total, data2.gpu_cost_total, rel_tol=1e-9),
        f"gpu={data2.gpu_cost_total!r} total={data2.cost_total!r}",
    )
    tokens2 = data2.prompt_tokens_total + data2.output_tokens_total
    check(
        "tracked tokens follow the server counter delta",
        data2.tokens_tracked == tokens2 - tokens1,
        f"{data2.tokens_tracked} vs {tokens2 - tokens1}",
    )
    _, stored2 = read_envelope(config_dir, ENTRY_A)
    check(
        "totals persisted after the second poll",
        stored2 is not None
        and math.isclose(stored2["energy_kwh"], data2.energy_kwh)
        and math.isclose(stored2["gpu_cost_total"], data2.gpu_cost_total)
        and stored2["cost_total"] == coord_a._cost_total  # the external accumulator (None without a sensor)
        and stored2["tracked_tokens"] == data2.tokens_tracked
        and stored2["last_tokens"] == tokens2,
        str(stored2),
    )

    # --- 4. reload: a fresh coordinator continues from the store -------------
    coord_b = coord_mod.StrataDataUpdateCoordinator(hass, entry_a)  # same entry -> same store
    await coord_b.async_restore()
    check(
        "reload restores the persisted totals",
        math.isclose(coord_b._energy_kwh, data2.energy_kwh, rel_tol=1e-12)
        and math.isclose(coord_b._gpu_cost_total, data2.gpu_cost_total, rel_tol=1e-12)
        and coord_b._cost_total is None  # no external sensor: total starts unknown, GPU figure restored
        and coord_b._tracked_tokens == data2.tokens_tracked
        and coord_b._last_tokens == tokens2,
        f"energy={coord_b._energy_kwh!r} gpu_cost={coord_b._gpu_cost_total!r}",
    )
    await first_refresh(coord_b, entry_a)
    data3 = coord_b.data
    tokens3 = data3.prompt_tokens_total + data3.output_tokens_total
    check(
        "first poll after reload re-bases (no integration across the gap)",
        math.isclose(data3.energy_kwh, data2.energy_kwh, rel_tol=1e-12)
        and math.isclose(data3.gpu_cost_total, data2.gpu_cost_total, rel_tol=1e-12)
        and math.isclose(data3.cost_total, data2.cost_total, rel_tol=1e-12),
    )
    check(
        "token window continues across the reload",
        data3.tokens_tracked == data2.tokens_tracked + (tokens3 - tokens2),
        f"{data3.tokens_tracked}",
    )
    clock.advance(FAKE_HOUR)
    await coord_b.async_refresh()
    data4 = coord_b.data
    check(
        "integration continues on the restored baseline",
        math.isclose(
            data4.energy_kwh, data2.energy_kwh + data4.gpu_power_w * FAKE_HOUR / 3_600_000.0, rel_tol=1e-9
        ),
        f"{data4.energy_kwh!r}",
    )
    _, stored3 = read_envelope(config_dir, ENTRY_A)
    check(
        "post-reload totals persisted",
        stored3 is not None
        and math.isclose(stored3["energy_kwh"], data4.energy_kwh)
        and stored3["last_tokens"] == data4.prompt_tokens_total + data4.output_tokens_total,
        str(stored3),
    )

    # --- 5. a version-1 store migrates to the version-2 shape on load --------
    # Hand-write the envelope an older integration run left behind: a single
    # GPU-based cost_total at storage version 1. The coordinator's _StrataStore
    # migrates it on load: the figure becomes gpu_cost_total, the new
    # cost_total starts unknown (never fabricated), and Store rewrites the
    # file at the current version.
    v1_path = store_path(config_dir, ENTRY_F)
    os.makedirs(os.path.dirname(v1_path), exist_ok=True)
    with open(v1_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "data": {
                    "energy_kwh": 1.5,
                    "cost_total": 0.375,
                    "tracked_tokens": 5000,
                    "last_tokens": 123456,
                },
                "key": f"{DOMAIN}.{ENTRY_F}",
                "minor_version": 1,
                "version": 1,
            },
            f,
        )
    entry_f = make_entry(ENTRY_F)
    coord_f = coord_mod.StrataDataUpdateCoordinator(hass, entry_f)
    await coord_f.async_restore()
    check(
        "v1 store migrates: the GPU cost history survives as gpu_cost_total",
        coord_f._gpu_cost_total == 0.375,
        f"{coord_f._gpu_cost_total!r}",
    )
    check(
        "v1 store migrates: the new total cost starts unknown",
        coord_f._cost_total is None,
    )
    check(
        "v1 store migrates: energy and token baselines survive",
        coord_f._energy_kwh == 1.5
        and coord_f._tracked_tokens == 5000
        and coord_f._last_tokens == 123456,
    )
    envelope_m, stored_m = read_envelope(config_dir, ENTRY_F)
    check(
        "the migrated store is rewritten at version 2",
        envelope_m is not None
        and envelope_m.get("version") == 2
        and stored_m.get("gpu_cost_total") == 0.375
        and stored_m.get("cost_total") is None
        and stored_m.get("energy_kwh") == 1.5,
        str(stored_m),
    )

    # --- 6. a second Strata server does not see these totals ------------------
    entry_x = make_entry(ENTRY_B)
    coord_x = coord_mod.StrataDataUpdateCoordinator(hass, entry_x)
    await coord_x.async_restore()
    check(
        "other entry's store is untouched (per-entry isolation)",
        coord_x._energy_kwh == 0.0 and coord_x._gpu_cost_total is None and coord_x._cost_total is None,
    )
    check(
        "stores live at different paths per entry",
        coord_a._store.path != coord_x._store.path,
    )

    # --- 7. corrupt store: quarantined, repair issue, fresh start -------------
    entry_c = make_entry(ENTRY_C)
    path_c = store_path(config_dir, ENTRY_C)
    os.makedirs(os.path.dirname(path_c), exist_ok=True)
    with open(path_c, "w", encoding="utf-8") as f:
        f.write("{ not json at all")
    # HA's storage layer reports corruption as a repair issue; capture instead
    # of creating one (the import is lazy, so patching the module works).
    created_issues = []
    real_create_issue = issue_registry_mod.async_create_issue
    issue_registry_mod.async_create_issue = lambda *args, **kwargs: created_issues.append((args, kwargs))
    hass.config.components.add(DOMAIN)
    coord_c = coord_mod.StrataDataUpdateCoordinator(hass, entry_c)
    crash = None
    try:
        await coord_c.async_restore()
    except Exception as err:  # noqa: BLE001
        crash = err
    check("corrupt store does not fail restore", crash is None, repr(crash))
    check(
        "corrupt store restores to zero",
        coord_c._energy_kwh == 0.0 and coord_c._cost_total is None,
    )
    quarantined = [
        name
        for name in os.listdir(os.path.dirname(path_c))
        if name.startswith(f"{DOMAIN}.{ENTRY_C}.corrupt.")
    ]
    check("corrupt file quarantined, original path freed", not os.path.exists(path_c) and len(quarantined) == 1, str(quarantined))
    check("corrupt store raises a repair issue", len(created_issues) == 1, str(created_issues[:1]))
    if created_issues:
        args, kwargs = created_issues[0]
        check(
            "repair issue is scoped to this integration",
            kwargs.get("issue_domain") == DOMAIN
            and args[2].startswith(f"storage_corruption_{DOMAIN}.{ENTRY_C}"),
            f"domain={kwargs.get('issue_domain')} id={args[2]}",
        )
    issue_registry_mod.async_create_issue = real_create_issue
    await first_refresh(coord_c, entry_c)
    _, stored_c = read_envelope(config_dir, ENTRY_C)
    check(
        "fresh totals persist after corrupt-store recovery",
        stored_c is not None and stored_c.get("last_tokens") is not None,
        str(stored_c),
    )

    # --- 8. unreadable store path: logged, skipped, entry still loads ---------
    entry_d = make_entry(ENTRY_D)
    path_d = store_path(config_dir, ENTRY_D)
    os.makedirs(path_d, exist_ok=True)  # a directory where a store file should be
    coord_d = coord_mod.StrataDataUpdateCoordinator(hass, entry_d)
    crash = None
    try:
        await coord_d.async_restore()
    except Exception as err:  # noqa: BLE001
        crash = err
    check("unreadable store does not fail restore", crash is None, repr(crash))
    check(
        "unreadable store restores to zero",
        coord_d._energy_kwh == 0.0 and coord_d._cost_total is None,
    )

    # --- 9. the reset button zeroes everything and persists it ----------------
    button = StrataResetTotalsButton(coord_b, ENTRY_A)
    check(
        "button unique id is entry-scoped",
        button._attr_unique_id == f"{DOMAIN}-{ENTRY_A}-reset_totals",
    )
    check(
        "button is a config-category entity with a translation key",
        button._attr_entity_category is EntityCategory.CONFIG
        and button._attr_translation_key == "reset_totals",
    )
    await button.async_press()
    check(
        "press zeroes the in-memory totals (and the sensor snapshot)",
        coord_b.data.energy_kwh == 0.0
        and coord_b.data.gpu_cost_total == 0.0
        and coord_b.data.cost_total == 0.0
        and coord_b.data.tokens_tracked == 0,
        f"energy={coord_b.data.energy_kwh} gpu={coord_b.data.gpu_cost_total} total={coord_b.data.cost_total}",
    )
    check(
        "press re-bases both integration windows and the token window",
        coord_b._last_poll is None and coord_b._last_ext_poll is None and coord_b._last_tokens is None,
    )
    _, stored_reset = read_envelope(config_dir, ENTRY_A)
    check(
        "the reset is persisted",
        stored_reset
        == {"energy_kwh": 0.0, "gpu_cost_total": 0.0, "cost_total": 0.0, "tracked_tokens": 0, "last_tokens": None},
        str(stored_reset),
    )
    clock.advance(FAKE_HOUR)
    await coord_b.async_refresh()
    check(
        "first poll after the reset re-bases (no pre-reset energy)",
        coord_b.data.energy_kwh == 0.0
        and coord_b.data.gpu_cost_total == 0.0
        and coord_b.data.cost_total == 0.0,
        f"energy={coord_b.data.energy_kwh!r} gpu={coord_b.data.gpu_cost_total!r}",
    )
    clock.advance(FAKE_HOUR)
    await coord_b.async_refresh()
    check(
        "the fresh window accrues energy again",
        math.isclose(coord_b.data.energy_kwh, coord_b.data.gpu_power_w * FAKE_HOUR / 3_600_000.0, rel_tol=1e-9),
        f"{coord_b.data.energy_kwh!r}",
    )

    # --- 10. removing the entry deletes its store ------------------------------
    await sm_init.async_remove_entry(hass, entry_a)
    check("removing the entry deletes its store", not os.path.exists(store_path(config_dir, ENTRY_A)))
    coord_e = coord_mod.StrataDataUpdateCoordinator(hass, entry_a)
    await coord_e.async_restore()
    check(
        "a re-added entry starts from zero",
        coord_e._energy_kwh == 0.0 and coord_e._cost_total is None,
    )

    # --- cleanup ---------------------------------------------------------------
    await session.close()
    shutil.rmtree(config_dir)

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("All checks passed.")


asyncio.run(main())