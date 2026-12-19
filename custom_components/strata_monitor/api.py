"""HTTP client for the Strata telemetry API."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import ENDPOINT_TELEMETRY, REQUEST_TIMEOUT

LOGGER = logging.getLogger(__name__)


class StrataApiError(Exception):
    """Raised when a Strata API call fails in an unexpected way."""


class StrataApiAuthError(StrataApiError):
    """Raised when the Strata server rejects the configured API key (401)."""


class StrataApi:
    """Thin async client over Strata's versioned telemetry contract.

    Everything this integration needs comes from a single endpoint,
    GET /v1/telemetry, which returns one JSON snapshot (schema_version 1)
    with the model, in-flight work, rates, totals and hardware readings.

    Auth: when the server is configured with an API key or a read-only
    telemetry key, the key is sent as a bearer token. A server without
    keys answers unauthenticated.
    """

    def __init__(self, session: aiohttp.ClientSession, url: str, api_key: str | None) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._api_key = api_key or None

    @classmethod
    def create(cls, session: "aiohttp.ClientSession", url: str, api_key: str | None) -> "StrataApi":
        """Create an API client for the given base URL."""
        return cls(session, url, api_key)

    async def async_get_telemetry(self) -> dict[str, Any] | None:
        """Fetch the /v1/telemetry snapshot.

        Returns the parsed JSON dict, or None when the server is
        unreachable, returns a non-JSON body or a non-200 status other
        than 401. Raises StrataApiAuthError when the key is rejected, so
        callers can tell a bad key apart from an unreachable server.
        """
        url = f"{self._url}{ENDPOINT_TELEMETRY}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        try:
            async with self._session.get(url, headers=headers, timeout=timeout) as resp:
                if resp.status == 401:
                    raise StrataApiAuthError("Strata rejected the API key (401)")
                if resp.status != 200:
                    LOGGER.debug("Strata %s returned HTTP %s", url, resp.status)
                    return None
                try:
                    payload = await resp.json(content_type=None)
                except ValueError:
                    LOGGER.debug("Strata %s returned a non-JSON body", url)
                    return None
                if not isinstance(payload, dict):
                    LOGGER.debug("Strata %s returned unexpected JSON shape", url)
                    return None
                return payload
        except asyncio.CancelledError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            LOGGER.debug("Strata %s unreachable: %s", url, err)
            return None
