"""The Strata Monitor integration."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .coordinator import StrataDataUpdateCoordinator

PLATFORMS: list[str] = ["sensor", "binary_sensor"]

if TYPE_CHECKING:
    StrataConfigEntry = ConfigEntry[StrataDataUpdateCoordinator]


@callback
def migrate_legacy_unique_ids(
    hass: HomeAssistant, entry: ConfigEntry, platform: str, keys: Iterable[str]
) -> None:
    """Re-key entities registered before unique ids were scoped per entry.

    Early versions keyed every entity as ``strata_monitor-<key>``, so a
    second Strata server could never register its own entities — they all
    collided with the first entry's. Move this entry's old registry
    records onto ``strata_monitor-<entry_id>-<key>`` so each server keeps
    its own entities (same entity ids, names and settings).
    """
    registry = er.async_get(hass)
    for key in keys:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{DOMAIN}-{key}")
        if entity_id is None:
            continue
        reg_entry = registry.async_get(entity_id)
        if reg_entry is None or reg_entry.config_entry_id != entry.entry_id:
            # Not this entry's entity (or already gone); leave it alone.
            continue
        registry.async_update_entity(
            entity_id, new_unique_id=f"{DOMAIN}-{entry.entry_id}-{key}"
        )


async def async_setup_entry(hass: HomeAssistant, entry: StrataConfigEntry) -> bool:
    """Set up Strata Monitor from a config entry."""
    coordinator = StrataDataUpdateCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    # Stop price-entity tracking when the entry unloads.
    entry.async_on_unload(coordinator.async_shutdown)

    # Reconfigure flows rewrite the entry's data (url / api key / poll
    # interval / pricing); reload the entry so the coordinator picks up
    # the change.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: StrataConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the integration when its config entry changes."""
    await hass.config_entries.async_reload(entry.entry_id)
