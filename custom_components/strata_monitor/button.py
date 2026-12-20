"""Button platform for Strata Monitor."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import StrataDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Strata buttons from a config entry."""
    coordinator: StrataDataUpdateCoordinator = entry.runtime_data
    async_add_entities([StrataResetTotalsButton(coordinator, entry.entry_id)])


class StrataResetTotalsButton(CoordinatorEntity[StrataDataUpdateCoordinator], ButtonEntity):
    """Zero Strata Monitor's running energy/cost totals on demand.

    The totals are persisted per config entry, so they survive restarts and
    entry reloads; this button is the deliberate way to start them over.
    """

    _attr_translation_key = "reset_totals"
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: StrataDataUpdateCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        # Scoped to this config entry so several Strata servers can
        # coexist without colliding on unique ids.
        self._attr_unique_id = f"{DOMAIN}-{entry_id}-reset_totals"
        # All of the entry's entities hang off the one Strata server device.
        self._attr_device_info = coordinator.device_info

    async def async_press(self) -> None:
        """Zero the running totals and persist the reset."""
        await self.coordinator.async_reset_totals()
