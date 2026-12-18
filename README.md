# Strata Monitor

A [Home Assistant](https://www.home-assistant.io/) custom integration that monitors a
local [Strata](https://github.com/Niko1221/Strata) AI inference instance and exposes
its telemetry as HA sensors.

## Features

- **Running model** — shows which model Strata currently has loaded.
- **Token generation** — total tokens generated and the current generation rate
  (tokens/sec) from Strata's metrics.
- **Uptime** — how long the Strata server has been running.
- **Extra telemetry** — request totals, GPU load, VRAM used, active slots and
  context fill, plus a connection-health sensor.

All data is polled from Strata's local HTTP API on your LAN. No cloud, no
external dependencies.

## Sensors

| Sensor (entity ID suffix) | Source | Description |
| --- | --- | --- |
| `model` | `/props` | Model currently loaded |
| `backend` | `/props` | Inference backend / engine |
| `uptime` | `/status`, `/metrics` | Server uptime (diagnostic) |
| `tokens_per_second` | `/status`, `/metrics` | Current generation rate (token/s) |
| `tokens_generated_total` | `/metrics` | Total tokens generated (diagnostic) |
| `requests_total` | `/status` | Total inference requests served (diagnostic) |
| `active_slots` | `/slots` | Slots currently processing |
| `context_fill_percent` | `/slots` | Context fill percentage |
| `gpu_load_percent` | `/metrics` | GPU load (%) |
| `vram_used` | `/metrics` | VRAM used |
| `vram_total` | `/metrics` | Total VRAM |
| `gpu_temperature` | `/metrics` | GPU temperature (°C) |
| `gpu_power` | `/metrics` | GPU power draw (W) |
| `connection` | `/health` | `connected` or `unreachable` (diagnostic) |

Full entity IDs are `sensor.strata_monitor_<suffix>`, e.g.
`sensor.strata_monitor_tokens_per_second`. Sensors in the diagnostic category
(uptime, token/request totals, backend, connection) are hidden by default —
enable their entities to see them.

Sensors that cannot find their value in Strata's response simply stay `unknown`
rather than erroring — Strata's JSON schemas vary between versions.

## Installation via HACS

1. In HACS, add this repository as a custom repository
   (category: *Integration*).
2. Install **Strata Monitor** from the sidebar.
3. Restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration** and search for
   "Strata Monitor".

### Manual installation

Copy `custom_components/strata_monitor/` into your Home Assistant
`config/custom_components/` directory and restart.

## Strata server prerequisites

The integration polls Strata's HTTP endpoints directly:

| Endpoint | Used for | Auth |
| --- | --- | --- |
| `/health` | Connection/health check | none |
| `/props` | Model & backend | none |
| `/status` | Uptime, request counts, throughput | none |
| `/slots` | Active slots, context fill | none |
| `/metrics` | Prometheus counters (tokens, VRAM, GPU) | none |
| `/v1/telemetry` | Extended telemetry | bearer key (optional) |

Notes:

- Strata binds to `127.0.0.1` by default. To reach it from Home Assistant on
  another machine, start it with a LAN-facing bind, e.g. `--host 0.0.0.0`
  (or `--access lan` depending on your Strata version).
- If you expose Strata beyond localhost, set a key
  (`STRATA_API_KEY` / `STRATA_TELEMETRY_KEY`) and enter it in the integration's
  **API key** field; it is sent as a bearer token. `/health` and the plain
  monitoring endpoints need no key.
- The **URL** field accepts the base URL only, e.g. `http://192.168.1.50:8080`.
- The **scan interval** defaults to 30 seconds (minimum 10). Shorter intervals
  increase polling load on the inference server.

## Configuration options

| Option | Default | Description |
| --- | --- | --- |
| URL | `http://127.0.0.1:8080` | Base URL of the Strata server |
| API key | *(empty)* | Optional bearer token for authenticated endpoints |
| Scan interval | 30 s | How often to poll (min 10 s) |

## Development

No build step required. The package is pure Python with no external
requirements beyond Home Assistant itself (`aiohttp` ships with HA).

```
custom_components/strata_monitor/
├── __init__.py        # entry setup / teardown
├── api.py             # async HTTP client for Strata's endpoints
├── config_flow.py     # UI configuration + connectivity validation
├── const.py           # constants, endpoints, metric names
├── coordinator.py     # DataUpdateCoordinator polling all endpoints
├── sensor.py          # sensor entities (all 14 telemetry sensors)
├── parser.py          # defensive JSON / Prometheus parsers
├── manifest.json      # HACS/HA metadata
├── strings.json
└── translations/en.json
```