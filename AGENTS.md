# AGENTS.md

Guidance for AI coding agents working in this repository. Read this before
changing anything. The rules below were agreed with the maintainer over the
life of the project — do not relax or "improve" them without asking.

## What this is

`strata_monitor` is a Home Assistant **custom integration** that polls a Strata
LLM inference server (the server from Niko1221/Strata) and exposes its
telemetry as entities: GPU load / power / temperature / VRAM, token counters,
queue statistics, a connection diagnostic, and lifetime energy / cost totals.

- Target endpoint: **`GET /v1/telemetry` only** (versioned telemetry contract,
  schema_version 1). Never add or poll any other endpoint.
- Auth: when the Strata server has no key configured it answers without auth;
  otherwise the key is sent as `Authorization: Bearer <key>` (or `x-api-key`).
- Verified against Home Assistant **2026.12.2** — the version pinned in
  `hacs.json` and in the dev stack (`docker-compose.yml`). Keep both in sync
  when bumping.
- MIT licensed, copyright "Oisin Conolly" 2026; manifest `codeowners` is
  `["@OACDesigns"]`.

## Repository layout

```
custom_components/strata_monitor/   the integration (HA loads it from here)
  __init__.py        setup/teardown, platform wiring, store removal,
                     legacy unique-id migration
  api.py             StrataApi: one async_get_telemetry(); returns None on
                     unreachable / non-200 / non-JSON, raises on auth errors
  config_flow.py     setup + reconfigure forms (URL, key, scan interval,
                     pricing)
  coordinator.py     DataUpdateCoordinator subclass: polling, energy/cost
                     accrual, persistence, reset
  sensor.py          all sensors, incl. the outage-retention `available`
                     override
  binary_sensor.py   model_loaded
  button.py          per-entry "reset totals" button
  parser.py          raw telemetry -> StrataData
  const.py           DOMAIN, config keys, defaults, STORAGE_VERSION, etc.
  strings.json       English source strings
  translations/en.json   MUST stay byte-identical in content to strings.json
  manifest.json      integration metadata (version, iot_class local_polling)
  brand/             icons
dashboard/           Lovelace "Automatic section" strategy + Deno harness
mock/server.py       mock Strata server for the dev stack
tests/               harnesses (see "Testing" below)
README.md            user-facing docs (install via marketplace / HACS / manual)
docker-compose.yml   dev stack: HA 2026.12.2 + mock-strata
```

## Hard rules

1. **Never commit real infrastructure details.** The maintainer's real Strata
   server address and its API key exist only in his live HA instance. They
   must never appear in committed code, tests, docs, or commit messages.
   Tests use synthetic ULID-shaped entry ids
   (`01ARZ3NDEKTSV4RRFFQ69G5FA`–`FE`) and documentation-range addresses
   (`192.0.2.110`, RFC 5735 — never dialled).
2. **`strings.json` and `translations/en.json` are mirrored identically.**
   Every string added to one goes into the other.
3. **Close GitHub issues via commits, never by hand:** reference them in the
   commit message (`Fixes #N`). The maintainer pushes; the issues close on
   push to the default branch.
4. **The agent never pushes, merges, tags, or releases** outside the
   `/release` skill. Commit on `dev` only; the maintainer runs `git push`
   and the `dev` → `main` merge. A `gh` CLI **is** installed and
   authenticated on this host (account `OACDesigns`, `repo` scope) — use it
   for repo queries and releases when needed.
   **Exception:** the `/release` skill (`.opencode/skills/release/`) is the
   agreed path for tagging and releasing. It may bump the manifest, commit
   on `main`, create + push the `vX.Y.Z` tag, and publish the GitHub
   release with `gh` — but only when the user explicitly asks for a release
   and has approved the version. It never merges `dev`.
5. **Tests must run for collaborators with no special access:** everything a
   harness needs lives in the repo and runs inside the HA container via
   `docker compose`. No sensitive info, no host-specific paths, no network
   assumptions beyond the compose network.
6. **Commit style:** conventional commits scoped to the integration —
   `feat(strata_monitor): ...`, `fix(strata_monitor): ...`, `docs: ...`.
   Explain *why* in the body, especially for behaviour changes.

## Integration design decisions

These are settled; implement new work consistently with them.

- **Multiple servers, multiple entries.** Each config entry is one Strata
  server with its own device and entity set (entry data keyed by URL).
  Entries are reconfigurable after setup via the options flow.
- **Pricing.** A price *entity* wins over a fixed `cost_per_kwh`; `currency`
  defaults to `"EUR"` and comes from the price entity when one is set, else
  from the entry. Token tracking only accrues **while a price is known** —
  without pricing, `cost_total` / `cost_per_100k_tokens` stay `None`
  (unknown), they are never fabricated.
- **Persistence.** Per-entry HA `Store` at `.storage/strata_monitor.<entry_id>`,
  `STORAGE_VERSION = 1` (bump it when the payload shape changes). Restored
  before the first refresh, saved after every successful poll; removed in
  `async_remove_entry`. A corrupt store is quarantined, reported via a scoped
  repair issue, and rebuilt from zero.
- **Reset.** One `button` entity per entry (`Reset totals`). Resetting
  re-bases `_last_poll` / `_last_tokens` to `None`, so the first poll after
  a reset only re-establishes the baseline — it does not integrate across the
  reset moment.
- **Outage retention.** `sensor.py` defines `_RETAINED_KEYS`
  (`energy_total`, `cost_total`, `cost_per_100k_tokens`) and overrides
  `StrataSensor.available`: retained sensors stay available while the
  coordinator still holds a snapshot (`last_update_success or data is not
  None`), so brief server outages (host asleep) leave no holes in the
  history. The `connection` diagnostic is always available — its job is to
  report outages ("unreachable"), and going unavailable would hide exactly
  that. Every other sensor keeps HA's default
  `CoordinatorEntity.available` behaviour.
- **No double counting.** The coordinator re-bases the energy window
  (`_last_poll = None`) whenever a poll fails, so energy accrued *across* an
  outage gap is never integrated on recovery. The next successful poll
  accrues a fresh window on top of the retained totals.
- **Scan interval** is user-configurable with `MIN_SCAN_INTERVAL = 10`
  seconds; default 30. Request timeout 10 s.
- **Marketplace install** is the primary documented route (badge
  `marketplace_repository` + `config_flow_start`, Settings → Marketplace,
  HA 2026.11+); the HACS badge and the manual-install fallback are kept.
  The README also carries the AI-assistance note (issue #4 requirement).
- **Dashboard section editor is focus-safe.** The section builds its DOM
  once and rebuilds only when the config *genuinely* changes (guards in
  `dashboard/strata-monitor-section.js`). HA hands out a fresh `hass`
  object on every state update, so object identity never means "nothing
  changed" — rebuilding on every assignment tore down focused inputs
  mid-typing. `fire()` records the fired config in `this._config` so HA's
  echoed `setConfig()` is absorbed by the guard instead of triggering a
  rebuild. Never reintroduce a rebuild-on-`hass` path.

## Dev stack

```bash
docker compose up -d --build
```

- HA at http://localhost:8123 (finish onboarding, then add the integration
  under Settings → Devices & Services → "Strata Monitor").
- The mock Strata server is **only reachable in-network** as
  `http://mock-strata:8080` — `127.0.0.1` will *not* reach it from inside the
  HA container.
- The integration and the tests are bind-mounted read-only
  (`/config/custom_components/strata_monitor`, `/tests`); edits on the host
  are picked up, but HA must be restarted to load new integration code.
- The dashboard module is bind-mounted the same way
  (`./dashboard` → `/config/www/community/strata-monitor`), so host edits to
  `dashboard/strata-monitor-section.js` are live in the container
  immediately — no `docker compose cp`. The browser still caches `/local/`
  assets, so after an edit bump the resource `?v=` in
  `.storage/lovelace_resources` (or hard-reload), as the README's Caching
  note describes.
- **Docker Desktop (macOS) gotcha:** bind mounts can go stale and appear
  empty inside the container after host-side edits. If a file "is missing"
  in the container, `docker compose restart homeassistant` re-establishes
  the mount (and loads new code). Check `/proc/mounts` before suspecting
  the host file.
- The mock's values drift with real time (power ≈ `175 + 45·sin(t/13 + 0.5)`
  W, requests +0.35/s, output tokens +41/s, prompt tokens +9/s). Its lifetime
  counters are integer functions of real time, so two polls milliseconds
  apart can show a zero token delta — sleep briefly between polls in
  harnesses if you need accrual.

## Testing

Five harnesses in `tests/`, **not** pytest — they import `homeassistant` and
the integration from `/config`, which only exist inside the HA container:

```bash
docker compose exec -T homeassistant python3 /tests/test_options_flow.py
docker compose exec -T homeassistant python3 /tests/test_pricing_schema.py
docker compose exec -T homeassistant python3 /tests/test_persistence.py
docker compose exec -T homeassistant python3 /tests/test_retention.py
docker compose exec -T homeassistant python3 /tests/test_external_power.py
# or all of them:
for f in tests/test_*.py; do
  docker compose exec -T homeassistant python3 "/tests/$(basename "$f")" || exit 1
done
```

Each harness prints one `PASS` / `FAIL` line per check and exits `0` only if
everything passed. Harness conventions (mirror these in new harnesses):

- `import homeassistant` **first** (its `__init__` aliases
  `voluptuous -> probatio`, exactly as it does before custom integrations
  load), then `sys.path.insert(0, "/config")`.
- Small fakes (`FakeHass` / `FakeClock` / `FakeConfig` / `FakeBus`) stand in
  for the parts of `hass` the machinery touches; patch
  `coord_mod.async_get_clientsession` for the API client's session.
- `object.__setattr__(entry, "state", ConfigEntryState.SETUP_IN_PROGRESS)`
  around `async_config_entry_first_refresh()` — HA refuses the first refresh
  in any other entry state. (Do not pass `data_source` to `ConfigEntry`; it
  is not a valid kwarg in this HA version.)
- Synthetic entry ids and a throwaway temp config dir — never the live
  `.storage/`.
- Simulate an outage by swapping the coordinator's API client for a dead
  port (`StrataApi.create(session, "http://127.0.0.1:1", None)`); connection
  refusal is immediate, which is the shape of an asleep Strata host.
- Deliberately broken scenarios (corrupt store, unreachable server) may trip
  HA's error logging — the tracebacks in the output are the proof those paths
  ran; that is expected, not a failure.
- Syntax-check on the host first (`python3 -m py_compile ...`), then run in
  the container.

The dashboard section's front-end harness lives in `dashboard/`, not
`tests/`, and runs **on the host** — the HA image has no JS runtime:

```bash
deno run --allow-read dashboard/test-section-strategy.mjs
```

Deno 2.x is installed on this host (`/usr/local/bin/deno`). The harness
drives the section strategy and the editor's `setConfig`/`hass` lifecycle
(40 checks) and exits `0` only if everything passed. Run it alongside the
Python harnesses for any change under `dashboard/`. It is the one harness
that cannot follow the container pattern above — front-end code has no
runtime inside the HA image.

## Verification aids

- **State history / live behaviour:** query the recorder inside the HA
  container:
  `SELECT m.entity_id, st.state, datetime(st.last_updated_ts,'unixepoch')
   FROM states st JOIN states_meta m ON st.metadata_id=m.metadata_id
   WHERE m.entity_id LIKE '%strata%' ORDER BY m.entity_id, st.last_updated_ts DESC`
  from `/config/home-assistant_v2.db`. This is how retention, persistence
  and recovery were verified live.
- There is **no long-lived HA API token** for the agent; anything needing
  authenticated API calls is verified through the recorder DB, the
  `.storage/` files, or by asking the maintainer to act. The **in-app
  browser** *is* available and can open the local dev stack
  (http://localhost:8123) — the dashboard redesign was browser-verified in
  view and edit modes this way — so front-end behaviour can be checked
  directly.
- `py_compile` on the host catches syntax errors instantly; the container run
  is the real check.

## Workflow summary

1. Work on `dev`; keep `main` untouched.
2. One logical change per commit, conventional-commit style, `Fixes #N` when
   closing an issue.
3. All test harnesses green before committing behaviour changes — the five
   Python harnesses (container) and the Deno harness for `dashboard/`
   (host; see Testing); add a new harness (or extend an existing one) for
   new behaviour — see `tests/README.md`, which must be updated in the
   same commit.
4. Verify live behaviour through the dev stack when the change is
   user-visible.
5. Stop there: hand the maintainer the push / merge steps; tagging and
   releasing go through the `/release` skill, and only on explicit request.