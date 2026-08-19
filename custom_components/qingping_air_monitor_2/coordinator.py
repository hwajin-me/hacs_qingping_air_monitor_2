"""Polling coordinator for Qingping Air Monitor 2."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from miio.exceptions import DeviceException

from .cgs2 import (
    CGS2_PROP_ALARMS,
    CGS2_SENSOR_PROPS,
    Cgs2Alarm,
    format_cgs2_alarms,
    parse_cgs2_alarms,
)
from .const import CONF_PULL_INTERVAL, DEFAULT_PULL_INTERVAL, DOMAIN
from .local_client import QingpingDeviceInfo, QingpingLocalClient

_LOGGER = logging.getLogger(__name__)
_PROPERTY_MISS_TOLERANCE = 2
_UNSET = object()


def normalize_mac(value: Any) -> str:
    """Return a normalized MAC only when the value is exactly one MAC."""
    normalized = str(value or "").replace(":", "").replace("-", "").lower()
    if len(normalized) == 12 and all(
        character in "0123456789abcdef" for character in normalized
    ):
        return normalized
    return ""


class QingpingCoordinator(DataUpdateCoordinator[dict[tuple[int, int], Any]]):
    """Poll one monitor over local UDP."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: QingpingLocalClient,
        device_info: QingpingDeviceInfo,
    ) -> None:
        config = {**entry.data, **entry.options}
        super().__init__(
            hass,
            logger=_LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(
                seconds=config.get(CONF_PULL_INTERVAL, DEFAULT_PULL_INTERVAL)
            ),
        )
        self.entry = entry
        self.client = client
        self.device_info = device_info
        # A few firmware revisions omit the MAC address from miIO info.  An
        # empty MAC used to give every such device the same entity/device
        # identifiers (for example ``_temperature``).  entry_id is immutable
        # for the lifetime of a config entry, so it is the safe fallback.
        stored_mac = normalize_mac(entry.data.get("mac_address"))
        entry_mac = normalize_mac(entry.unique_id)
        live_mac = normalize_mac(device_info.mac_address)
        # Entity identity must not depend on whether this particular info call
        # happened to include a MAC. Prefer a stored MAC when available. If an
        # entry was created without any stable MAC, keep its immutable entry_id
        # even if a later firmware response starts reporting one.
        self.device_unique_id = (
            entry_mac
            or stored_mac
            or (entry.entry_id if entry.unique_id else live_mac)
            or entry.entry_id
        )
        self._alarm_update_lock = asyncio.Lock()
        self._property_misses: dict[tuple[int, int], int] = {}
        self._write_refresh_guards: dict[
            tuple[int, int], tuple[Any, Any]
        ] = {}

    async def _async_update_data(self) -> dict[tuple[int, int], Any]:
        try:
            values = await self.client.async_get_properties()
        except DeviceException as err:
            raise UpdateFailed(
                f"Local polling failed for {self.client.host}: {err}"
            ) from err
        return self._merge_polled_values(values)

    def _merge_polled_values(
        self,
        values: dict[tuple[int, int], Any],
        *,
        record_misses: bool = True,
    ) -> dict[tuple[int, int], Any]:
        """Merge a possibly partial response with the last complete state."""
        if CGS2_PROP_ALARMS in values:
            try:
                parse_cgs2_alarms(values[CGS2_PROP_ALARMS], strict=True)
            except ValueError as err:
                # A malformed list is not an authoritative empty list. Once
                # any alarm snapshot exists, retain it instead of replacing
                # it with a transient bad firmware response. On the very first
                # poll, keep the raw value so any parseable entries can still
                # be exposed read-only; strict mutation remains blocked.
                if self.data and CGS2_PROP_ALARMS in self.data:
                    values.pop(CGS2_PROP_ALARMS)
                _LOGGER.warning(
                    "Ignoring malformed alarm-list response from %s: %s",
                    self.client.host,
                    err,
                )
        self._apply_write_refresh_guards(values)
        if record_misses:
            self._record_property_results(values)
        if self.data:
            return {**self.data, **values}
        return values

    def _apply_write_refresh_guards(
        self, values: dict[tuple[int, int], Any]
    ) -> None:
        """Suppress one exact pre-write value after a confirmed write."""
        for property_key, (previous, written) in list(
            self._write_refresh_guards.items()
        ):
            if property_key not in values:
                # A partial response cannot consume the guard. Keep it until
                # the property itself is observed again.
                continue
            self._write_refresh_guards.pop(property_key, None)
            if (
                previous != written
                and values[property_key] == previous
            ):
                # Some devices acknowledge a write and then return their
                # immediately preceding value once. Suppress only that exact
                # stale value; canonicalized or otherwise changed responses
                # must still win.
                _LOGGER.debug(
                    "Ignoring one stale post-write value for siid=%s piid=%s",
                    property_key[0],
                    property_key[1],
                )
                values[property_key] = written

    def _record_property_results(
        self, values: dict[tuple[int, int], Any]
    ) -> None:
        """Track consecutive property omissions in partial responses."""
        for property_key in CGS2_SENSOR_PROPS:
            if property_key in values:
                self._property_misses[property_key] = 0
            else:
                self._property_misses[property_key] = (
                    self._property_misses.get(property_key, 0) + 1
                )

    def is_property_available(self, property_key: tuple[int, int]) -> bool:
        """Return whether a property is present and not repeatedly stale."""
        if property_key == CGS2_PROP_ALARMS:
            # Several firmware versions return the alarm list only
            # intermittently. An omission is not an empty list: retain the
            # last known alarms until the device explicitly returns "".
            return self.data is not None and property_key in self.data
        return (
            self.data is not None
            and property_key in self.data
            and self._property_misses.get(property_key, 0)
            <= _PROPERTY_MISS_TOLERANCE
        )

    async def async_set_property(
        self,
        siid: int,
        piid: int,
        value: Any,
        *,
        previous_value: Any = _UNSET,
    ) -> None:
        """Write locally and immediately refresh coordinator data."""
        property_key = (siid, piid)
        previous = (
            (self.data or {}).get(property_key)
            if previous_value is _UNSET
            else previous_value
        )
        try:
            await self.client.async_set_property(siid, piid, value)
        except DeviceException as err:
            raise UpdateFailed(
                f"Local write failed for {self.client.host}: {err}"
            ) from err
        self.async_set_updated_data({
            **(self.data or {}),
            property_key: value,
        })
        self._property_misses[property_key] = 0
        self._write_refresh_guards[property_key] = (previous, value)
        # Verify the write without running DataUpdateCoordinator.async_refresh.
        # A monitor can be busy immediately after accepting a write; marking
        # that verification failure as a coordinator failure would turn every
        # alarm entity unavailable even though the write succeeded.
        try:
            values = await self.client.async_get_properties()
        except DeviceException as err:
            _LOGGER.warning(
                "Write to siid=%s piid=%s succeeded but verification failed: %s; "
                "keeping the confirmed optimistic state",
                siid,
                piid,
                err,
            )
            return
        self.async_set_updated_data(
            self._merge_polled_values(values, record_misses=False)
        )

    async def async_update_alarms(
        self,
        update: Callable[[list[Cgs2Alarm]], list[Cgs2Alarm] | None],
    ) -> None:
        """Atomically update the current alarm list."""
        async with self._alarm_update_lock:
            live_read = True
            try:
                raw_value = await self.client.async_get_property(
                    *CGS2_PROP_ALARMS
                )
            except DeviceException as err:
                cached_value = (self.data or {}).get(
                    CGS2_PROP_ALARMS, _UNSET
                )
                if cached_value is _UNSET:
                    raise UpdateFailed(
                        "Unable to read current alarms from "
                        f"{self.client.host}: {err}"
                    ) from err
                live_read = False
                raw_value = cached_value
                _LOGGER.warning(
                    "Unable to refresh alarms from %s before a write: %s; "
                    "using the last validated coordinator value",
                    self.client.host,
                    err,
                )
            if live_read:
                values = {CGS2_PROP_ALARMS: raw_value}
                self._apply_write_refresh_guards(values)
                raw_value = values[CGS2_PROP_ALARMS]
            try:
                alarms = parse_cgs2_alarms(raw_value, strict=True)
            except ValueError as err:
                raise UpdateFailed(
                    f"Refusing to overwrite an invalid alarm list: {err}"
                ) from err
            updated = update(alarms)
            await self.async_set_property(
                *CGS2_PROP_ALARMS,
                format_cgs2_alarms(
                    alarms if updated is None else updated,
                    source_value=raw_value,
                ),
                previous_value=raw_value,
            )
