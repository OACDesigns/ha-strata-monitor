"""Pricing-schema validation contract for the Strata Monitor config forms.

The setup (user) and reconfigure (options) flows share ``_pricing_schema_fields``:
all three pricing fields are optional, ``cost_per_kwh`` coerces to a non-negative
float, ``price_entity`` is a sensor EntitySelector, and ``currency`` is free text.

These checks lock that contract down so a future edit cannot silently start
accepting (or rejecting) the wrong input. They replay the validation HA's
``FlowManager._async_configure`` performs: ``_strip_hidden_fields``, then
validate the submitted input against the displayed schema.

Why the contract looks the way it does: the HA 2026.12 frontend OMITS empty
fields from a submission rather than sending ``""``. So "user left pricing unset"
arrives as *absent* keys (which validate cleanly), never as empty strings. The
empty-string cases below assert the schema stays strict instead of quietly
accepting blanks -- belt-and-braces, since the UI never sends them.

Run with: docker compose exec homeassistant python3 /tests/test_pricing_schema.py
Exit code 0 means every check passed.
"""

import sys

# Import homeassistant first: it aliases voluptuous -> probatio, exactly as it
# does before custom integrations load at runtime.
import homeassistant  # noqa: F401

# The integration lives at /config/custom_components inside the HA container;
# this harness only runs there (see tests/README.md).
sys.path.insert(0, "/config")

import probatio
import voluptuous as vol

from homeassistant.data_entry_flow import _strip_hidden_fields

import custom_components.strata_monitor.config_flow as cf
from custom_components.strata_monitor.const import (
    CONF_API_KEY,
    CONF_COST_PER_KWH,
    CONF_CURRENCY,
    CONF_PRICE_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DEFAULT_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

# The exact schema the options flow displays, built from the shipped helpers so
# the selector and coercions under test are the ones users actually get.
SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): str,
        vol.Optional(CONF_API_KEY): str,
        vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
        ),
        **cf._pricing_schema_fields(),
    }
)

# Minimal valid submission (the mock server URL from the dev stack).
BASE = {CONF_URL: "http://mock-strata:8080", CONF_SCAN_INTERVAL: 10}

failures = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        failures.append(name)


def validate(user_input):
    """Return ``(verdict, result)`` -- what _async_configure would do with input."""
    val_schema, val_input = _strip_hidden_fields(SCHEMA, user_input)
    try:
        return "ok", val_schema(val_input)
    except probatio.Invalid as err:
        return "invalid", f"{type(err).__name__}: {err}"


# --- the contract ----------------------------------------------------------
verdict, out = validate(dict(BASE))
check("pricing fields omitted validate cleanly", verdict == "ok", str(out))

verdict, out = validate(
    {**BASE, CONF_COST_PER_KWH: 0.25, CONF_PRICE_ENTITY: "sensor.price", CONF_CURRENCY: "EUR"}
)
check(
    "valid pricing validates and cost coerces to float",
    verdict == "ok"
    and out.get(CONF_COST_PER_KWH) == 0.25
    and isinstance(out.get(CONF_COST_PER_KWH), float),
    str(out),
)

verdict, out = validate({**BASE, CONF_COST_PER_KWH: "0.25"})
check(
    "cost given as a numeric string coerces to float",
    verdict == "ok" and out.get(CONF_COST_PER_KWH) == 0.25,
    str(out),
)

verdict, out = validate({**BASE, CONF_COST_PER_KWH: "-1"})
check("negative cost is rejected", verdict == "invalid", str(out))

verdict, out = validate({**BASE, CONF_COST_PER_KWH: ""})
check("empty-string cost is rejected (UI omits it; schema stays strict)", verdict == "invalid", str(out))

verdict, out = validate({**BASE, CONF_PRICE_ENTITY: ""})
check("empty-string price entity is rejected", verdict == "invalid", str(out))

print()
if failures:
    print(f"{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("All checks passed.")
