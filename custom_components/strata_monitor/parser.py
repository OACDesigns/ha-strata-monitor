"""Parsing of Strata's /v1/telemetry snapshot into flat sensor fields.

The snapshot is the versioned telemetry contract (schema_version 1) served
by Strata (Niko1221/Strata):

    {
      "schema_version": 1, "source": "server-v1", "sampled_at": <epoch s>,
      "instance": {"boot_time": <epoch s>, "server": "strata",
                   "id": ..., "state": "ready"|"draining"},
      "model": {"id": ..., "loaded": bool, "context": <tokens>, "vision": {...}},
      "work": {"active": int, "queued": int, "waiting": int,
               "occupied_slots": int, "slots_effective": int,
               "slots_requested": int, "max_queue": int, "oldest_queue_s": s,
               "admission_rejected": int, "queue_timeouts": int,
               "slots": [...], "requests": [...]},
      "rates": {"answer_tok_s": tok/s, "prefill_tok_s": tok/s,
                "answer_window_s": s, "output_tokens_server_counter": int},
      "devices": [{"name": str, "util": %, "mem_used": bytes,
                   "mem_total": bytes, "temp": degC, "power": W,
                   "power_limit": W, "pcie_...": ...}, ...],
      "ram": {"used": bytes, "total": bytes},
      "totals": {"since": epoch s, "requests": int, "prompt_tokens": int,
                 "output_tokens": int},
      ...
    }

Schemas vary between Strata versions, so every extractor is defensive:
missing or unexpected values yield None and never raise.
"""

from __future__ import annotations

import logging
from typing import Any

LOGGER = logging.getLogger(__name__)


def _num(value: Any) -> float | None:
    """Coerce a JSON value to float, or None (bools and junk included)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _int(value: Any) -> int | None:
    """Coerce a JSON value to int, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _text(value: Any) -> str | None:
    """Coerce a JSON value to a non-empty string, or None."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _bool(value: Any) -> bool | None:
    """Coerce a JSON value to bool, or None."""
    if isinstance(value, bool):
        return value
    return None


def _obj(value: Any) -> dict[str, Any]:
    """Return value as a dict, or an empty dict for anything else."""
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    """Return value as a list, or an empty list for anything else."""
    return value if isinstance(value, list) else []


def parse_telemetry(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Map a /v1/telemetry snapshot onto flat StrataData fields.

    Returns a dict keyed by StrataData field names; absent keys simply
    keep their dataclass default (None), which surfaces as "unknown".
    """
    if not isinstance(snapshot, dict):
        return {}

    instance = _obj(snapshot.get("instance"))
    model = _obj(snapshot.get("model"))
    work = _obj(snapshot.get("work"))
    rates = _obj(snapshot.get("rates"))
    ram = _obj(snapshot.get("ram"))
    totals = _obj(snapshot.get("totals"))

    # The first GPU row is the card the server reports for itself; on a
    # single-GPU box normalize_legacy synthesises it from the aggregate
    # fields, so devices[0] is always the main card when one exists.
    devices = _list(snapshot.get("devices"))
    gpu = _obj(devices[0]) if devices else {}

    # Uptime: the snapshot's sample time minus the server's boot time.
    # Both are epoch seconds; guard against a missing/nonsensical pair.
    sampled_at = _num(snapshot.get("sampled_at"))
    boot_time = _num(instance.get("boot_time"))
    uptime = None
    if sampled_at is not None and boot_time is not None:
        delta = sampled_at - boot_time
        if delta >= 0:
            uptime = delta

    return {
        # Model
        "model": _text(model.get("id")),
        "model_loaded": _bool(model.get("loaded")),
        "context_window": _int(model.get("context")),
        # Rates
        "decode_rate": _num(rates.get("answer_tok_s")),
        "prefill_rate": _num(rates.get("prefill_tok_s")),
        # Work in flight
        "active_requests": _int(work.get("active")),
        "queued_requests": _int(work.get("queued")),
        "waiting_requests": _int(work.get("waiting")),
        "occupied_slots": _int(work.get("occupied_slots")),
        "slots_total": _int(work.get("slots_effective")),
        "max_queue": _int(work.get("max_queue")),
        "oldest_queue_s": _num(work.get("oldest_queue_s")),
        "admission_rejected": _int(work.get("admission_rejected")),
        "queue_timeouts": _int(work.get("queue_timeouts")),
        # Hardware: main GPU (bytes stay bytes; sensors convert)
        "gpu_name": _text(gpu.get("name")),
        "gpu_util": _num(gpu.get("util")),
        "vram_used_bytes": _num(gpu.get("mem_used")),
        "vram_total_bytes": _num(gpu.get("mem_total")),
        "gpu_temp_c": _num(gpu.get("temp")),
        "gpu_power_w": _num(gpu.get("power")),
        # System memory
        "ram_used_bytes": _num(ram.get("used")),
        "ram_total_bytes": _num(ram.get("total")),
        # Lifetime totals
        "requests_total": _int(totals.get("requests")),
        "prompt_tokens_total": _int(totals.get("prompt_tokens")),
        "output_tokens_total": _int(totals.get("output_tokens")),
        # Instance
        "uptime_s": uptime,
        "server_state": _text(instance.get("state")),
    }
