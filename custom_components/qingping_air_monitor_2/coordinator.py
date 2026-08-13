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
    Cgs2Alarm,
    format_cgs2_alarms,
    parse_cgs2_alarms,
)
from .const import CONF_PULL_INTERVAL, DEFAULT_PULL_INTERVAL, DOMAIN
from .local_client import QingpingDeviceInfo, QingpingLocalClient

_LOGGER = logging.getLogger(__name__)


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
        self._alarm_update_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[tuple[int, int], Any]:
        try:
            values = await self.client.async_get_properties()
        except DeviceException as err:
            raise UpdateFailed(
                f"Local polling failed for {self.client.host}: {err}"
            ) from err
        if self.data:
            return {**self.data, **values}
        return values

    async def async_set_property(
        self, siid: int, piid: int, value: Any
    ) -> None:
        """Write locally and immediately refresh coordinator data."""
        try:
            await self.client.async_set_property(siid, piid, value)
        except DeviceException as err:
            raise UpdateFailed(
                f"Local write failed for {self.client.host}: {err}"
            ) from err
        self.async_set_updated_data({
            **(self.data or {}),
            (siid, piid): value,
        })
        await self.async_refresh()

    async def async_update_alarms(
        self,
        update: Callable[[list[Cgs2Alarm]], list[Cgs2Alarm] | None],
    ) -> None:
        """Atomically update the current alarm list."""
        async with self._alarm_update_lock:
            alarms = parse_cgs2_alarms(
                (self.data or {}).get(CGS2_PROP_ALARMS, ""))
            updated = update(alarms)
            await self.async_set_property(
                *CGS2_PROP_ALARMS,
                format_cgs2_alarms(alarms if updated is None else updated),
            )
