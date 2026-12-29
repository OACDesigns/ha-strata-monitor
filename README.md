# Strata Monitor

A <a href="https://www.home-assistant.io/" target="_blank" rel="noopener noreferrer">Home Assistant</a> custom integration that monitors a
local <a href="https://github.com/Niko1221/Strata" target="_blank" rel="noopener noreferrer">Strata</a> AI inference instance and exposes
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
- **Reconfigure** — change the URL, API key, poll interval or cost-tracking
  settings of an existing entry after setup; the new values are validated
  against the server first.
- **Cost tracking** — optional energy and cost sensors: the integration
  integrates the GPU's power draw into kWh and, given a price, turns that
  into money (a fixed price per kWh, or a price sensor from elsewhere in
  Home Assistant). A whole-computer power sensor can be plugged in too,
  for cost figures that include everything the machine draws.
- **Totals that survive restarts** — the energy, cost and token counters
  are persisted per config entry and keep counting across Home Assistant
  restarts and entry reloads; a **Reset totals** button zeroes them
  whenever you want a fresh baseline.
- **Dashboard section** *(optional)* — a single Lovelace section with
  colourful tiles for the live statistics and history charts (decode rate,
  tokens per day, cost per day) for every server in one place; it discovers
  the entities automatically and works with any number of servers (see
  [Dashboard section](#dashboard-section)).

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
| `gpu_energy_used` | *(computed)* | Energy accrued from the GPU power reading (kWh) |
| `gpu_total_cost` | *(computed)* | Cost accrued from the GPU's power draw alone (see [Cost tracking](#cost-tracking)) |
| `total_cost` | *(computed)* | Cost accrued while a price is configured — from the GPU, or from the external power sensor if one is set (see [Cost tracking](#cost-tracking)) |
| `cost_per_100k_tokens` | *(computed)* | Average cost per 100k tokens (see [Cost tracking](#cost-tracking)) |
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

Button:

| Entity (ID suffix) | Description |
| --- | --- |
| `reset_totals` | Zeroes the entry's energy, cost and token counters (see [Cost tracking](#cost-tracking)) |

All entities hang off a single **Strata @ &lt;host&gt;** device — the
Strata server this config entry polls — so they show up grouped
together in the UI rather than scattered across the entity list.
Because each server is its own device, entity IDs carry the server's
name — `sensor.strata_<server>_<entity>`, e.g.
`sensor.strata_mock_strata_8080_decode_rate` — and entities that are
already registered keep their existing IDs across updates.

Sensors that cannot find their value in Strata's response simply stay `unknown`
rather than erroring — the snapshot schema varies between Strata versions, and
the parser keeps null distinct from zero.

## Installation

### Home Assistant Marketplace (2026.11 and later)

HACS ships with Home Assistant as the built-in **Marketplace**
(**Settings → Marketplace**) starting with Home Assistant 2026.11.

<a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=OACDesigns&repository=ha-strata-monitor&category=integration" target="_blank" rel="noopener noreferrer"><img src="https://my.home-assistant.io/badges/marketplace_repository.svg" alt="Open Strata Monitor in the Marketplace"></a>

1. Click the badge above — it opens this repository in your Marketplace —
   or open **Settings → Marketplace** yourself.
2. If the repository is not in the catalog yet, add it as a custom
   repository in the Marketplace (`https://github.com/OACDesigns/ha-strata-monitor`,
   category: *Integration*).
3. Install **Strata Monitor** and restart Home Assistant.
4. Click the badge below to start setup, or go to **Settings → Devices &
   Services → Add Integration** and search for "Strata Monitor".

<a href="https://my.home-assistant.io/redirect/config_flow_start/?domain=strata_monitor" target="_blank" rel="noopener noreferrer"><img src="https://my.home-assistant.io/badges/config_flow_start.svg" alt="Add Strata Monitor to Home Assistant"></a>

### HACS (older Home Assistant versions)

<a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=OACDesigns&repository=ha-strata-monitor&category=integration" target="_blank" rel="noopener noreferrer"><img src="https://my.home-assistant.io/badges/hacs_repository.svg" alt="Open Strata Monitor in HACS"></a>

1. Click the badge above — it opens this repository in HACS — or add the
   repository as a custom repository in HACS (category: *Integration*).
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
| Price per kWh | *(empty)* | Fixed electricity price for cost tracking |
| Price sensor | *(empty)* | A sensor whose state is the price per kWh; wins over the fixed price |
| External power sensor | *(empty)* | A power sensor whose state is the whole-computer draw (W); when set, `Total cost` accrues from it instead of the GPU alone (see [Cost tracking](#cost-tracking)) |
| Currency | `EUR` | ISO code the cost sensors report in |

### Reconfiguring

To change the URL, API key, poll interval or cost-tracking settings of an
existing entry, go to **Settings → Devices & Services**, open the Strata
entry and choose **Reconfigure**. The form is prefilled with the current
values; whatever you submit is probed against the server before it is
saved, so a typo'd URL or a wrong key is rejected with a clear error
instead of leaving the entry polling a dead endpoint. On success the entry
reloads and the coordinator picks up the new values immediately. Pointing
an entry at a URL another entry already uses is rejected — each server
gets exactly one entry.

### Multiple Strata servers

Add the integration once per server (**Settings → Devices & Services → Add
Integration → Strata Monitor**). Each config entry is a separate server:
separate device, separate entities, separate poll interval. Entity unique
ids are scoped per entry, so two servers never fight over the same entity.

## Cost tracking

Strata itself reports no energy or cost figures — the telemetry snapshot
carries GPU power and lifetime token counters, not money. Strata Monitor
computes the rest, per config entry, from what it already polls:

- **Energy** — between each successful poll, the GPU's power reading is
  integrated over the elapsed time (W·s → kWh) and added to a running
  total. If a poll fails, the reading is missing, or the server rejects
  the key, the accumulator re-bases instead of integrating across a gap
  it knows nothing about.
- **Price** — set either a fixed **price per kWh** or a **price sensor**:
  any sensor in Home Assistant whose state is the current price per kWh
  (an electricity tariff sensor, a utility-meter helper, a template). The
  price sensor wins when both are configured, and its state is followed
  live, so cost keeps up with price changes between polls. A price sensor
  that is unavailable, unknown or negative counts as "no price right now".
- **External power sensor** *(optional)* — the GPU is not the whole
  machine. Set an **external power sensor** (any power-class sensor, e.g.
  a smart-plug reading of the entire PC) and `Total cost` accrues from
  that reading instead: whole-computer energy × price. The external window
  only accrues while the model is loaded — a machine that is merely
  switched on is not doing inference — and it re-bases across load
  transitions, outages and unreadable states, exactly like the GPU window.
  `GPU total cost` always stays the GPU-only figure, so you can keep both.
- **Cost** — energy × price, accrued only while a price is known.
  `Total cost` is the running monetary total (external sensor when
  configured, otherwise the GPU); `GPU total cost` is the same math on the
  GPU's power alone; `Cost per 100k tokens` divides the accrued total cost
  by the tokens processed over the *same* window (counted from the server's
  prompt + output token counters), so the figure is an honest average you
  can compare against paid API pricing, which is quoted per 1M (or 100k)
  tokens.
- **Currency** — the monetary sensors report in the entry's currency code
  (default `EUR`, upper-cased on submit); the energy sensor is always kWh.

All totals are integration-side accumulators, and all **survive
restarts**: after every poll they are written to a small per-entry store
in `.storage/`, so a Home Assistant restart, an entry reload or a
reconfiguration picks up exactly where the counters left off. A fresh
install still starts at zero — Strata keeps no lifetime energy figure to
resume from — but from then on the totals only move forward.

To start over on purpose, open the entry's device and press the
**Reset totals** button: it zeroes the energy, both monetary totals and
the token counters (in memory and on disk) and begins fresh integration
windows. That is the right move after, say, changing your electricity
price and not wanting the old rate folded into the running average.

Without any price configured, the energy sensor still accumulates while
the monetary sensors stay `unknown` — set a price and they pick up from
the energy already counted.

## Dashboard section

Strata Monitor ships an optional **Lovelace dashboard section** that puts the
whole picture into one section for every configured Strata server: colourful
`tile` cards for the at-a-glance statistics (connection, model, costs, energy,
GPU power / load / temperature, memory, request rates, queue), plus three
`statistics-graph` cards — a decode-rate line chart over a window you choose,
and tokens-per-day and cost-per-day bar charts covering the current month. It
is an *Automatic section* strategy: it finds the integration's entities from
the entity registry (platform `strata_monitor`), so it works with any number
of servers without hand-wiring entity ids and keeps up as entities appear and
disappear.

### Installing

The section is a front-end module, so it is deployed separately from the
integration — the Marketplace / HACS install only places the integration under
`custom_components/` and does not carry the dashboard file:

1. Copy `dashboard/strata-monitor-section.js` into your Home Assistant
   `config/www/community/strata-monitor/` directory.
2. Add it as a Lovelace **module** resource with URL
   `/local/community/strata-monitor/strata-monitor-section.js` (open your
   dashboard in edit mode and use its **Resources** panel, or
   **Settings → Lovelace Dashboard → Resources** on older builds), then save.
3. On a dashboard that uses a **sections** view, enter edit mode, add a section
   and pick **Strata Monitor** under *Community sections*.

> **Caching:** Home Assistant serves `/local/` assets with long cache headers.
> After editing the module, bump the resource URL (append `?v=2`, `?v=3`, …)
> and hard-reload the dashboard (Cmd/Ctrl-Shift-R) so the browser loads the new
> code instead of the cached copy.

### Section options

Every option is optional — the section renders with sensible defaults when none
are set.

| Option | Default | Description |
| --- | --- | --- |
| `title` | `Strata Monitor` | The section's main heading |
| `entries` | *(all servers)* | Which servers to show. Each item is a config-entry id, an entry title, or `{ entry, name }` — `name` overrides that server's heading. Leave it out to show every server |
| `show_history` | `true` | Include the charts |
| `history_hours` | `24` | Window of the decode-rate line chart; the tokens-per-day and cost-per-day bar charts always cover about a month |

Selecting two or more servers gives each its own heading; a single server only
gets a heading when you give it a `name`. The editor in the dashboard is a
visual form (title field, a checkbox and a display-name field per server, a
charts toggle and a hours dropdown), so you never have to hand-write this
YAML.

### Testing the section

The section's generation logic — the tile layout, heading and per-server
display names, the `entries` allow-list, the chart windows and the title
override — is covered by a host-side Deno harness that needs no Home
Assistant. It also drives the section editor through its `setConfig` / `hass`
lifecycle, so the focus-safe rebuild behaviour is covered too (HA hands out a
fresh `hass` object on every state update; the editor's DOM must only be
rebuilt on genuine config changes, never on a `hass` re-assignment):

```bash
deno run --allow-read dashboard/test-section-strategy.mjs
```

It prints one `PASS` / `FAIL` line per check and exits non-zero on any failure.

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
├── __init__.py          # entry setup / teardown / store cleanup
├── api.py               # async HTTP client for /v1/telemetry
├── binary_sensor.py     # model-loaded binary sensor
├── button.py            # reset-totals button entity
├── config_flow.py       # UI configuration + connectivity/auth validation
├── const.py             # constants
├── coordinator.py       # DataUpdateCoordinator polling the one endpoint
├── sensor.py            # sensor entities for every scalar the snapshot carries
├── parser.py            # defensive snapshot -> flat-field mapping
├── manifest.json        # HACS/HA metadata
├── strings.json
└── translations/en.json
```

End-to-end test harnesses live in [`tests/`](tests/) and run inside the
Home Assistant container against the mock server — see
[`tests/README.md`](tests/README.md).

## AI assistance

This project was built with AI assistance: the implementation, tests and
documentation were written with an AI coding agent, then reviewed, run
and debugged by hand against a live Home Assistant instance and a real
Strata server. Issues, feature requests and pull requests are welcome.

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE)
file for details. It is compatible with the upstream Strata project, which is
also MIT-licensed.
