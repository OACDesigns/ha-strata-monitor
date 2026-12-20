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

from . import migrate_legacy_unique_ids
from .const import DOMAIN, TOKENS_PER_COST_UNIT
from .coordinator import StrataData, StrataDataUpdateCoordinator

_MIB = 1024 * 1024

# Sensors whose lifetime totals must survive a brief server outage. The
# coordinator flips every entity to "unavailable" the moment a poll fails,
# which would punch holes in the cost/energy history while the Strata host
# sleeps. These sensors — and the connection diagnostic, whose whole job is
# to report outages — stay available and keep their last reading instead;
# everything else falls back to the coordinator's default behaviour.
_RETAINED_KEYS = frozenset(
    {"energy_total", "gpu_cost_total", "cost_total", "cost_per_100k_tokens"}
)


def _idle_rate(data: StrataData, rate: float | None) -> float | None:
    """Return the measured token rate, or 0 when the server is idle.

    Strata reports ``null`` for ``answer_tok_s``/``prefill_tok_s`` while it
    has no active work, which would otherwise surface as "unknown" most of
    the time. When the server is truly idle (``active == 0``) a rate of
    0 tok/s is the honest reading, so we substitute it. When work is in
    flight but the rate is not yet computed (too short a sampling window),
    we keep it unknown rather than guess.
    """
    if rate is not None:
        return rate
    if data.active_requests == 0:
        return 0.0
    return None


def _cost_per_100k(data: StrataData) -> float | None:
    """Average cost per 100k tokens, or None until a price is known.

    Strata reports no cost figure, so this divides the integration's
    accrued energy cost by the tokens counted over the same window —
    both persist and reset together (the reset button zeroes them), so
    the ratio stays honest across restarts and reloads. The figure is
    comparable against paid API pricing (which is quoted per 1M tokens,
    or per 100k for smaller models).
    """
    if data.cost_total is None or data.tokens_tracked <= 0:
        return None
    return data.cost_total * TOKENS_PER_COST_UNIT / data.tokens_tracked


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

    # Entries created before unique ids were scoped per config entry still
    # carry the old global ids; re-key them so several servers can coexist.
    migrate_legacy_unique_ids(hass, entry, "sensor", (d.key for d in SENSOR_TYPES))

    entities: list[StrataSensor] = [
        StrataSensor(coordinator, entry.entry_id, description) for description in SENSOR_TYPES
    ]

    async_add_entities(entities)


SENSOR_TYPES: tuple[StrataSensorEntityDescription, ...] = (
    # -- model ----------------------------------------------------------
    StrataSensorEntityDescription(
        key="model",
        translation_key="model",
        value_fn=lambda data: data.model,
    ),
    StrataSensorEntityDescription(
        key="context_window",
        translation_key="context_window",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="tokens",
        value_fn=lambda data: data.context_window,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # -- throughput -----------------------------------------------------
    StrataSensorEntityDescription(
        key="decode_rate",
        translation_key="decode_rate",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="token/s",
        suggested_display_precision=1,
        value_fn=lambda data: _idle_rate(data, data.decode_rate),
    ),
    StrataSensorEntityDescription(
        key="prefill_rate",
        translation_key="prefill_rate",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="token/s",
        suggested_display_precision=1,
        value_fn=lambda data: _idle_rate(data, data.prefill_rate),
    ),
    # -- work in flight ---------------------------------------------------
    StrataSensorEntityDescription(
        key="active_requests",
        translation_key="active_requests",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.active_requests,
    ),
    StrataSensorEntityDescription(
        key="queued_requests",
        translation_key="queued_requests",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.queued_requests,
    ),
    StrataSensorEntityDescription(
        key="waiting_requests",
        translation_key="waiting_requests",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.waiting_requests,
    ),
    StrataSensorEntityDescription(
        key="occupied_slots",
        translation_key="occupied_slots",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.occupied_slots,
    ),
    StrataSensorEntityDescription(
        key="slots_total",
        translation_key="slots_total",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.slots_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="max_queue",
        translation_key="max_queue",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.max_queue,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="oldest_queue",
        translation_key="oldest_queue",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement="s",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda data: data.oldest_queue_s,
    ),
    StrataSensorEntityDescription(
        key="admission_rejected",
        translation_key="admission_rejected",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.admission_rejected,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="queue_timeouts",
        translation_key="queue_timeouts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.queue_timeouts,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # -- hardware ---------------------------------------------------------
    StrataSensorEntityDescription(
        key="gpu_name",
        translation_key="gpu_name",
        value_fn=lambda data: data.gpu_name,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="gpu_util",
        translation_key="gpu_util",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_util,
    ),
    StrataSensorEntityDescription(
        key="vram_used",
        translation_key="vram_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: data.vram_used_bytes / _MIB if data.vram_used_bytes is not None else None,
    ),
    StrataSensorEntityDescription(
        key="vram_total",
        translation_key="vram_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: data.vram_total_bytes / _MIB if data.vram_total_bytes is not None else None,
    ),
    StrataSensorEntityDescription(
        key="gpu_temp",
        translation_key="gpu_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement="°C",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_temp_c,
    ),
    StrataSensorEntityDescription(
        key="gpu_power",
        translation_key="gpu_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement="W",
        suggested_display_precision=1,
        value_fn=lambda data: data.gpu_power_w,
    ),
    StrataSensorEntityDescription(
        key="ram_used",
        translation_key="ram_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: data.ram_used_bytes / _MIB if data.ram_used_bytes is not None else None,
    ),
    StrataSensorEntityDescription(
        key="ram_total",
        translation_key="ram_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement="MB",
        suggested_display_precision=0,
        value_fn=lambda data: data.ram_total_bytes / _MIB if data.ram_total_bytes is not None else None,
    ),
    # -- lifetime totals ---------------------------------------------------
    StrataSensorEntityDescription(
        key="requests_total",
        translation_key="requests_total",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.requests_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="prompt_tokens_total",
        translation_key="prompt_tokens_total",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.prompt_tokens_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="output_tokens_total",
        translation_key="output_tokens_total",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: data.output_tokens_total,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # -- cost tracking (integration-side; Strata reports none) --------------
    # Energy accrues from the GPU power reading between polls; energy, the
    # GPU cost and the total cost persist per config entry across restarts
    # and reloads, and the reset button zeroes them. Costs accrue only while
    # a price is configured. Without an external power sensor the GPU power
    # feeds both monetary totals; with one, the total cost integrates the
    # whole-computer draw — but only while the model is loaded. The monetary
    # sensors report in the entry's currency, which StrataSensor supplies as
    # the unit (see below).
    StrataSensorEntityDescription(
        key="energy_total",
        translation_key="energy_total",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement="kWh",
        suggested_display_precision=4,
        value_fn=lambda data: data.energy_kwh,
    ),
    StrataSensorEntityDescription(
        key="gpu_cost_total",
        translation_key="gpu_cost_total",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=4,
        value_fn=lambda data: data.gpu_cost_total,
    ),
    StrataSensorEntityDescription(
        key="cost_total",
        translation_key="cost_total",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=4,
        value_fn=lambda data: data.cost_total,
    ),
    StrataSensorEntityDescription(
        key="cost_per_100k_tokens",
        translation_key="cost_per_100k_tokens",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=4,
        value_fn=_cost_per_100k,
    ),
    # -- instance ----------------------------------------------------------
    StrataSensorEntityDescription(
        key="uptime",
        translation_key="uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement="s",
        suggested_display_precision=0,
        value_fn=lambda data: data.uptime_s,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="server_state",
        translation_key="server_state",
        value_fn=lambda data: data.server_state,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    StrataSensorEntityDescription(
        key="connection",
        translation_key="connection",
        # The state comes from the coordinator itself (see StrataSensor),
        # so it also reports failures where the snapshot is absent.
        value_fn=lambda data: None,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class StrataSensor(CoordinatorEntity[StrataDataUpdateCoordinator], SensorEntity):
    """A single sensor backed by the Strata coordinator."""

    entity_description: StrataSensorEntityDescription

    def __init__(
        self,
        coordinator: StrataDataUpdateCoordinator,
        entry_id: str,
        description: StrataSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        # Scoped to this config entry so several Strata servers can
        # coexist without colliding on unique ids.
        self._attr_unique_id = f"{DOMAIN}-{entry_id}-{description.key}"
        self._attr_has_entity_name = True
        # All of the entry's entities hang off the one Strata server device.
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Stay available while there is still a value to report.

        The coordinator marks every entity unavailable as soon as a poll
        fails. For the lifetime totals that would erase the last reading and
        leave a hole in the history, so those sensors keep their last value
        for as long as a snapshot exists to read from. The connection
        diagnostic is available too — it is the one sensor whose job is to
        report the outage itself ("unreachable") rather than go quiet.
        Everything else keeps the coordinator's default behaviour.
        """
        if self.entity_description.key in _RETAINED_KEYS:
            # A snapshot is retained by the coordinator across failures, so
            # "we have something to show" is exactly "data is not None"; the
            # last_update_success term covers the pre-first-poll window.
            return self.coordinator.last_update_success or self.coordinator.data is not None
        if self.entity_description.key == "connection":
            return True
        return super().available

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the sensor's unit of measurement.

        Monetary sensors report in the entry's configured currency code
        (e.g. "EUR"), which isn't known when the descriptions are defined;
        every other sensor uses the static unit from its description.
        """
        if self.entity_description.native_unit_of_measurement is not None:
            return self.entity_description.native_unit_of_measurement
        if self.entity_description.device_class == SensorDeviceClass.MONETARY:
            return self.coordinator.currency
        return None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update the sensor state when the coordinator refreshes."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        """Return the state from the latest Strata snapshot."""
        # The connection diagnostic reflects the coordinator's last poll
        # outcome, including failures (where no snapshot exists).
        if self.entity_description.key == "connection":
            return "connected" if self.coordinator.last_update_success else "unreachable"
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)
