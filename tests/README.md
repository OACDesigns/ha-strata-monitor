# Tests

End-to-end harnesses for the `strata_monitor` integration. They drive the real
Home Assistant machinery, against the mock Strata server or (where exact
fixtures are needed) against stubbed telemetry, so they catch regressions in
the config / options flows, the persisted energy / cost totals, and outage
retention -- including the price-push availability flicker -- that a syntax
check would miss.

These are **not** pytest suites and do not run on the host: they import
`homeassistant` and the integration from `/config`, which only exist inside the
HA container. Run them through the dev stack.

## Prerequisites

The local stack must be up (the tests talk to the mock Strata server over the
compose network):

```bash
docker compose up -d --build
```

Wait until `mock-strata` reports healthy and the `homeassistant` container is up.

## Running

The `tests/` directory is bind-mounted read-only into the HA container at
`/tests`. Execute a harness with the container's Python:

```bash
docker compose exec -T homeassistant python3 /tests/test_options_flow.py
docker compose exec -T homeassistant python3 /tests/test_pricing_schema.py
docker compose exec -T homeassistant python3 /tests/test_persistence.py
docker compose exec -T homeassistant python3 /tests/test_retention.py
docker compose exec -T homeassistant python3 /tests/test_external_power.py
```

Each harness prints one `PASS` / `FAIL` line per check and exits `0` when every
check passed, `1` otherwise -- so they can be dropped into a script or CI step
as-is.

Or run them all:

```bash
for f in tests/test_*.py; do
  docker compose exec -T homeassistant python3 "/tests/$(basename "$f")" || exit 1
done
```

## What each harness covers

- **`test_options_flow.py`** -- `StrataMonitorOptionsFlow.async_step_init`:
  form prefill (including the pricing fields and the external power sensor), a
  valid reconfigure, the "URL already owned by another entry" collision check,
  an unreachable server, a rejected API key, key rotation, the pricing
  reconfigure cases (fixed price, price entity, both, currency defaulting),
  and the external power sensor cases (accepted and stored, a non-power
  sensor and an unknown entity rejected as `invalid_power_sensor`). Uses
  synthetic entry ids and a documentation-range address for the collision
  target; nothing here points at a real server.

- **`test_pricing_schema.py`** -- the pricing-schema validation contract shared
  by the setup and reconfigure forms: omitted cost-tracking fields validate,
  valid values coerce (`cost_per_kwh` to a non-negative float), and invalid
  input (negative cost, empty-string cost / price entity / power sensor) is
  rejected. Also pins the `power_sensor` selector's config (domain `sensor`,
  device class `power`) -- the contract that filters the UI dropdown to power
  sensors -- and keeps the price entity a plain sensor selector.

- **`test_persistence.py`** -- the running energy / cost totals and the reset
  button, against the real HA `Store` / `DataUpdateCoordinator` machinery with
  a fake config directory and a fake monotonic clock (so energy windows are
  exact): restore from missing / existing / corrupt / unreadable stores, the
  baseline save on the first poll, per-entry store isolation, a simulated
  reload continuing from the persisted totals, the v1-to-v2 store migration
  (the old GPU-only `cost_total` becomes `gpu_cost_total`, the new
  whole-computer `cost_total` starts unknown, and the store is rewritten at
  the current version), the corrupt-store quarantine plus the scoped repair
  issue, the reset button zeroing both monetary totals, persisting the reset
  and re-basing all three integration windows, and store removal on entry
  deletion.
  The corrupt / unreadable scenarios deliberately trip HA's storage-layer
  error logging -- the tracebacks in the output are the proof those paths ran.

- **`test_retention.py`** -- the integration's behaviour when the Strata server
  goes away and comes back. Part one is a pure entity-level check against a
  fake coordinator (no network): it pins the availability / value semantics of
  every sensor description through the pre-first-poll, success, outage, and
  recovery phases -- the four lifetime totals (`energy_total`,
  `gpu_cost_total`, `cost_total`, `cost_per_100k_tokens`) stay available and
  keep their last reading, the `connection` diagnostic stays available and
  reports "unreachable", and everything else follows the coordinator's
  default "unavailable while failing" behaviour. Part two drives the real
  `DataUpdateCoordinator` against the mock Strata server, then swaps its API
  client for a port nothing listens on (the shape of an asleep Strata host) to
  simulate the outage: it asserts the coordinator retains its snapshot, the
  persisted totals are untouched by the failed poll, the sensors built against
  the real coordinator keep their exact pre-outage figures, and recovery
  re-bases the energy window (no integration across the gap) before the next
  window accrues normally on top. Part three is the price-entity regression:
  with a price entity configured, a price push while connected still re-prices
  the snapshot and notifies listeners immediately, while a price push during
  an outage re-prices the snapshot without flipping the poll outcome -- the
  push used to go through `async_set_updated_data`, which forced
  `last_update_success` back to True and resurrected every non-retained
  sensor with its stale pre-outage reading, on the price entity's ~15-minute
  update cadence (exactly the flicker users reported) -- and the pushed price
  survives recovery and prices the fresh window. Uses synthetic entry ids
  (`01ARZ3NDEKTSV4RRFFQ69G5FE` for parts one and two,
  `01ARZ3NDEKTSV4RRFFQ69G5FA` for part three) and throwaway temp config
  directories.

- **`test_external_power.py`** -- the optional external power sensor
  (issue #10), against the real `Store` / `DataUpdateCoordinator` machinery
  but with **no network at all**: the API client is swapped for a stub that
  returns hand-built telemetry snapshots, so the model-loaded flag, GPU power
  and token counters are exact fixtures. It proves the fallback
  (`cost_total` is the GPU-accrued figure without an external sensor), that
  the external and GPU windows accrue independently once one is configured,
  that external cost accrues only while the model is loaded (a not-loaded
  poll re-bases the external and token windows instead of integrating across
  it), that an unreadable power reading accrues nothing without corrupting
  the window, that an outage re-bases both windows, that unpriced entries
  keep monetary totals `None`, that reset zeroes both totals and re-bases
  all three windows, and that the external accumulator persists and
  restores across a reload.

## Notes

- The harnesses bypass HA's own schema validation step (they hand `user_input`
  straight to the handler), so `EntitySelector` id coercion is exercised by the
  live end-to-end run rather than here.
- No real credentials, server addresses, or entry ids appear in these files.
  The collision-target URL is `192.0.2.110` (RFC 5735 documentation space, which
  cannot resolve) and is never dialled; the persistence, retention and
  external-power harnesses use synthetic ULID-shaped entry ids
  (`01ARZ3NDEKTSV4RRFFQ69G5FA`-`FE`) and write their store files to a throwaway
  temp directory, never to the live `.storage/`.
- The optional dashboard section is not covered here: it is a front-end module
  with its own host-side Deno harness (`dashboard/test-section-strategy.mjs`,
  no Home Assistant needed), documented in the main README's
  [Dashboard section](../README.md#dashboard-section).
