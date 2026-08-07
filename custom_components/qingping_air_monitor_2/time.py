"""Editable alarm times for Qingping Air Monitor 2."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import get_coordinator
from .cgs2 import (
    CGS2_PROP_ALARMS,
    Cgs2Alarm,
    cgs2_time_to_raw,
    format_cgs2_alarms,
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
    device_unique_id = coordinator.device_info.mac_address.replace(":", "")
    entity_registry = er.async_get(hass)
    for alarm in parse_cgs2_alarms(
        coordinator.data.get(CGS2_PROP_ALARMS, "")
    ):
        old_entity_id = entity_registry.async_get_entity_id(
            "sensor",
            DOMAIN,
            f"{device_unique_id}_alarm_{alarm.alarm_id}_time",
        )
        if old_entity_id:
            entity_registry.async_remove(old_entity_id)

    known_alarm_ids: set[str] = set()

    @callback
    def add_new_alarm_entities() -> None:
        new_entities: list[TimeEntity] = []
        for alarm in parse_cgs2_alarms(
            coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id in known_alarm_ids:
                continue
            known_alarm_ids.add(alarm.alarm_id)
            new_entities.append(
                QingpingAlarmTime(coordinator, alarm.alarm_id))
        if new_entities:
            async_add_entities(new_entities)

    add_new_alarm_entities()
    entry.async_on_unload(
        coordinator.async_add_listener(add_new_alarm_entities))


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
        device_unique_id = coordinator.device_info.mac_address.replace(":", "")
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_time")
        self._attr_name = f"Alarm {alarm_id} Time"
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
        return super().available and self._alarm() is not None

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
        alarms = parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, ""))
        for alarm in alarms:
            if alarm.alarm_id != self._alarm_id:
                continue
            alarm.time_raw = cgs2_time_to_raw(value.isoformat())
            await self.coordinator.async_set_property(
                *CGS2_PROP_ALARMS, format_cgs2_alarms(alarms))
            return
        raise HomeAssistantError(f"Alarm {self._alarm_id} no longer exists")

    def _alarm(self) -> Cgs2Alarm | None:
        for alarm in parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id == self._alarm_id:
                return alarm
        return None
