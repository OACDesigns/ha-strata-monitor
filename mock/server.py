"""Mock Strata inference server for local strata_monitor testing.

Serves the same two surfaces the real Strata server does for this
integration:

  GET /health           -- liveness probe (compose healthcheck).
  GET /v1/telemetry     -- the versioned telemetry contract (schema_version 1),
                           built to match normalize_legacy() + the server
                           handler in Niko1221/Strata, with drifting values
                           so the rate / hardware / queue sensors visibly move.

Auth: like the real server, /v1/telemetry is open unless STRATA_API_KEY or
STRATA_TELEMETRY_KEY is set; when set, the key must arrive as
`Authorization: Bearer <key>` or `x-api-key`, else a 401 with the same error
body the real server sends.

Standard library only -- no third-party dependencies -- so the container
stays tiny. Run with:  python server.py  (port defaults to 8080).
"""

from __future__ import annotations

import json
import math
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
MODEL = os.environ.get("STRATA_MODEL", "strata-7b-q4_k_m")
CONTEXT_TOKENS = int(os.environ.get("STRATA_CONTEXT", "8192"))
SLOTS = int(os.environ.get("STRATA_SLOTS", "2"))
# Optional gating, mirroring the real server's api_key / telemetry_key.
API_KEY = os.environ.get("STRATA_API_KEY") or None
TELEMETRY_KEY = os.environ.get("STRATA_TELEMETRY_KEY") or None

# Anchors the drift is computed relative to.
_BOOT = time.time() - 3600.0  # pretend the server came up an hour ago
_T0 = time.monotonic()
_GIB = 1024**3
_VRAM_TOTAL = int(8 * _GIB)
_RAM_TOTAL = int(32 * _GIB)
_REQ_BASE = 1200
_TOKEN_BASE = 150_000


def _t() -> float:
    return time.monotonic() - _T0


def _answer_tok_s(t: float) -> float:
    """Decode rate: smooth wobble around ~42 tok/s."""
    return 42.0 + 18.0 * math.sin(t / 7.0) + 4.0 * math.sin(t / 2.3)


def _prefill_tok_s(t: float) -> float:
    """Prompt-ingest rate: slower and steadier than decode."""
    return 310.0 + 40.0 * math.sin(t / 17.0)


def _gpu_util(t: float) -> float:
    return 60.0 + 20.0 * math.sin(t / 11.0) + 3.0 * math.sin(t / 3.0)


def _gpu_temp(t: float) -> float:
    return 56.0 + 9.0 * math.sin(t / 13.0)


def _gpu_power(t: float) -> float:
    return 175.0 + 45.0 * math.sin(t / 13.0 + 0.5)


def _vram_used(t: float) -> int:
    return int(_VRAM_TOTAL * (0.80 + 0.06 * math.sin(t / 19.0)))


def _ram_used(t: float) -> int:
    return int(_RAM_TOTAL * (0.35 + 0.10 * math.sin(t / 23.0)))


def _slot_states(t: float) -> list[str]:
    """Slot states cycle idle -> reading -> decoding so occupancy drifts."""
    states = []
    for i in range(SLOTS):
        phase = (t + i * 7.0) % 24.0
        if phase < 14.0:
            states.append("decoding")
        elif phase < 17.0:
            states.append("reading")
        else:
            states.append("idle")
    return states


def _queued(t: float) -> int:
    # Occasionally one request lingers in the queue.
    return 1 if 20.0 <= (t % 45.0) < 30.0 else 0


def _requests_total(t: float) -> int:
    return int(_REQ_BASE + t * 0.35)


def _output_tokens(t: float) -> int:
    return int(_TOKEN_BASE + t * 41.0)


def _prompt_tokens(t: float) -> int:
    return int(_TOKEN_BASE // 3 + t * 9.0)


class Handler(BaseHTTPRequestHandler):
    server_version = "StrataMock/1.0"

    def _send_json(self, obj: object, status: int = 200) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized_telemetry(self) -> bool:
        """Same rule as the real server: open when no keys are configured."""
        if not API_KEY and not TELEMETRY_KEY:
            return True
        auth = self.headers.get("Authorization", "")
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else self.headers.get("x-api-key", "")
        if (API_KEY and given == API_KEY) or (TELEMETRY_KEY and given == TELEMETRY_KEY):
            return True
        self._send_json(
            {"error": {"type": "authentication_error", "message": "missing or wrong telemetry key"}},
            status=401,
        )
        return False

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        path = self.path.split("?")[0].rstrip("/")
        if path == "/health":
            self._send_json({"status": "ok", "model": MODEL})
        elif path == "/v1/telemetry":
            if self._authorized_telemetry():
                self._send_json(self._telemetry())
        else:
            self._send_json({"error": {"message": "not found"}}, status=404)

    def _telemetry(self) -> dict:
        """One normalized /v1/telemetry snapshot, shaped like the real server's."""
        t = _t()
        now = time.time()
        states = _slot_states(t)
        slots = [
            {
                "slot": i,
                "group": None,
                "replica": None,
                "request_id": f"req-{i}" if state != "idle" else None,
                "state": state,
                "held_tokens": int(_answer_tok_s(t) * 30) if state != "idle" else 0,
                "prompt_tokens": 512 if state != "idle" else 0,
                "prompt_read": 512 if state in ("reading", "decoding") else 0,
                "generated": int(_answer_tok_s(t) * 20) if state == "decoding" else 0,
                "elapsed_s": round(12.0 + i * 3.0 + t % 20.0, 2) if state != "idle" else None,
                "tok_s": round(_answer_tok_s(t), 2) if state == "decoding" else None,
            }
            for i, state in enumerate(states)
        ]
        occupied = sum(1 for s in states if s != "idle")
        active = sum(1 for s in states if s in ("reading", "decoding"))
        queued = _queued(t)
        in_flight_tokens = sum(s["generated"] for s in slots)

        return {
            "schema_version": 1,
            "source": "server-v1",
            "sampled_at": now,
            "instance": {
                "boot_time": _BOOT,
                "server": "strata",
                "id": "mock-strata-instance",
                "state": "ready",
            },
            "model": {
                "id": MODEL,
                "loaded": True,
                "context": CONTEXT_TOKENS,
                "vision": False,
            },
            "work": {
                "slots_requested": SLOTS,
                "slots_effective": SLOTS,
                "active": active,
                "queued": queued,
                "waiting": 0,
                "outside_slots": 0,
                "occupied_slots": occupied,
                "groups": None,
                "requests": [],
                "requests_omitted": 0,
                "max_queue": 32,
                "queue_timeout_s": 300.0,
                "queue_timeouts": int(t / 600),
                "admission_limit": 64,
                "admission_reserved": 0,
                "admission_rejected": int(t / 900),
                "oldest_queue_s": round(3.0 + (t % 10.0), 2) if queued else 0.0,
                "client_disconnect_cancels": True,
                "slots": slots,
            },
            "rates": {
                "answer_tok_s": round(_answer_tok_s(t), 2),
                "answer_window_s": 10.0,
                "prefill_tok_s": round(_prefill_tok_s(t), 2),
                "output_tokens_server_counter": _output_tokens(t) + in_flight_tokens,
            },
            "topology": {"mode": None, "stages": []},
            "devices": [
                {
                    "index": 0,
                    "name": "Mock GPU (strata-7b target)",
                    "mem_used": _vram_used(t),
                    "mem_total": _VRAM_TOTAL,
                    "util": round(_gpu_util(t), 1),
                    "temp": round(_gpu_temp(t), 1),
                    "power": round(_gpu_power(t), 1),
                    "power_limit": 250.0,
                    "pcie_gen": 4,
                    "pcie_gen_max": 4,
                    "pcie_width": 16,
                    "pcie_width_max": 16,
                }
            ],
            "ram": {"used": _ram_used(t), "total": _RAM_TOTAL},
            "recent": [],
            "totals": {
                "since": _BOOT,
                "requests": _requests_total(t),
                "prompt_tokens": _prompt_tokens(t),
                "output_tokens": _output_tokens(t),
            },
            "activity": {"last_seq": int(t), "events": []},
            "quality": {
                "request_correlation": "reported",
                "per_device": "measured",
                "telemetry": "available",
                "batch_window_rows": "unavailable",
                "batch_window_source": None,
                "stage_in_flight": "unavailable",
                "stage_in_flight_source": None,
                "placement": "unavailable",
            },
        }

    def log_message(self, fmt: str, *args: object) -> None:  # quiet-ish
        print("[mock-strata] " + (fmt % args))


def main() -> None:
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[mock-strata] listening on 0.0.0.0:{PORT}")
    if API_KEY or TELEMETRY_KEY:
        print("[mock-strata] /v1/telemetry is key-gated")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()