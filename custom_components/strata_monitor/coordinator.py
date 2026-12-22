"""Data update coordinator for Strata Monitor."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
import time
from typing import Any
from urllib.parse import urlparse

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import StrataApi, StrataApiAuthError
from .const import (
    CONF_API_KEY,
    CONF_COST_PER_KWH,
    CONF_CURRENCY,
    CONF_POWER_SENSOR,
    CONF_PRICE_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DEFAULT_CURRENCY,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    STORAGE_VERSION,
)
from .parser import parse_telemetry

LOGGER = logging.getLogger(__name__)


def _price_from_state(state: State | None) -> float | None:
    """Read a price-per-kWh off a state object, or None if unusable.

    Used for an entity configured as the price sensor: its state is the
    electricity price. Non-numeric, unknown, unavailable or negative
    states all mean "no price right now".
    """
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        price = float(state.state)
    except (TypeError, ValueError):
        return None
    return price if price >= 0 else None


def _fixed_price(value: Any) -> float | None:
    """Coerce a configured fixed price-per-kWh, or None when unset."""
    if value is None:
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if price >= 0 else None


def _power_from_state(state: State | None) -> float | None:
    """Read a power draw in watts off a state object, or None if unusable.

    Used for the optional external power sensor: its state is the
    whole-computer power draw. Non-numeric, unknown, unavailable or
    negative states all mean "no reading right now".
    """
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        power = float(state.state)
    except (TypeError, ValueError):
        return None
    return power if power >= 0 else None


class _StrataStore(Store):
    """The per-entry running-totals store, with its schema migrations.

    Store only migrates through a subclassed _async_migrate_func: with a
    mismatched version the default one raises NotImplementedError and the
    load fails. Version 1 recorded a single ``cost_total`` accrued from
    GPU power. Version 2 splits it: that figure moves to ``gpu_cost_total``
    and ``cost_total`` becomes the whole-computer total (fed by the
    external power sensor when one is configured), which starts unknown
    until fresh accrual — the migration never fabricates a figure, and
    the GPU history survives.
    """

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Map an older payload onto the current schema."""
        if not isinstance(old_data, dict):
            return {}
        if old_major_version == 1:
            migrated = dict(old_data)
            # v1's cost_total was accrued from GPU power alone.
            migrated["gpu_cost_total"] = migrated.pop("cost_total", None)
            return migrated
        return old_data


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
    # -- cost tracking (computed in the integration; Strata reports none) --
    price_per_kwh: float | None = None
    currency: str = DEFAULT_CURRENCY
    energy_kwh: float = 0.0
    # GPU-based cost: integrated from the GPU power reading while a price
    # is known. With no external power sensor this is also the total cost.
    gpu_cost_total: float | None = None
    # Total cost: the external (whole-computer) window's accrual when a
    # power sensor is configured, else the GPU figure.
    cost_total: float | None = None
    # Tokens processed over the window cost was accumulated over, so the
    # per-100k-tokens figure divides two numbers from the same period.
    tokens_tracked: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


class StrataDataUpdateCoordinator(DataUpdateCoordinator[StrataData]):
    """Poll Strata's /v1/telemetry endpoint and normalise the snapshot."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=self._interval(entry),
            config_entry=entry,
        )
        self._api = StrataApi.create(
            async_get_clientsession(hass), entry.data.get(CONF_URL, ""), entry.data.get(CONF_API_KEY)
        )
        self._entry = entry
        # Running totals persist across restarts and reloads in a per-entry
        # Store; async_restore() runs before the first refresh and
        # _save_totals() after every successful poll (and after a reset).
        # The subclass carries the v1→v2 migration (see _StrataStore).
        self._store = _StrataStore(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")

        # Optional cost-tracking settings. A price entity (its state is the
        # price per kWh) wins over a fixed price when both are configured.
        # An external power sensor (its state is the whole-computer power
        # draw) feeds the total cost while the model is loaded; without it
        # the GPU power reading feeds both cost figures.
        self._currency = entry.data.get(CONF_CURRENCY) or DEFAULT_CURRENCY
        self._fixed_price = _fixed_price(entry.data.get(CONF_COST_PER_KWH))
        self._price_entity_id = entry.data.get(CONF_PRICE_ENTITY) or None
        self._power_sensor_id = entry.data.get(CONF_POWER_SENSOR) or None
        self._price_per_kwh: float | None = None
        self._price_entity_unsub = None

        # Energy and cost accumulators. Strata keeps no lifetime energy
        # figure, so these are integration-side totals; they are restored
        # from self._store on load and saved after every successful poll,
        # and the reset button zeroes them on demand. The GPU window
        # (energy + GPU cost) and the external window (total cost from the
        # power sensor) integrate independently, each over its own baseline.
        self._energy_kwh = 0.0
        self._gpu_cost_total: float | None = None
        self._cost_total: float | None = None
        self._last_poll: float | None = None
        self._last_ext_poll: float | None = None
        # Tokens counted over the priced window (see _async_update_data).
        self._tracked_tokens = 0
        self._last_tokens: int | None = None

        if self._price_entity_id is not None:
            # Resolve the entity's current state now, then follow it.
            self._price_per_kwh = _price_from_state(self.hass.states.get(self._price_entity_id))
            self._price_entity_unsub = async_track_state_change_event(
                hass, [self._price_entity_id], self._async_price_entity_changed
            )
        else:
            self._price_per_kwh = self._fixed_price

    @property
    def currency(self) -> str:
        """Currency code the cost sensors report in (e.g. "EUR")."""
        return self._currency

    async def async_shutdown(self) -> None:
        """Shut down when the config entry unloads.

        Passing config_entry to the base class registers this as an
        unload callback; the base implementation cancels scheduled
        refreshes, and we also stop price-entity tracking.
        """
        await super().async_shutdown()
        if self._price_entity_unsub is not None:
            self._price_entity_unsub()
            self._price_entity_unsub = None

    @callback
    def _async_price_entity_changed(self, event: Event) -> None:
        """Re-price the snapshot when the price entity's state changes.

        The change is pushed to the sensors immediately, so cost figures
        track the price entity instead of waiting for the next poll.

        This must not go through async_set_updated_data: that forces
        last_update_success back to True, resurrecting every non-retained
        sensor with its stale pre-outage reading while the server is
        offline -- until the next failed poll flips them unavailable
        again. A price entity that updates on a slow cadence (electricity
        prices move every ~15 minutes) made the dashboard flicker between
        "unavailable" and stale values during an outage. Notifying the
        listeners directly keeps availability pinned to whatever the last
        poll decided, while the snapshot still picks up the new price for
        the next accrual window.
        """
        new_price = _price_from_state(event.data.get("new_state"))
        if new_price == self._price_per_kwh:
            return
        self._price_per_kwh = new_price
        if self.data is not None:
            self.data.price_per_kwh = new_price
            self.async_update_listeners()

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

    async def async_restore(self) -> None:
        """Restore the running totals saved by a previous run, if any.

        Called before the first refresh so the first poll integrates onto
        restored baselines instead of starting from zero. A missing store
        leaves the totals at zero; Store itself handles corrupt files, and
        anything unexpected (unreadable, future schema version) is logged
        and skipped so entry setup always succeeds.
        """
        try:
            stored = await self._store.async_load()
        except (HomeAssistantError, NotImplementedError):
            LOGGER.warning("Could not load stored Strata totals; starting fresh", exc_info=True)
            return
        if not isinstance(stored, dict):
            return
        energy = stored.get("energy_kwh")
        gpu_cost = stored.get("gpu_cost_total")
        cost = stored.get("cost_total")
        tracked = stored.get("tracked_tokens")
        last = stored.get("last_tokens")
        if isinstance(energy, (int, float)):
            self._energy_kwh = float(energy)
        if isinstance(gpu_cost, (int, float)):
            self._gpu_cost_total = float(gpu_cost)
        if isinstance(cost, (int, float)):
            self._cost_total = float(cost)
        if isinstance(tracked, (int, float)):
            self._tracked_tokens = int(tracked)
        if isinstance(last, (int, float)):
            # The server's lifetime token counters keep running while HA
            # is down, so the restored baseline keeps the cost-per-100k
            # window continuous (the max(0, ...) clamp in _async_update_data
            # covers server-side counter resets).
            self._last_tokens = int(last)

    def _store_payload(self) -> dict[str, Any]:
        """The running totals as a JSON-safe storage payload."""
        return {
            "energy_kwh": self._energy_kwh,
            "gpu_cost_total": self._gpu_cost_total,
            "cost_total": self._cost_total,
            "tracked_tokens": self._tracked_tokens,
            "last_tokens": self._last_tokens,
        }

    async def _save_totals(self) -> None:
        """Persist the running totals.

        Store.async_save already logs and swallows write errors; this
        guard keeps any other unexpected failure from failing the poll
        that just succeeded — the totals are a nice-to-have, the
        telemetry is not.
        """
        try:
            await self._store.async_save(self._store_payload())
        except Exception:
            LOGGER.warning("Could not persist Strata totals", exc_info=True)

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
            # Re-base both accrual windows: the power draw of the outage
            # window is unknown, so don't integrate across the gap.
            self._last_poll = None
            self._last_ext_poll = None
            raise UpdateFailed("Strata rejected the API key; check the configured key") from err

        if snapshot is None:
            self._last_poll = None
            self._last_ext_poll = None
            raise UpdateFailed("Strata server is unreachable")

        data = StrataData(**parse_telemetry(snapshot))
        data.raw = snapshot

        # GPU window: accumulate energy from the GPU power reading over the
        # time since the last successful poll (W·s → kWh), and the GPU cost
        # with it while a price is known. With no previous reading or no
        # power figure there is nothing honest to integrate, so re-base
        # instead.
        now = time.monotonic()
        if self._last_poll is not None and data.gpu_power_w is not None:
            kwh = data.gpu_power_w * (now - self._last_poll) / 3_600_000.0
            self._energy_kwh += kwh
            if self._price_per_kwh is not None:
                self._gpu_cost_total = (self._gpu_cost_total or 0.0) + kwh * self._price_per_kwh
        self._last_poll = now

        # External window: when a whole-computer power sensor is configured,
        # its reading accrues into the total cost — but only while the model
        # is loaded. A machine that is merely switched on is not doing
        # inference, so its idle draw is not Strata's cost. Like the GPU
        # window, re-base on any gap (no baseline, no reading, model not
        # loaded) instead of integrating across it.
        if self._power_sensor_id is not None:
            ext_power = _power_from_state(self.hass.states.get(self._power_sensor_id))
            loaded = data.model_loaded is True
            if loaded and self._last_ext_poll is not None and ext_power is not None:
                ext_kwh = ext_power * (now - self._last_ext_poll) / 3_600_000.0
                if self._price_per_kwh is not None:
                    self._cost_total = (self._cost_total or 0.0) + ext_kwh * self._price_per_kwh
            self._last_ext_poll = now if loaded else None

        # Count tokens processed while a price is known, so the
        # cost-per-100k-tokens sensor divides cost and tokens over the same
        # window (the server's lifetime counters keep going after these
        # accumulators reset). With an external sensor the cost only accrues
        # while the model is loaded, so the token window is gated the same
        # way — cost and tokens then cover the same period.
        tokens = (data.prompt_tokens_total or 0) + (data.output_tokens_total or 0)
        if self._price_per_kwh is not None and (
            self._power_sensor_id is None or data.model_loaded is True
        ):
            if self._last_tokens is not None:
                # Clamp: the server's counters may have reset underneath us.
                self._tracked_tokens += max(0, tokens - self._last_tokens)
            self._last_tokens = tokens
        else:
            # No price (or, with an external sensor, no model loaded):
            # re-base the token window for when pricing resumes.
            self._last_tokens = None

        data.energy_kwh = self._energy_kwh
        data.gpu_cost_total = self._gpu_cost_total
        # Without an external power sensor the GPU figure is the total cost;
        # with one, the external window feeds it.
        data.cost_total = self._cost_total if self._power_sensor_id is not None else self._gpu_cost_total
        data.tokens_tracked = self._tracked_tokens
        data.price_per_kwh = self._price_per_kwh
        data.currency = self._currency
        # Persist the running totals so they survive restarts and reloads.
        await self._save_totals()
        return data

    async def async_reset_totals(self) -> None:
        """Zero the running totals and persist the reset.

        Called by the reset button entity. Both accrual windows and the
        token window re-base, so the next poll starts fresh windows instead
        of integrating across the reset. The monetary totals read 0.0 while
        a price is known (an honest zero), and unknown otherwise.
        """
        self._energy_kwh = 0.0
        self._gpu_cost_total = 0.0 if self._price_per_kwh is not None else None
        self._cost_total = 0.0 if self._price_per_kwh is not None else None
        self._tracked_tokens = 0
        self._last_tokens = None
        self._last_poll = None
        self._last_ext_poll = None
        if self.data is not None:
            self.data.energy_kwh = self._energy_kwh
            self.data.gpu_cost_total = self._gpu_cost_total
            self.data.cost_total = self._cost_total if self._power_sensor_id is not None else self._gpu_cost_total
            self.data.tokens_tracked = self._tracked_tokens
            self.async_set_updated_data(self.data)
        await self._save_totals()
