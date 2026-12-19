"""Data update coordinator for Strata Monitor."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any
from urllib.parse import urlparse

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import StrataApi, StrataApiAuthError
from .const import CONF_API_KEY, CONF_SCAN_INTERVAL, CONF_URL, DOMAIN, MIN_SCAN_INTERVAL
from .parser import parse_telemetry

LOGGER = logging.getLogger(__name__)


@dataclass
class StrataData:
    """Normalised snapshot of one /v1/telemetry response."""

    model: str | None = None
    model_loaded: bool | None = None
    context_window: int | None = None
    decode_rate: float | None = None
    prefill_rate: float | None = None
    active_requests: int | None = None
    queued_requests: int | None = None
    waiting_requests: int | None = None
    occupied_slots: int | None = None
    slots_total: int | None = None
    max_queue: int | None = None
    oldest_queue_s: float | None = None
    admission_rejected: int | None = None
    queue_timeouts: int | None = None
    gpu_name: str | None = None
    gpu_util: float | None = None
    vram_used_bytes: float | None = None
    vram_total_bytes: float | None = None
    gpu_temp_c: float | None = None
    gpu_power_w: float | None = None
    ram_used_bytes: float | None = None
    ram_total_bytes: float | None = None
    requests_total: int | None = None
    prompt_tokens_total: int | None = None
    output_tokens_total: int | None = None
    uptime_s: float | None = None
    server_state: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class StrataDataUpdateCoordinator(DataUpdateCoordinator[StrataData]):
    """Poll Strata's /v1/telemetry endpoint and normalise the snapshot."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the coordinator."""
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=self._interval(entry))
        self._api = StrataApi.create(
            async_get_clientsession(hass), entry.data.get(CONF_URL, ""), entry.data.get(CONF_API_KEY)
        )
        self._entry = entry

    @property
    def device_info(self) -> dict[str, Any]:
        """Device registration for the Strata server this entry polls.

        Every sensor and binary sensor of the config entry hangs off this
        one device, so a Strata server shows up as a single device in the
        UI with all its metrics underneath.
        """
        url = self._entry.data.get(CONF_URL, "")
        host = urlparse(url).netloc
        return {
            "identifiers": {(DOMAIN, self._entry.entry_id)},
            "name": f"Strata @ {host}" if host else "Strata",
            "manufacturer": "Strata",
            "model": "Inference server",
            "configuration_url": url or None,
        }

    @staticmethod
    def _interval(entry: ConfigEntry) -> timedelta:
        return timedelta(seconds=max(entry.data.get(CONF_SCAN_INTERVAL, 30), MIN_SCAN_INTERVAL))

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
        """Fetch the telemetry snapshot and map it onto StrataData."""
        try:
            snapshot = await self._api.async_get_telemetry()
        except StrataApiAuthError as err:
            LOGGER.warning("Strata rejected the configured API key: %s", err)
            raise UpdateFailed("Strata rejected the API key; check the configured key") from err

        if snapshot is None:
            raise UpdateFailed("Strata server is unreachable")

        data = StrataData(**parse_telemetry(snapshot))
        data.raw = snapshot
        return data
