"""Mock Strata inference server for local strata_monitor testing.

Answers every endpoint the integration polls, on 0.0.0.0, with counters
that drift over time so the rate / uptime / hardware sensors visibly move.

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
BACKEND = os.environ.get("STRATA_BACKEND", "vulkan")

# Anchor values the drift is computed relative to.
_T0 = time.monotonic()
_VRAM_TOTAL = 8 * (1024**3)  # 8 GiB
_REQ_BASE = 1200
_TOKEN_BASE = 150_000


def _now() -> float:
    return time.monotonic() - _T0


def _tps(t: float) -> float:
    """Tokens per second: smooth wobble around ~42."""
    return 42.0 + 18.0 * math.sin(t / 7.0) + 4.0 * math.sin(t / 2.3)


def _gpu_load(t: float) -> float:
    return 60.0 + 20.0 * math.sin(t / 11.0) + 3.0 * math.sin(t / 3.0)


def _gpu_temp(t: float) -> float:
    return 56.0 + 9.0 * math.sin(t / 13.0)


def _gpu_power(t: float) -> float:
    return 175.0 + 45.0 * math.sin(t / 13.0 + 0.5)


def _vram_used(t: float) -> float:
    # Fraction of the 8 GiB pool that is resident, slowly breathing.
    return _VRAM_TOTAL * (0.80 + 0.06 * math.sin(t / 19.0))


def _context_fill(t: float) -> float:
    # Percentage of the active context window that is filled.
    return 40.0 + 45.0 * abs(math.sin(t / 25.0))


def _uptime(t: float) -> float:
    return 3600.0 + t  # pretend the server has been up an hour already


def _requests(t: float) -> float:
    return _REQ_BASE + t * 0.35


def _tokens(t: float) -> float:
    return _TOKEN_BASE + t * 41.0


class Handler(BaseHTTPRequestHandler):
    server_version = "StrataMock/1.0"

    def _send_json(self, obj: object, status: int = 200) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        path = self.path.rstrip("/")
        t = _now()

        if path == "/health":
            self._send_json({"status": "ok", "uptime": _uptime(t)})
        elif path == "/props":
            self._send_json(
                {
                    "model": MODEL,
                    "backend": BACKEND,
                    "n_ctx": 4096,
                    "n_gpu_layers": 35,
                }
            )
        elif path == "/status":
            self._send_json(
                {
                    "uptime": _uptime(t),
                    "requests_total": _requests(t),
                    "tokens_per_second": _tps(t),
                }
            )
        elif path == "/slots":
            self._send_json(
                {
                    "slots": [
                        {
                            "id": 0,
                            "state": "processing",
                            "context_fill": _context_fill(t),
                        },
                        {"id": 1, "state": "idle", "context_fill": 0.0},
                    ]
                }
            )
        elif path == "/metrics":
            self._send_text(self._metrics(t))
        elif path == "/v1/models":
            self._send_json({"data": [{"id": MODEL, "object": "model"}]})
        elif path == "/v1/telemetry":
            # Telemetry is bearer-gated in real Strata; the mock just answers.
            self._send_json(
                {
                    "tokens_generated": _tokens(t),
                    "requests": _requests(t),
                    "tokens_per_second": _tps(t),
                    "gpu_load_percent": _gpu_load(t),
                    "vram_used_bytes": _vram_used(t),
                    "uptime_seconds": _uptime(t),
                }
            )
        else:
            self._send_json({"error": "not found"}, status=404)

    def _metrics(self, t: float) -> str:
        lines = [
            "# HELP strata_model_loaded Whether a model is resident in memory.",
            "# TYPE strata_model_loaded gauge",
            f"strata_model_loaded {1 if t >= 0 else 0}",
            "# HELP strata_tokens_generated_total Tokens generated since start.",
            "# TYPE strata_tokens_generated_total counter",
            f"strata_tokens_generated_total {_tokens(t)}",
            "# HELP strata_token_generation_per_second Current decode throughput.",
            "# TYPE strata_token_generation_per_second gauge",
            f"strata_token_generation_per_second {_tps(t)}",
            "# HELP strata_uptime_seconds Seconds since server start.",
            "# TYPE strata_uptime_seconds gauge",
            f"strata_uptime_seconds {_uptime(t)}",
            "# HELP strata_gpu_load_percent GPU utilisation.",
            "# TYPE strata_gpu_load_percent gauge",
            f"strata_gpu_load_percent {_gpu_load(t)}",
            "# HELP strata_vram_used_bytes Video memory in use.",
            "# TYPE strata_vram_used_bytes gauge",
            f"strata_vram_used_bytes {_vram_used(t)}",
            "# HELP strata_vram_total_bytes Total video memory.",
            "# TYPE strata_vram_total_bytes gauge",
            f"strata_vram_total_bytes {_VRAM_TOTAL}",
            "# HELP strata_gpu_temperature_celsius GPU temperature.",
            "# TYPE strata_gpu_temperature_celsius gauge",
            f"strata_gpu_temperature_celsius {_gpu_temp(t)}",
            "# HELP strata_gpu_power_watts GPU power draw.",
            "# TYPE strata_gpu_power_watts gauge",
            f"strata_gpu_power_watts {_gpu_power(t)}",
            "# HELP strata_context_fill_percent Active context window fill.",
            "# TYPE strata_context_fill_percent gauge",
            f"strata_context_fill_percent {_context_fill(t)}",
        ]
        return "\n".join(lines) + "\n"

    def log_message(self, fmt: str, *args: object) -> None:  # quiet-ish
        print("[mock-strata] " + (fmt % args))


def main() -> None:
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[mock-strata] listening on 0.0.0.0:{PORT}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
