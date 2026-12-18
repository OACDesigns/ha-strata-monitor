"""Constants for the Strata Monitor integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "strata_monitor"

CONF_URL: Final = "url"
CONF_API_KEY: Final = "api_key"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_URL: Final = "http://127.0.0.1:8080"
DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 10

# Endpoints exposed by Strata (Niko1221/Strata).
ENDPOINT_HEALTH: Final = "/health"
ENDPOINT_PROPS: Final = "/props"
ENDPOINT_STATUS: Final = "/status"
ENDPOINT_SLOTS: Final = "/slots"
ENDPOINT_METRICS: Final = "/metrics"
ENDPOINT_MODELS: Final = "/v1/models"
ENDPOINT_TELEMETRY: Final = "/v1/telemetry"

# Prometheus metric names parsed from /metrics (text format).
# These are matched defensively; unknown metrics are ignored.
PROM_MODEL_LOADED: Final = "strata_model_loaded"
PROM_TOKENS_TOTAL: Final = "strata_tokens_generated_total"
PROM_TOKENS_PER_SEC: Final = "strata_token_generation_per_second"
PROM_GPU_LOAD: Final = "strata_gpu_load_percent"
PROM_VRAM_USED: Final = "strata_vram_used_bytes"
PROM_VRAM_TOTAL: Final = "strata_vram_total_bytes"
PROM_GPU_TEMP: Final = "strata_gpu_temperature_celsius"
PROM_GPU_POWER: Final = "strata_gpu_power_watts"
PROM_UPTIME: Final = "strata_uptime_seconds"
PROM_CONTEXT_FILL: Final = "strata_context_fill_percent"
