"""Parsing helpers that normalise Strata telemetry into a flat data dict.

Strata's JSON schemas are not formally documented, so every extractor is
defensive: unknown or missing keys yield None and never raise.
"""

from __future__ import annotations

import logging
import re
from typing import Any

LOGGER = logging.getLogger(__name__)

# Matches Prometheus exposition lines like:
#   strata_token_generation_per_second{slot="0"} 12.34
_PROM_LINE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)\s*(?:\{(?P<labels>[^}]*)\})?\s+(?P<value>[-+]?[0-9.eE+-]+(?:\s+(?:"
    r"NaN|[-+]?Inf(?:inity)?"
    r"))?)$"
)


def _num(value: Any) -> float | None:
    """Coerce a JSON value to float, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _first(d: dict[str, Any], *keys: str) -> Any:
    """Return the first present (non-None) value among candidate keys."""
    for key in keys:
        val = d.get(key)
        if val is not None:
            return val
    return None


def parse_props(props: dict[str, Any] | None) -> dict[str, Any]:
    """Extract model/backend info from /props."""
    out: dict[str, Any] = {}
    if not isinstance(props, dict):
        return out

    model = _first(
        props,
        "model",
        "model_name",
        "model_path",
        "model_id",
    )
    if isinstance(model, dict):  # nested object, e.g. {"name": ..., "path": ...}
        model = _first(model, "name", "path", "id", "file")
    if model is not None:
        out["model"] = str(model)

    backend = _first(props, "backend", "engine", "inference_engine")
    if backend is not None:
        out["backend"] = str(backend)

    return out


def parse_status(status: dict[str, Any] | None) -> dict[str, Any]:
    """Extract uptime / request / throughput counters from /status."""
    out: dict[str, Any] = {}
    if not isinstance(status, dict):
        return out

    # Uptime: seconds since server start.
    uptime = _first(status, "uptime", "uptime_seconds", "server_uptime", "uptime_secs")
    if uptime is None:
        started = _first(status, "started_at", "start_time", "started")
        if isinstance(started, (int, float)):
            import time

            out["uptime"] = max(time.time() - float(started), 0.0)
    else:
        out["uptime"] = _num(uptime)

    # Request totals.
    total = _first(status, "requests_total", "total_requests", "request_count", "num_requests")
    if total is not None:
        out["requests_total"] = _num(total)

    # Throughput (tokens/sec), if exposed as a scalar.
    tps = _first(status, "tokens_per_second", "token_speed", "tps", "generation_speed")
    if tps is not None:
        out["tokens_per_second"] = _num(tps)

    return out


def parse_slots(slots: dict[str, Any] | list[Any] | None) -> dict[str, Any]:
    """Summarise /slots into aggregate state.

    Looks for the slot currently processing and reports context fill.
    """
    out: dict[str, Any] = {}
    if isinstance(slots, list):
        slot_list = slots
    elif isinstance(slots, dict):
        slot_list = _first(slots, "slots", "slot_states", "states")
        if isinstance(slot_list, list):
            pass
        else:
            return out
    else:
        return out

    active = 0
    max_fill = None
    for slot in slot_list:
        if not isinstance(slot, dict):
            continue
        state = _first(slot, "state", "status", "processing")
        if isinstance(state, bool) and state:
            active += 1
        elif isinstance(state, str) and state.lower() in ("processing", "active", "generating", "busy"):
            active += 1
        fill = _first(slot, "context_fill", "context_percent", "ctx_used", "n_ctx_used")
        fill_num = _num(fill)
        if fill_num is not None and (max_fill is None or fill_num > max_fill):
            max_fill = fill_num

    if active:
        out["active_slots"] = float(active)
    if max_fill is not None:
        out["context_fill_percent"] = max_fill

    return out


def parse_health(health: dict[str, Any] | None) -> dict[str, Any]:
    """Extract simple readiness flags from /health."""
    out: dict[str, Any] = {}
    if not isinstance(health, dict):
        return out

    status = _first(health, "status", "state", "ok")
    if isinstance(status, bool):
        out["healthy"] = status
    elif isinstance(status, str):
        out["healthy"] = status.lower() in ("ok", "healthy", "ready", "up")
    return out


def parse_prometheus(text: str | None) -> dict[str, float]:
    """Parse Prometheus text exposition into {metric_name: value}.

    Only the last-seen value per metric name is kept (ignores labels),
    which is sufficient for single-GPU single-model Strata instances.
    """
    out: dict[str, float] = {}
    if not text:
        return out
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        match = _PROM_LINE.match(line)
        if not match:
            continue
        name = match.group("name")
        raw = match.group("value")
        try:
            value = float(raw)
        except ValueError:
            continue
        if value != value or value in (float("inf"), float("-inf")):  # NaN / Inf
            continue
        out[name] = value
    return out


def prom_value(metrics: dict[str, float], *names: str) -> float | None:
    """Look up the first present metric from a list of candidate names."""
    for name in names:
        if name in metrics:
            return metrics[name]
    return None
