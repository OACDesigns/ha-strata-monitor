"""End-to-end harness for StrataMonitorOptionsFlow, run inside the HA container.

Mimics what OptionsFlowManager does to a flow object (hass/handler/flow_id/
context) and drives async_step_init through: prefill, valid reconfigure, URL
collision, unreachable server, rejected key, the pricing settings (prefill
+ fixed price / price entity / both), and the external power sensor
(prefill + accepted / non-power / unknown entity rejection). Talks real HTTP
to the mock Strata server (http://mock-strata:8080) and a local 401 stub.

Run with: docker compose exec homeassistant python3 /tests/test_options_flow.py
Exit code 0 means every check passed.
"""

import asyncio
import sys
from datetime import datetime, timezone
from types import MappingProxyType

import aiohttp
import aiohttp.web

# Import homeassistant first: its __init__ aliases voluptuous -> probatio,
# exactly as it does before custom integrations load at runtime.
import homeassistant  # noqa: F401

# The integration lives at /config/custom_components inside the HA container;
# this harness only runs there (see tests/README.md).
sys.path.insert(0, "/config")

import custom_components.strata_monitor.config_flow as cf
from custom_components.strata_monitor.const import (
    CONF_API_KEY,
    CONF_COST_PER_KWH,
    CONF_CURRENCY,
    CONF_POWER_SENSOR,
    CONF_PRICE_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DOMAIN,
)

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
import probatio

# The mock Strata server shipped with the dev stack.
MOCK_URL = "http://mock-strata:8080"
# Synthetic address of a *second* Strata server, used only to exercise the
# "URL already owned by another entry" collision check. It is never dialled
# (the collision check runs before the connection probe) and 192.0.2.0/24 is
# RFC 5735 documentation space, so it cannot resolve to anything real.
OTHER_URL = "http://192.0.2.110:8080"
# Synthetic config-entry ids. HA normally issues ULIDs; these are made-up
# placeholders so the fixtures carry no real deployment identifiers.
ENTRY1 = "01ARZ3NDEKTSV4RRFFQ69G5FA"
ENTRY2 = "01ARZ3NDEKTSV4RRFFQ69G5FB"
ENTRY3 = "01ARZ3NDEKTSV4RRFFQ69G5FC"  # pricing-configured entry (prefill test only)
# A non-Strata sensor used as the "price entity" (any sensor id validates).
PRICE_ENTITY = "sensor.sun_solar_elevation"
# Entities the power-sensor validation looks up in the fake state machine:
# a real power sensor, a sensor that is not a power sensor, and one that
# does not exist at all.
POWER_ENTITY = "sensor.computer_power"  # device_class=power -> accepted
NON_POWER_ENTITY = "sensor.battery_level"  # device_class=battery -> rejected


class _Unset:
    pass


UNSET = _Unset()


class FakeConfigEntries:
    """hass.config_entries stand-in with change detection + listener count.

    Mirrors the real change semantics: only fields passed (not UNSET) that
    differ from the current values count as a change, and a change fires the
    entry's update listeners (here: bumps self.reloads).
    """

    def __init__(self, entries):
        self._entries = {e.entry_id: e for e in entries}
        self._values = {
            e.entry_id: {
                "data": dict(e.data),
                "unique_id": e.unique_id,
                "title": e.title,
                "options": dict(e.options),
            }
            for e in entries
        }
        self.updates = []
        self.reloads = 0  # update listeners fired (== integration reloads)

    def async_get_known_entry(self, entry_id):
        return self._entries.get(entry_id)

    def async_entry_for_domain_unique_id(self, domain, unique_id):
        if unique_id is None:
            return None
        for entry in self._entries.values():
            if entry.domain == domain and self._values[entry.entry_id]["unique_id"] == unique_id:
                return entry
        return None

    def async_update_entry(self, entry, *, data=UNSET, unique_id=UNSET, title=UNSET, options=UNSET, **kwargs):
        current = self._values[entry.entry_id]
        self.updates.append(
            {
                "entry_id": entry.entry_id,
                "data": None if data is UNSET else dict(data),
                "unique_id": None if unique_id is UNSET else unique_id,
                "title": None if title is UNSET else title,
                "options": None if options is UNSET else dict(options),
            }
        )
        changed = False
        if data is not UNSET and dict(data) != current["data"]:
            current["data"] = dict(data)
            changed = True
        if unique_id is not UNSET and unique_id != current["unique_id"]:
            current["unique_id"] = unique_id
            changed = True
        if title is not UNSET and title != current["title"]:
            current["title"] = title
            changed = True
        if options is not UNSET and dict(options) != current["options"]:
            current["options"] = dict(options)
            changed = True
        if changed:
            self.reloads += 1
        return changed


class FakeState:
    """Minimal stand-in for a State object: the config flow only reads
    .state and .attributes (device_class)."""

    def __init__(self, state: str, attributes: dict):
        self.state = state
        self.attributes = attributes


class FakeStates:
    """hass.states stand-in: a tiny registry of pre-set entities."""

    def __init__(self):
        self._registry: dict[str, FakeState] = {}

    def async_set(self, entity_id: str, state: str, attributes: dict):
        self._registry[entity_id] = FakeState(state, attributes)

    def get(self, entity_id: str):
        return self._registry.get(entity_id)


class FakeHass:
    def __init__(self, config_entries):
        self.config_entries = config_entries
        self.data = {}
        self.states = FakeStates()


def make_entry(entry_id, title, data, unique_id):
    return ConfigEntry(
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        data=dict(data),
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
        title=title,
        unique_id=unique_id,
        version=1,
    )


def make_options_flow(entry, hass):
    """Build the flow exactly like OptionsFlowManager.async_create_flow does."""
    flow = cf.StrataMonitorConfigFlow.async_get_options_flow(entry)
    assert isinstance(flow, cf.StrataMonitorOptionsFlow), "wrong options flow class"
    flow.hass = hass
    flow.handler = entry.entry_id  # manager maps entry_id -> flow.handler
    flow.flow_id = "test-flow"
    flow.context = {}
    return flow


def suggested_from_schema(schema):
    out = {}
    for key, val in schema.schema.items():
        name = key.schema if isinstance(key, probatio.Marker) else key
        description = getattr(key, "description", None) or {}
        if "suggested_value" in description:
            out[name] = description["suggested_value"]
    return out


async def start_401_server():
    app = aiohttp.web.Application()

    async def handler(request):
        return aiohttp.web.json_response(
            {"error": {"type": "authentication_error", "message": "bad key"}},
            status=401,
        )

    app.router.add_route("GET", "/v1/telemetry", handler)
    runner = aiohttp.web.AppRunner(app)
    await runner.setup()
    site = aiohttp.web.TCPSite(runner, "127.0.0.1", 18091)
    await site.start()
    return runner, "http://127.0.0.1:18091"


async def main():
    failures = []

    def check(name, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
        if not ok:
            failures.append(name)

    entry1 = make_entry(
        ENTRY1,
        f"Strata @ {OTHER_URL}",
        {"url": OTHER_URL, "api_key": "sk-test-key", "scan_interval": 10},
        OTHER_URL,
    )
    entry2 = make_entry(
        ENTRY2,
        f"Strata @ {MOCK_URL} (strata-7b-q4_k_m)",
        {"url": MOCK_URL, "api_key": None, "scan_interval": 10},
        MOCK_URL,
    )
    # A pricing-configured entry, used only to prove the reconfigure form
    # prefills the current cost settings (prefill never validates, so the
    # URL does not need to be reachable).
    entry3 = make_entry(
        ENTRY3,
        "Strata @ http://mock-strata:8081",
        {
            "url": "http://mock-strata:8081",
            "api_key": None,
            "scan_interval": 15,
            "cost_per_kwh": 0.20,
            "price_entity": PRICE_ENTITY,
            "power_sensor": POWER_ENTITY,
            "currency": "EUR",
        },
        "http://mock-strata:8081",
    )

    ce = FakeConfigEntries([entry1, entry2, entry3])
    hass = FakeHass(ce)
    # The power-sensor validation looks entities up in the state machine:
    # a real power sensor and a sensor that is not one.
    hass.states.async_set(POWER_ENTITY, "120.5", {"device_class": "power", "unit_of_measurement": "W"})
    hass.states.async_set(NON_POWER_ENTITY, "85", {"device_class": "battery"})

    # Real HTTP session for the flow's validation calls (bypasses hass internals).
    session = aiohttp.ClientSession()
    cf.async_get_clientsession = lambda hass_arg, **kwargs: session

    # --- 1. wiring -----------------------------------------------------------
    check(
        "options flow advertised",
        cf.StrataMonitorConfigFlow.async_supports_options_flow(entry2) is True,
    )

    # --- 2. form shows, prefilled with current values ------------------------
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init(None)
    check("step renders a form", result["type"] is FlowResultType.FORM, str(result.get("type")))
    check("step id is init", result.get("step_id") == "init")
    suggested = suggested_from_schema(result["data_schema"])
    check(
        "form prefilled with current values",
        suggested == {"url": MOCK_URL, "scan_interval": 10},
        str(suggested),
    )
    # The frontend serialises the schema through probatio.to_field_list; make
    # sure our (shimmed) voluptuous schema survives that path.
    try:
        fields = probatio.to_field_list(result["data_schema"], custom_serializer=cv.custom_serializer)
        check("schema serialises for the frontend", isinstance(fields, list) and len(fields) == 7, str(fields)[:200])
    except Exception as err:
        check("schema serialises for the frontend", False, f"{type(err).__name__}: {err}")

    # --- 3. valid reconfigure: poll interval 10 -> 30 -------------------------
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30})
    check("valid submit creates entry", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1] if ce.updates else {}
    check(
        "entry data updated",
        update.get("data") == {"url": MOCK_URL, "api_key": None, "scan_interval": 30, "currency": "EUR"},
        str(update.get("data")),
    )
    check("update listener fired once (reload)", ce.reloads == 1, f"reloads={ce.reloads}")
    # OptionsFlowManager.async_finish_flow then updates options from the
    # create-entry data ({}); identical options must be a no-op, no 2nd reload.
    entry_after = ce.async_get_known_entry(ENTRY2)
    changed = ce.async_update_entry(entry_after, options={})
    check("finish-flow options update is a no-op", changed is False and ce.reloads == 1)

    # --- 4. URL owned by another entry ---------------------------------------
    n_before = len(ce.updates)
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: OTHER_URL, CONF_SCAN_INTERVAL: 10})
    check(
        "collision rejected",
        result["type"] is FlowResultType.FORM and result.get("errors", {}).get("base") == "already_configured",
        str(result.get("errors")),
    )
    check("collision wrote nothing", len(ce.updates) == n_before, f"{len(ce.updates)} vs {n_before}")

    # --- 5. unreachable server -------------------------------------------------
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: "http://127.0.0.1:1", CONF_SCAN_INTERVAL: 10})
    check(
        "unreachable rejected as cannot_connect",
        result["type"] is FlowResultType.FORM and result.get("errors", {}).get("base") == "cannot_connect",
        str(result.get("errors")),
    )

    # --- 6. rejected API key ---------------------------------------------------
    runner, url_401 = await start_401_server()
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: url_401, CONF_API_KEY: "wrong-key", CONF_SCAN_INTERVAL: 10})
    check(
        "bad key rejected as invalid_auth",
        result["type"] is FlowResultType.FORM and result.get("errors", {}).get("base") == "invalid_auth",
        str(result.get("errors")),
    )
    await runner.cleanup()

    # --- 7. key change sticks (valid key against a key-gated server) -----------
    # The mock is open, so any key validates; ensure the submitted key is stored.
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_API_KEY: "sk-rotated", CONF_SCAN_INTERVAL: 10})
    check("key reconfigure accepted", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1]
    check("new api key stored", update.get("data", {}).get(CONF_API_KEY) == "sk-rotated", str(update.get("data")))

    # --- 8. pricing settings prefill from the entry --------------------------
    # A previously-set cost_per_kwh must be suggested, or a reconfigure that
    # doesn't touch the cost field would silently drop it.
    flow = make_options_flow(entry3, hass)
    result = await flow.async_step_init(None)
    check("pricing form renders", result["type"] is FlowResultType.FORM, str(result.get("type")))
    suggested = suggested_from_schema(result["data_schema"])
    check(
        "pricing prefilled (incl. cost_per_kwh and power_sensor)",
        suggested == {
            "url": "http://mock-strata:8081",
            "scan_interval": 15,
            "cost_per_kwh": 0.20,
            "price_entity": PRICE_ENTITY,
            "power_sensor": POWER_ENTITY,
            "currency": "EUR",
        },
        str(suggested),
    )

    # --- 9. pricing reconfigure (mock is reachable, so these validate) -------
    # 9a. fixed price only -> stored; currency defaults to EUR.
    n_reloads = ce.reloads
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30, CONF_COST_PER_KWH: 0.25})
    check("fixed price accepted", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1]
    check(
        "fixed price stored, currency defaulted, no price entity",
        update.get("data", {}).get(CONF_COST_PER_KWH) == 0.25
        and update.get("data", {}).get(CONF_CURRENCY) == "EUR"
        and CONF_PRICE_ENTITY not in update.get("data", {}),
        str(update.get("data")),
    )
    check("pricing change reloads the entry", ce.reloads > n_reloads, f"reloads {n_reloads}->{ce.reloads}")

    # 9b. price entity only -> stored; no fixed price.
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30, CONF_PRICE_ENTITY: PRICE_ENTITY})
    check("price entity accepted", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1]
    check(
        "price entity stored, no fixed price",
        update.get("data", {}).get(CONF_PRICE_ENTITY) == PRICE_ENTITY
        and CONF_COST_PER_KWH not in update.get("data", {}),
        str(update.get("data")),
    )

    # 9c. both fixed price and price entity -> both persisted (the coordinator
    # resolves precedence at runtime; the flow just stores what was submitted).
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({
        CONF_URL: MOCK_URL,
        CONF_SCAN_INTERVAL: 30,
        CONF_COST_PER_KWH: 0.10,
        CONF_PRICE_ENTITY: PRICE_ENTITY,
        CONF_CURRENCY: "EUR",
    })
    check("price entity + fixed price accepted", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1]
    check(
        "both pricing fields stored",
        update.get("data", {}).get(CONF_COST_PER_KWH) == 0.10
        and update.get("data", {}).get(CONF_PRICE_ENTITY) == PRICE_ENTITY
        and update.get("data", {}).get(CONF_CURRENCY) == "EUR",
        str(update.get("data")),
    )

    # --- 10. external power sensor: validated against the state machine ------
    # The dropdown only offers power sensors, but values that reach the flow
    # by other means (automations, manual config, a stale registry entry)
    # must be rejected up front -- a non-power sensor would mis-cost the
    # entry from day one.

    # 10a. a real power sensor is accepted and stored.
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30, CONF_POWER_SENSOR: POWER_ENTITY})
    check("power sensor accepted", result["type"] is FlowResultType.CREATE_ENTRY, str(result.get("type")))
    update = ce.updates[-1]
    check(
        "power sensor stored",
        update.get("data", {}).get(CONF_POWER_SENSOR) == POWER_ENTITY,
        str(update.get("data")),
    )

    # 10b. an existing sensor that is not a power sensor is rejected.
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init({CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30, CONF_POWER_SENSOR: NON_POWER_ENTITY})
    check(
        "non-power sensor rejected as invalid_power_sensor",
        result["type"] is FlowResultType.FORM and result.get("errors", {}).get("base") == "invalid_power_sensor",
        str(result.get("errors")),
    )

    # 10c. an entity that does not exist at all is rejected the same way.
    flow = make_options_flow(entry2, hass)
    result = await flow.async_step_init(
        {CONF_URL: MOCK_URL, CONF_SCAN_INTERVAL: 30, CONF_POWER_SENSOR: "sensor.no_such_power"}
    )
    check(
        "unknown entity rejected as invalid_power_sensor",
        result["type"] is FlowResultType.FORM and result.get("errors", {}).get("base") == "invalid_power_sensor",
        str(result.get("errors")),
    )

    await session.close()

    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("All checks passed.")


asyncio.run(main())
