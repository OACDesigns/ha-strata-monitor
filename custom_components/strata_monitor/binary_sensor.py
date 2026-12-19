"""Binary sensor platform for Strata Monitor."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import migrate_legacy_unique_ids
from .const import DOMAIN
from .coordinator import StrataData, StrataDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Strata binary sensors from a config entry."""
    coordinator: StrataDataUpdateCoordinator = entry.runtime_data
    # Entries created before unique ids were scoped per config entry still
    # carry the old global ids; re-key them so several servers can coexist.
    migrate_legacy_unique_ids(hass, entry, "binary_sensor", ("model_loaded",))
    async_add_entities([StrataModelLoadedSensor(coordinator, entry.entry_id)])


class StrataModelLoadedSensor(CoordinatorEntity[StrataDataUpdateCoordinator], BinarySensorEntity):
    """Whether Strata currently has its model resident in memory."""

    _attr_translation_key = "model_loaded"
    _attr_has_entity_name = True

    def __init__(self, coordinator: StrataDataUpdateCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        # Scoped to this config entry so several Strata servers can
        # coexist without colliding on unique ids.
        self._attr_unique_id = f"{DOMAIN}-{entry_id}-model_loaded"
        # All of the entry's entities hang off the one Strata server device.
        self._attr_device_info = coordinator.device_info

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update the sensor state when the coordinator refreshes."""
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return whether the model is currently resident in memory.

        Binary sensors report through ``is_on`` (Home Assistant derives the
        on/off/unknown state from it); ``native_value`` is not consulted for
        this platform, so the flag must be surfaced here.
        """
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.model_loaded
