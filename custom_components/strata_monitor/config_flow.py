"""Config flow for the Strata Monitor integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import StrataApi, StrataApiAuthError
from .const import (
    CONF_API_KEY,
    CONF_COST_PER_KWH,
    CONF_CURRENCY,
    CONF_PRICE_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DEFAULT_CURRENCY,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)


def _pricing_schema_fields() -> dict[Any, Any]:
    """Schema entries for the optional cost-tracking settings.

    Shared by the setup and reconfigure forms. All three fields are
    optional: leaving them empty means "no cost tracking". The price is a
    plain float (kWh price) with a lower bound of zero; the price entity
    is picked with an entity selector limited to sensors; the currency is
    an ISO 4217 code used to format the monetary sensors.
    """
    return {
        vol.Optional(CONF_COST_PER_KWH): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional(CONF_PRICE_ENTITY): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor")
        ),
        vol.Optional(CONF_CURRENCY): str,
    }


def _pricing_from_input(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalise the pricing fields of a submitted form into entry data.

    Absent or empty fields simply mean "unset"; a currency is trimmed and
    upper-cased, falling back to the default when blank.
    """
    data: dict[str, Any] = {}
    cost = user_input.get(CONF_COST_PER_KWH)
    if cost is not None:
        data[CONF_COST_PER_KWH] = cost
    entity = user_input.get(CONF_PRICE_ENTITY)
    if entity:
        data[CONF_PRICE_ENTITY] = entity
    currency = (user_input.get(CONF_CURRENCY) or "").strip().upper()
    data[CONF_CURRENCY] = currency or DEFAULT_CURRENCY
    return data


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
                        **_pricing_from_input(user_input),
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
                **_pricing_schema_fields(),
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

    Lets the user change the server URL, the API key, the poll interval or
    the cost-tracking settings after setup. The new values are validated
    against the live server before they are written, so a typo'd URL or a
    wrong key is rejected up front instead of leaving the entry polling a
    dead endpoint.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the reconfigure step."""
        entry = self.config_entry
        errors: dict[str, str] = {}

        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            # Cleared fields are omitted by the form, so an unset key arrives
            # as None from .get(); the `or None` also maps a stray empty string
            # to None, matching how api.py treats a missing key.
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
                    # coordinator picks up the changed url / key / interval /
                    # pricing.
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            CONF_URL: url,
                            CONF_API_KEY: api_key,
                            CONF_SCAN_INTERVAL: user_input.get(
                                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                            ),
                            **_pricing_from_input(user_input),
                        },
                        unique_id=url,
                        title=title,
                    )
                    return self.async_create_entry(title="", data={})
                errors["base"] = result

        # Prefill the form with the entry's current values. Pricing fields
        # use suggested values (not defaults) so the user can clear them.
        schema = vol.Schema(
            {
                vol.Required(CONF_URL): str,
                vol.Optional(CONF_API_KEY): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
                ),
                **_pricing_schema_fields(),
            }
        )
        suggested: dict[str, Any] = {
            CONF_URL: entry.data.get(CONF_URL, ""),
            CONF_SCAN_INTERVAL: entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        }
        api_key = entry.data.get(CONF_API_KEY)
        if api_key:
            suggested[CONF_API_KEY] = api_key
        # cost_per_kwh must be suggested too: the submit rebuilds entry data
        # from the submitted form, so an un-suggested field the user did not
        # touch would be silently dropped on every reconfigure.
        cost = entry.data.get(CONF_COST_PER_KWH)
        if cost is not None:
            suggested[CONF_COST_PER_KWH] = cost
        price_entity = entry.data.get(CONF_PRICE_ENTITY)
        if price_entity:
            suggested[CONF_PRICE_ENTITY] = price_entity
        currency = entry.data.get(CONF_CURRENCY)
        if currency:
            suggested[CONF_CURRENCY] = currency
        schema = self.add_suggested_values_to_schema(schema, suggested)

        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
