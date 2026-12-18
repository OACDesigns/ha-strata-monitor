"""Sensor platform for Strata Monitor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import StrataData, StrataDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class StrataSensorEntityDescription(SensorEntityDescription):
    """Describes a Strata sensor, with an extraction callable."""

    value_fn: Callable[[StrataData], Any]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Strata sensors from a config entry."""
    coordinator: StrataDataUpdateCoordinator = entry.runtime_data

    entities: list[StrataSensor] = [
        StrataSensor(coordinator, description) for description in SENSOR_TYPES
    ]

    async_add_entities(entities)


SENSOR_TYPES: tuple[StrataSensorEntityDescription, ...] = (
    StrataSensorEntityDescription(
        key="uptime",
        translation_key="uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement="s",
        suggested_display_precision=0,
        value_fn=lambda data: data.uptime,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="tokens_per_second",
        translation_key="tokens_per_second",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="token/s",
        suggested_display_precision=1,
        value_fn=lambda data: data.tokens_per_second,
    ),
    StrataSensorEntityDescription(
        key="tokens_generated_total",
        translation_key="tokens_generated_total",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.tokens_generated_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="requests_total",
        translation_key="requests_total",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.requests_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="active_slots",
        translation_key="active_slots",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.active_slots,
    ),
    StrataSensorEntityDescription(
        key="context_fill_percent",
        translation_key="context_fill_percent",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%",
        suggested_display_precision=1,
        value_fn=lambda data: data.context_fill_percent,
    ),
    StrataSensorEntityDescription(
        key="gpu_load_percent",
        translation_key="gpu_load_percent",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_load_percent,
    ),
    StrataSensorEntityDescription(
        key="vram_used",
        translation_key="vram_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: (data.vram_used_bytes or 0) / (1024 * 1024),
    ),
    StrataSensorEntityDescription(
        key="vram_total",
        translation_key="vram_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: (data.vram_total_bytes / (1024 * 1024)) if data.vram_total_bytes is not None else None,
    ),
    StrataSensorEntityDescription(
        key="gpu_temperature",
        translation_key="gpu_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement="°C",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_temperature_celsius,
    ),
    StrataSensorEntityDescription(
        key="gpu_power",
        translation_key="gpu_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement="W",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_power_watts,
    ),
    StrataSensorEntityDescription(
        key="model",
        translation_key="model",
        value_fn=lambda data: data.model,
    ),
    StrataSensorEntityDescription(
        key="backend",
        translation_key="backend",
        value_fn=lambda data: data.backend,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="connection",
        translation_key="connection",
        value_fn=lambda data: "connected" if data.connected else "unreachable",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class StrataSensor(CoordinatorEntity[StrataDataUpdateCoordinator], SensorEntity):
    """A single sensor backed by the Strata coordinator."""

    entity_description: StrataSensorEntityDescription

    def __init__(self, coordinator: StrataDataUpdateCoordinator, description: StrataSensorEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}-{description.key}"
        self._attr_has_entity_name = True

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update the sensor state when the coordinator refreshes."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        """Return the state from the latest Strata snapshot."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)
