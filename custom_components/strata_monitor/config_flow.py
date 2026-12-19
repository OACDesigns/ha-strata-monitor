"""Config flow for the Strata Monitor integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import StrataApi, StrataApiAuthError
from .const import (
    CONF_API_KEY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)


async def _async_validate(hass: HomeAssistant, url: str, api_key: str | None) -> tuple[str, dict[str, Any]]:
    """Probe Strata's /v1/telemetry endpoint. Returns (result, extra data).

    A 401 means the URL is a Strata server but the key is wrong; anything
    unreachable (or not Strata) is reported as cannot_connect.
    """
    api = StrataApi(async_get_clientsession(hass), url, api_key)
    try:
        snapshot = await api.async_get_telemetry()
    except StrataApiAuthError:
        return ("invalid_auth", {})

    if snapshot is None:
        return ("cannot_connect", {})

    model = snapshot.get("model", {}).get("id") if isinstance(snapshot.get("model"), dict) else None
    return ("success", {"model": model} if isinstance(model, str) and model else {})


class StrataMonitorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Strata Monitor."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial user step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_configured()

            result, extra = await _async_validate(self.hass, url, user_input.get(CONF_API_KEY))
            if result == "success":
                title = f"Strata @ {url}"
                model = extra.get("model")
                if model:
                    title = f"{title} ({model})"
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_URL: url,
                        CONF_API_KEY: user_input.get(CONF_API_KEY),
                        CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    },
                )
            errors["base"] = result

        schema = vol.Schema(
            {
                vol.Required(CONF_URL, default=DEFAULT_URL): str,
                vol.Optional(CONF_API_KEY): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
                ),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "StrataMonitorOptionsFlow":
        """Return the options (reconfigure) flow for this handler."""
        return StrataMonitorOptionsFlow()


class StrataMonitorOptionsFlow(OptionsFlow):
    """Reconfigure an existing Strata server entry.

    Lets the user change the server URL, the API key or the poll interval
    after setup. The new values are validated against the live server before
    they are written, so a typo'd URL or a wrong key is rejected up front
    instead of leaving the entry polling a dead endpoint.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the reconfigure step."""
        entry = self.config_entry
        errors: dict[str, str] = {}

        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            # An emptied key field submits ""; store None like api.py normalises.
            api_key = user_input.get(CONF_API_KEY) or None

            # Refuse to point this entry at a server another entry already
            # owns (the entry's unique id is its URL).
            existing = self.hass.config_entries.async_entry_for_domain_unique_id(
                DOMAIN, url
            )
            if existing is not None and existing.entry_id != entry.entry_id:
                errors["base"] = "already_configured"
            else:
                result, extra = await _async_validate(self.hass, url, api_key)
                if result == "success":
                    title = f"Strata @ {url}"
                    model = extra.get("model")
                    if model:
                        title = f"{title} ({model})"
                    # Write the new values and let the update listener
                    # registered in __init__ reload the entry so the
                    # coordinator picks up the changed url / key / interval.
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            CONF_URL: url,
                            CONF_API_KEY: api_key,
                            CONF_SCAN_INTERVAL: user_input.get(
                                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                            ),
                        },
                        unique_id=url,
                        title=title,
                    )
                    return self.async_create_entry(title="", data={})
                errors["base"] = result

        # Prefill the form with the entry's current values.
        schema = vol.Schema(
            {
                vol.Required(CONF_URL): str,
                vol.Optional(CONF_API_KEY): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
                ),
            }
        )
        suggested: dict[str, Any] = {
            CONF_URL: entry.data.get(CONF_URL, ""),
            CONF_SCAN_INTERVAL: entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        }
        api_key = entry.data.get(CONF_API_KEY)
        if api_key:
            suggested[CONF_API_KEY] = api_key
        schema = self.add_suggested_values_to_schema(schema, suggested)

        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
