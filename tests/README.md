# Tests

End-to-end harnesses for the `strata_monitor` integration. They drive the real
Home Assistant machinery against the mock Strata server, so they catch
regressions in the config / options flows, the persisted energy / cost totals,
and outage retention that a syntax check would miss.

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
  form prefill (including the pricing fields), a valid reconfigure, the
  "URL already owned by another entry" collision check, an unreachable server,
  a rejected API key, key rotation, and the pricing reconfigure cases (fixed
  price, price entity, both, currency defaulting). Uses synthetic entry ids and
  a documentation-range address for the collision target; nothing here points
  at a real server.

- **`test_pricing_schema.py`** -- the pricing-schema validation contract shared
  by the setup and reconfigure forms: omitted pricing fields validate, valid
  values coerce (`cost_per_kwh` to a non-negative float), and invalid input
  (negative cost, empty-string cost / price entity) is rejected.

- **`test_persistence.py`** -- the running energy / cost totals and the reset
  button, against the real HA `Store` / `DataUpdateCoordinator` machinery with
  a fake config directory and a fake monotonic clock (so energy windows are
  exact): restore from missing / existing / corrupt / unreadable stores, the
  baseline save on the first poll, per-entry store isolation, a simulated
  reload continuing from the persisted totals, the corrupt-store quarantine
  plus the scoped repair issue, the reset button zeroing, persisting and
  re-basing the integration window, and store removal on entry deletion.
  The corrupt / unreadable scenarios deliberately trip HA's storage-layer
  error logging -- the tracebacks in the output are the proof those paths ran.

- **`test_retention.py`** -- the integration's behaviour when the Strata server
  goes away and comes back. Part one is a pure entity-level check against a
  fake coordinator (no network): it pins the availability / value semantics of
  every sensor description through the pre-first-poll, success, outage, and
  recovery phases -- the three lifetime totals (`energy_total`,
  `cost_total`, `cost_per_100k_tokens`) stay available and keep their last
  reading, the `connection` diagnostic stays available and reports
  "unreachable", and everything else follows the coordinator's default
  "unavailable while failing" behaviour. Part two drives the real
  `DataUpdateCoordinator` against the mock Strata server, then swaps its API
  client for a port nothing listens on (the shape of an asleep Strata host) to
  simulate the outage: it asserts the coordinator retains its snapshot, the
  persisted totals are untouched by the failed poll, the sensors built against
  the real coordinator keep their exact pre-outage figures, and recovery
  re-bases the energy window (no integration across the gap) before the next
  window accrues normally on top. Uses a synthetic entry id
  (`01ARZ3NDEKTSV4RRFFQ69G5FE`) and a throwaway temp config directory.

## Notes

- The harnesses bypass HA's own schema validation step (they hand `user_input`
  straight to the handler), so `EntitySelector` id coercion is exercised by the
  live end-to-end run rather than here.
- No real credentials, server addresses, or entry ids appear in these files.
  The collision-target URL is `192.0.2.110` (RFC 5735 documentation space, which
  cannot resolve) and is never dialled; the persistence and retention harnesses
  use synthetic ULID-shaped entry ids (`01ARZ3NDEKTSV4RRFFQ69G5FA`-`FE`) and
  write their store files to a throwaway temp directory, never to the live
  `.storage/`.
