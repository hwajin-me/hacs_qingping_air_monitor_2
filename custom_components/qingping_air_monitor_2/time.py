"""Editable alarm times for Qingping Air Monitor 2."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import get_coordinator
from .alarm_entity_manager import setup_alarm_entity_manager
from .cgs2 import (
    CGS2_PROP_ALARMS,
    Cgs2Alarm,
    cgs2_alarm_display_name,
    cgs2_time_to_raw,
    parse_cgs2_alarms,
)
from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import QingpingCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up an editable time entity for every alarm."""
    coordinator = get_coordinator(hass, entry.entry_id)
    setup_alarm_entity_manager(
        hass,
        entry,
        coordinator,
        async_add_entities,
        lambda alarm_id: [QingpingAlarmTime(coordinator, alarm_id)],
    )


class QingpingAlarmTime(
    CoordinatorEntity[QingpingCoordinator], TimeEntity
):
    """Locally edit one alarm time."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:clock-edit-outline"

    def __init__(
        self,
        coordinator: QingpingCoordinator,
        alarm_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._alarm_id = alarm_id
        device_unique_id = coordinator.device_unique_id
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_time")
        self._attr_name = self._display_name() or f"Alarm {alarm_id} Time"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_unique_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=coordinator.entry.title,
            sw_version=coordinator.device_info.firmware_version,
        )

    @property
    def available(self) -> bool:
        """Return unavailable after this alarm is deleted."""
        return (
            super().available
            and self.coordinator.is_property_available(CGS2_PROP_ALARMS)
            and self._alarm() is not None
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Keep the label aligned with current alarm order and time."""
        if display_name := self._display_name():
            self._attr_name = display_name
            self.__dict__.pop("name", None)
        super()._handle_coordinator_update()

    def _display_name(self) -> str | None:
        return cgs2_alarm_display_name(
            self.coordinator.data.get(CGS2_PROP_ALARMS, ""),
            self._alarm_id,
            "time",
            self.coordinator.hass.config.language,
        )

    @property
    def native_value(self) -> time | None:
        """Return the latest locally polled alarm time."""
        alarm = self._alarm()
        if alarm is None:
            return None
        try:
            raw_value = int(alarm.time_raw)
            return time(
                hour=raw_value // 10000,
                minute=(raw_value % 10000) // 100,
                second=raw_value % 100,
            )
        except ValueError:
            return None

    async def async_set_value(self, value: time) -> None:
        """Write a new alarm time through local MIoT."""
        def update(alarms: list[Cgs2Alarm]) -> None:
            for alarm in alarms:
                if alarm.alarm_id != self._alarm_id:
                    continue
                alarm.time_raw = cgs2_time_to_raw(value.isoformat())
                return
            raise HomeAssistantError(
                f"Alarm {self._alarm_id} no longer exists")

        await self.coordinator.async_update_alarms(update)

    def _alarm(self) -> Cgs2Alarm | None:
        for alarm in parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id == self._alarm_id:
                return alarm
        return None
