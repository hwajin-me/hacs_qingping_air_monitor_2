"""Alarm deletion buttons for Qingping Air Monitor 2."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import get_coordinator
from .cgs2 import (
    CGS2_PROP_ALARMS,
    format_cgs2_alarms,
    parse_cgs2_alarms,
    remove_cgs2_alarm,
)
from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import QingpingCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a delete button for every alarm."""
    coordinator = get_coordinator(hass, entry.entry_id)
    known_alarm_ids: set[str] = set()

    @callback
    def add_new_alarm_entities() -> None:
        new_entities: list[ButtonEntity] = []
        for alarm in parse_cgs2_alarms(
            coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id in known_alarm_ids:
                continue
            known_alarm_ids.add(alarm.alarm_id)
            new_entities.append(
                QingpingAlarmDeleteButton(coordinator, alarm.alarm_id))
        if new_entities:
            async_add_entities(new_entities)

    add_new_alarm_entities()
    entry.async_on_unload(
        coordinator.async_add_listener(add_new_alarm_entities))


class QingpingAlarmDeleteButton(
    CoordinatorEntity[QingpingCoordinator], ButtonEntity
):
    """Delete one alarm through local MIoT."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:alarm-off"

    def __init__(
        self,
        coordinator: QingpingCoordinator,
        alarm_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._alarm_id = alarm_id
        device_unique_id = coordinator.device_info.mac_address.replace(":", "")
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_delete")
        self._attr_name = f"Alarm {alarm_id} Delete"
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
        return super().available and any(
            alarm.alarm_id == self._alarm_id
            for alarm in parse_cgs2_alarms(
                self.coordinator.data.get(CGS2_PROP_ALARMS, ""))
        )

    async def async_press(self) -> None:
        """Delete this alarm through local MIoT."""
        alarms = parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, ""))
        remaining = remove_cgs2_alarm(alarms, alarm_id=self._alarm_id)
        if len(remaining) == len(alarms):
            raise HomeAssistantError(
                f"Alarm {self._alarm_id} no longer exists")
        await self.coordinator.async_set_property(
            *CGS2_PROP_ALARMS, format_cgs2_alarms(remaining))
