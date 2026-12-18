"""HTTP client for the Strata telemetry API."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    ENDPOINT_HEALTH,
    ENDPOINT_METRICS,
    ENDPOINT_PROPS,
    ENDPOINT_SLOTS,
    ENDPOINT_STATUS,
    ENDPOINT_TELEMETRY,
)

LOGGER = logging.getLogger(__name__)


class StrataApiError(Exception):
    """Raised when a Strata API call fails in an unexpected way."""


class StrataApi:
    """Thin async client over Strata's local HTTP API.

    All Strata endpoints return JSON except /metrics, which returns
    Prometheus text exposition format by default.
    """

    def __init__(self, session: aiohttp.ClientSession, url: str, api_key: str | None) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._api_key = api_key

    @classmethod
    def create(cls, session: "aiohttp.ClientSession", url: str, api_key: str | None) -> "StrataApi":
        """Create an API client bound to the given aiohttp session."""
        return cls(session, url, api_key)

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _get_json(self, path: str) -> dict[str, Any] | list[Any]:
        """GET a JSON endpoint, raising StrataApiError on transport failures."""
        url = f"{self._url}{path}"
        try:
            async with self._session.get(url, headers=self._headers()) as resp:
                resp.raise_for_status()
                return await resp.json()
        except aiohttp.ClientError as err:
            raise StrataApiError(f"Error connecting to Strata at {url}: {err}") from err
        except ValueError as err:  # invalid JSON
            raise StrataApiError(f"Invalid JSON from Strata at {url}: {err}") from err

    async def async_get_health(self) -> dict[str, Any] | None:
        """Fetch /health. Returns None if the endpoint is unavailable."""
        try:
            return await self._get_json(ENDPOINT_HEALTH)
        except StrataApiError:
            LOGGER.debug("Strata /health unavailable", exc_info=True)
            return None

    async def async_get_props(self) -> dict[str, Any] | None:
        """Fetch /props (model, backend, server settings)."""
        try:
            return await self._get_json(ENDPOINT_PROPS)
        except StrataApiError:
            LOGGER.debug("Strata /props unavailable", exc_info=True)
            return None

    async def async_get_status(self) -> dict[str, Any] | None:
        """Fetch /status (uptime, request counts, throughput)."""
        try:
            return await self._get_json(ENDPOINT_STATUS)
        except StrataApiError:
            LOGGER.debug("Strata /status unavailable", exc_info=True)
            return None

    async def async_get_slots(self) -> dict[str, Any] | None:
        """Fetch /slots (per-slot processing state, context fill)."""
        try:
            return await self._get_json(ENDPOINT_SLOTS)
        except StrataApiError:
            LOGGER.debug("Strata /slots unavailable", exc_info=True)
            return None

    async def async_get_metrics(self) -> str | None:
        """Fetch /metrics in Prometheus text format."""
        url = f"{self._url}{ENDPOINT_METRICS}"
        headers = {**self._headers(), "Accept": "text/plain"}
        try:
            async with self._session.get(url, headers=headers) as resp:
                resp.raise_for_status()
                return await resp.text()
        except aiohttp.ClientError as err:
            LOGGER.debug("Strata /metrics unavailable: %s", err)
            return None
        except ValueError as err:
            LOGGER.debug("Strata /metrics unreadable: %s", err)
            return None

    async def async_get_telemetry(self) -> dict[str, Any] | None:
        """Fetch /v1/telemetry (requires STRATA_TELEMETRY_KEY as bearer)."""
        try:
            return await self._get_json(ENDPOINT_TELEMETRY)
        except StrataApiError:
            LOGGER.debug("Strata /v1/telemetry unavailable", exc_info=True)
            return None

    async def gather(self) -> dict[str, Any]:
        """Fetch all endpoints concurrently, mapping endpoint name -> payload."""
        import asyncio

        names = {
            "health": self.async_get_health,
            "props": self.async_get_props,
            "status": self.async_get_status,
            "slots": self.async_get_slots,
            "metrics": self.async_get_metrics,
            "telemetry": self.async_get_telemetry,
        }
        results = await asyncio.gather(*(fn() for fn in names.values()))
        return dict(zip(names, results))
