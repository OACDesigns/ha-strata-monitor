# Strata Monitor

A [Home Assistant](https://www.home-assistant.io/) custom integration that monitors a
local [Strata](https://github.com/Niko1221/Strata) AI inference instance and exposes
its telemetry as HA sensors.

## Features

- **One endpoint, one snapshot** — everything comes from Strata's versioned
  telemetry contract, `GET /v1/telemetry` (schema_version 1): the model,
  in-flight work, throughput rates, lifetime totals and hardware readings,
  all in a single JSON document.
- **Throughput** — current decode and prefill rates (token/s) plus lifetime
  token/request counters.
- **Work in flight** — active / queued / waiting requests, occupied and total
  slots, queue depth limits, oldest queued request, admission rejections and
  queue timeouts.
- **Hardware** — main GPU name, load, VRAM used/total, temperature and power;
  system RAM used/total.
- **Instance** — uptime, server state (`ready` / `draining`), model loaded,
  context window size, and a connection-health diagnostic.
- **One device in the UI** — every entity hangs off a single
  *Strata @ &lt;host&gt;* device, so one server reads as one device.
- **Multiple servers** — add the integration more than once (one config
  entry per server); each entry gets its own device and its own entities.
- **Reconfigure** — change the URL, API key or poll interval of an existing
  entry after setup; the new values are validated against the server first.

All data is polled from Strata's local HTTP API on your LAN. No cloud, no
external dependencies.

## The telemetry endpoint

| Endpoint | Used for | Auth |
| --- | --- | --- |
| `GET /v1/telemetry` | Everything — one normalized snapshot | bearer key only if the server sets one |

Auth follows the real server's rule: when Strata is configured with
`STRATA_API_KEY` or `STRATA_TELEMETRY_KEY`, the key must be sent as
`Authorization: Bearer <key>` (or `x-api-key`) or the server answers 401.
A server with neither key configured answers unauthenticated. A wrong key
surfaces in the config flow as a distinct *invalid auth* error, so you can
tell a bad key apart from an unreachable server.

## Sensors

| Sensor (entity ID suffix) | Telemetry field | Description |
| --- | --- | --- |
| `model` | `model.id` | Model currently loaded |
| `decode_rate` | `rates.answer_tok_s` | Current generation rate (token/s) |
| `prefill_rate` | `rates.prefill_tok_s` | Prompt ingestion rate (token/s) |
| `active_requests` | `work.active` | Requests being processed |
| `queued_requests` | `work.queued` | Requests waiting for a slot |
| `waiting_requests` | `work.waiting` | Requests waiting outside the queue |
| `occupied_slots` | `work.occupied_slots` | Slots not idle |
| `gpu_util` | `devices[0].util` | Main GPU load (%) |
| `vram_used` | `devices[0].mem_used` | VRAM used |
| `gpu_temp` | `devices[0].temp` | GPU temperature (°C) |
| `gpu_power` | `devices[0].power` | GPU power draw (W) |
| `ram_used` | `ram.used` | System RAM used |
| `connection` | *(coordinator)* | `connected` or `unreachable` (diagnostic) |

Diagnostic sensors (hidden by default — enable their entities to see them):

| Sensor (entity ID suffix) | Telemetry field | Description |
| --- | --- | --- |
| `context_window` | `model.context` | Context window size (tokens) |
| `slots_total` | `work.slots_effective` | Effective slot count |
| `max_queue` | `work.max_queue` | Queue depth limit |
| `oldest_queue` | `work.oldest_queue_s` | Oldest queued request age |
| `admission_rejected` | `work.admission_rejected` | Rejected admissions (counter) |
| `queue_timeouts` | `work.queue_timeouts` | Queue timeouts (counter) |
| `gpu_name` | `devices[0].name` | Main GPU name |
| `vram_total` | `devices[0].mem_total` | Total VRAM |
| `ram_total` | `ram.total` | Total system RAM |
| `requests_total` | `totals.requests` | Requests served since boot (counter) |
| `prompt_tokens_total` | `totals.prompt_tokens` | Prompt tokens since boot (counter) |
| `output_tokens_total` | `totals.output_tokens` | Tokens generated since boot (counter) |
| `uptime` | `sampled_at - instance.boot_time` | Server uptime |
| `server_state` | `instance.state` | `ready` or `draining` |

Binary sensor:

| Entity (ID suffix) | Telemetry field | Description |
| --- | --- | --- |
| `model_loaded` | `model.loaded` | On while the model is resident |

All entities hang off a single **Strata @ &lt;host&gt;** device — the
Strata server this config entry polls — so they show up grouped
together in the UI rather than scattered across the entity list.
Entity IDs are derived from the entity names (e.g.
`sensor.decode_rate`); entities that are already registered keep
their existing IDs across updates.

Sensors that cannot find their value in Strata's response simply stay `unknown`
rather than erroring — the snapshot schema varies between Strata versions, and
the parser keeps null distinct from zero.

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

- Strata binds to `127.0.0.1` by default. To reach it from Home Assistant on
  another machine (or from HA running in Docker), start it with a LAN-facing
  bind, e.g. `--host 0.0.0.0`. From inside a Docker HA container,
  `127.0.0.1` will **not** reach the host — use `host.docker.internal`
  instead.
- If you expose Strata beyond localhost, set a key
  (`STRATA_API_KEY` / `STRATA_TELEMETRY_KEY`) and enter it in the integration's
  **API key** field; it is sent as a bearer token.
- The **URL** field accepts the base URL only, e.g. `http://192.168.1.50:8080`.
- The **scan interval** defaults to 30 seconds (minimum 10). Shorter intervals
  increase polling load on the inference server.

## Configuration options

| Option | Default | Description |
| --- | --- | --- |
| URL | `http://127.0.0.1:8080` | Base URL of the Strata server |
| API key | *(empty)* | Bearer token, if the server is key-gated |
| Scan interval | 30 s | How often to poll (min 10 s) |

### Reconfiguring

To change the URL, API key or poll interval of an existing entry, go to
**Settings → Devices & Services**, open the Strata entry and choose
**Reconfigure**. The form is prefilled with the current values; whatever you
submit is probed against the server before it is saved, so a typo'd URL or a
wrong key is rejected with a clear error instead of leaving the entry polling
a dead endpoint. On success the entry reloads and the coordinator picks up
the new values immediately. Pointing an entry at a URL another entry already
uses is rejected — each server gets exactly one entry.

### Multiple Strata servers

Add the integration once per server (**Settings → Devices & Services → Add
Integration → Strata Monitor**). Each config entry is a separate server:
separate device, separate entities, separate poll interval. Entity unique
ids are scoped per entry, so two servers never fight over the same entity.

## Local testing

A compose stack ships in this repo for end-to-end testing through the HA UI:

```
docker compose up --build
```

Then open http://localhost:8123, finish onboarding, and add the integration
with the URL `http://mock-strata:8080`. The mock serves the same
`/v1/telemetry` schema as the real server with drifting values; uncomment
`STRATA_TELEMETRY_KEY` in `docker-compose.yml` to exercise the auth path.

## Development

No build step required. The package is pure Python with no external
requirements beyond Home Assistant itself (`aiohttp` ships with HA).

```
custom_components/strata_monitor/
├── __init__.py          # entry setup / teardown
├── api.py               # async HTTP client for /v1/telemetry
├── binary_sensor.py     # model-loaded binary sensor
├── config_flow.py       # UI configuration + connectivity/auth validation
├── const.py             # constants
├── coordinator.py       # DataUpdateCoordinator polling the one endpoint
├── sensor.py            # sensor entities for every scalar the snapshot carries
├── parser.py            # defensive snapshot -> flat-field mapping
├── manifest.json        # HACS/HA metadata
├── strings.json
└── translations/en.json
```

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE)
file for details. It is compatible with the upstream Strata project, which is
also MIT-licensed.
