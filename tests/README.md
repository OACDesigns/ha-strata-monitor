# Tests

End-to-end harnesses for the `strata_monitor` integration. They drive the real
Home Assistant flow machinery against the mock Strata server, so they catch
regressions in the config / options flows that a syntax check would miss.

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

## Notes

- The harnesses bypass HA's own schema validation step (they hand `user_input`
  straight to the handler), so `EntitySelector` id coercion is exercised by the
  live end-to-end run rather than here.
- No real credentials, server addresses, or entry ids appear in these files.
  The collision-target URL is `192.0.2.110` (RFC 5735 documentation space, which
  cannot resolve) and is never dialled.
