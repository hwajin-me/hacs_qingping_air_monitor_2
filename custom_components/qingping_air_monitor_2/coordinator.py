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
        self.device_unique_id = (
            device_info.mac_address.replace(":", "") or entry.entry_id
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
        for property_key, (previous, written) in list(
            self._write_refresh_guards.items()
        ):
            self._write_refresh_guards.pop(property_key, None)
            if (
                property_key in values
                and previous != written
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
        self._record_property_results(values)
        if self.data:
            return {**self.data, **values}
        return values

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
        try:
            await self.async_refresh()
        finally:
            self._write_refresh_guards.pop(property_key, None)

    async def async_update_alarms(
        self,
        update: Callable[[list[Cgs2Alarm]], list[Cgs2Alarm] | None],
    ) -> None:
        """Atomically update the current alarm list."""
        async with self._alarm_update_lock:
            try:
                values = await self.client.async_get_properties()
            except DeviceException as err:
                raise UpdateFailed(
                    f"Unable to read current alarms from {self.client.host}: {err}"
                ) from err
            if CGS2_PROP_ALARMS not in values:
                raise UpdateFailed(
                    "Current alarm list was omitted from the device response"
                )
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
