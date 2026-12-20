"""Constants for the Strata Monitor integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "strata_monitor"

CONF_URL: Final = "url"
CONF_API_KEY: Final = "api_key"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_COST_PER_KWH: Final = "cost_per_kwh"
CONF_PRICE_ENTITY: Final = "price_entity"
CONF_CURRENCY: Final = "currency"
CONF_POWER_SENSOR: Final = "power_sensor"

DEFAULT_URL: Final = "http://127.0.0.1:8080"
DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 10
DEFAULT_CURRENCY: Final = "EUR"

# Token count the per-100k-tokens cost sensor divides by, so the figure can
# be compared directly against paid API pricing (which is quoted per 1M
# tokens, or per 100k for the smaller models).
TOKENS_PER_COST_UNIT: Final = 100_000

# The single endpoint Strata Monitor reads: the versioned telemetry
# contract (schema_version 1) of Niko1221/Strata's server. When the server
# has no API or telemetry key configured it answers without auth; otherwise
# the key is accepted as `Authorization: Bearer <key>` (or `x-api-key`).
ENDPOINT_TELEMETRY: Final = "/v1/telemetry"

# Request timeout for the telemetry poll (seconds).
REQUEST_TIMEOUT: Final = 10

# Storage schema version for the per-entry running-totals store
# (.storage/strata_monitor.<entry_id>): energy, the GPU cost, the total
# cost and the token window the cost sensors accumulate over. Bump when
# the payload shape changes (v2 split the single cost total into the
# GPU-based and whole-computer figures; see coordinator's _StrataStore).
STORAGE_VERSION: Final = 2
