"""Data update coordinator for Strata Monitor."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import StrataApi
from .const import CONF_API_KEY, CONF_SCAN_INTERVAL, CONF_URL, DOMAIN
from .parser import parse_health, parse_props, parse_prometheus, parse_slots, parse_status

LOGGER = logging.getLogger(__name__)


@dataclass
class StrataData:
    """Normalised snapshot of everything Strata exposes."""

    connected: bool = False
    model: str | None = None
    backend: str | None = None
    healthy: bool | None = None
    uptime: float | None = None
    requests_total: float | None = None
    tokens_per_second: float | None = None
    tokens_generated_total: float | None = None
    active_slots: float | None = None
    context_fill_percent: float | None = None
    gpu_load_percent: float | None = None
    vram_used_bytes: float | None = None
    vram_total_bytes: float | None = None
    gpu_temperature_celsius: float | None = None
    gpu_power_watts: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class StrataDataUpdateCoordinator(DataUpdateCoordinator[StrataData]):
    """Poll Strata's telemetry endpoints and merge into a single snapshot."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the coordinator."""
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=self._interval(entry))
        self._api = StrataApi.create(
            async_get_clientsession(hass), entry.data.get(CONF_URL, ""), entry.data.get(CONF_API_KEY)
        )
        self._entry = entry

    @staticmethod
    def _interval(entry: ConfigEntry) -> timedelta:
        return timedelta(seconds=max(entry.data.get(CONF_SCAN_INTERVAL, 30), 10))

    async def async_config_entry_first_refresh(self) -> None:
        """Run the first refresh, tolerating a server that isn't up yet.

        The base implementation raises ConfigEntryNotReady when the very
        first refresh fails; we swallow that so the entry still loads (with
        sensors reporting "unknown") and the coordinator keeps polling in
        the background until Strata comes up.
        """
        try:
            await super().async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            LOGGER.warning("Strata server is unreachable at startup; will keep retrying")

    async def _async_update_data(self) -> StrataData:
        """Fetch all Strata endpoints concurrently and merge the results."""
        results = await self._api.gather()
        data = StrataData()
        data.raw = {key: val for key, val in results.items() if val is not None}

        # Any successful endpoint means the server is reachable.
        data.connected = any(val is not None for val in results.values())

        # Model / backend from /props.
        props = parse_props(results.get("props"))
        data.model = props.get("model")
        data.backend = props.get("backend")

        # Readiness from /health.
        data.healthy = parse_health(results.get("health")).get("healthy")

        # Uptime + throughput counters from /status.
        status = parse_status(results.get("status"))
        data.uptime = status.get("uptime")
        data.requests_total = status.get("requests_total")
        data.tokens_per_second = status.get("tokens_per_second")

        # Slot activity + context fill from /slots.
        slot_info = parse_slots(results.get("slots"))
        data.active_slots = slot_info.get("active_slots")
        data.context_fill_percent = slot_info.get("context_fill_percent")

        # Hardware / aggregate metrics from /metrics (Prometheus).
        prom = parse_prometheus(results.get("metrics"))
        if prom:
            data.tokens_generated_total = prom.get("strata_tokens_generated_total")
            if data.tokens_per_second is None:
                data.tokens_per_second = prom.get("strata_token_generation_per_second")
            if data.uptime is None:
                data.uptime = prom.get("strata_uptime_seconds")
            data.gpu_load_percent = prom.get("strata_gpu_load_percent")
            data.vram_used_bytes = prom.get("strata_vram_used_bytes")
            data.vram_total_bytes = prom.get("strata_vram_total_bytes")
            data.gpu_temperature_celsius = prom.get("strata_gpu_temperature_celsius")
            data.gpu_power_watts = prom.get("strata_gpu_power_watts")

        if not data.connected:
            raise UpdateFailed("Strata server is unreachable")

        return data
