"""Alarm switches for Qingping Air Monitor 2."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import get_coordinator
from .cgs2 import (
    CGS2_ALARM_SWITCH_FIELDS,
    CGS2_PROP_ALARMS,
    Cgs2Alarm,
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
    """Set up enabled and snooze switches for every alarm."""
    coordinator = get_coordinator(hass, entry.entry_id)
    device_unique_id = coordinator.device_info.mac_address.replace(":", "")
    entity_registry = er.async_get(hass)
    for alarm in parse_cgs2_alarms(
        coordinator.data.get(CGS2_PROP_ALARMS, "")
    ):
        for field in CGS2_ALARM_SWITCH_FIELDS:
            old_entity_id = entity_registry.async_get_entity_id(
                "sensor",
                DOMAIN,
                f"{device_unique_id}_alarm_{alarm.alarm_id}_{field}",
            )
            if old_entity_id:
                entity_registry.async_remove(old_entity_id)
    known_alarm_ids: set[str] = set()

    @callback
    def add_new_alarm_entities() -> None:
        alarms = parse_cgs2_alarms(
            coordinator.data.get(CGS2_PROP_ALARMS, ""))
        new_entities: list[SwitchEntity] = []
        for alarm in alarms:
            if alarm.alarm_id in known_alarm_ids:
                continue
            known_alarm_ids.add(alarm.alarm_id)
            new_entities.extend(
                QingpingAlarmSwitch(coordinator, alarm.alarm_id, field)
                for field in CGS2_ALARM_SWITCH_FIELDS
            )
        if new_entities:
            async_add_entities(new_entities)

    add_new_alarm_entities()
    entry.async_on_unload(
        coordinator.async_add_listener(add_new_alarm_entities))


class QingpingAlarmSwitch(
    CoordinatorEntity[QingpingCoordinator], SwitchEntity
):
    """Locally control one boolean alarm field."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:alarm"

    def __init__(
        self,
        coordinator: QingpingCoordinator,
        alarm_id: str,
        field: str,
    ) -> None:
        super().__init__(coordinator)
        self._alarm_id = alarm_id
        self._field = field
        device_unique_id = coordinator.device_info.mac_address.replace(":", "")
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_{field}")
        self._attr_name = self._display_name()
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
    def is_on(self) -> bool | None:
        """Return the latest locally polled switch value."""
        alarm = self._alarm()
        if alarm is None:
            return None
        return alarm.enabled if self._field == "enabled" else alarm.snooze

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable this alarm field through local MIoT."""
        await self._async_set_state(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable this alarm field through local MIoT."""
        await self._async_set_state(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._attr_name = self._display_name()
        self.__dict__.pop("name", None)
        super()._handle_coordinator_update()

    def _display_name(self) -> str:
        alarm = self._alarm()
        alarm_time = alarm.time if alarm else "--:--"
        return (
            f"Alarm {self._alarm_id} ({alarm_time}) {self._field.title()}"
        )

    def _alarm(self) -> Cgs2Alarm | None:
        for alarm in parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id == self._alarm_id:
                return alarm
        return None

    async def _async_set_state(self, enabled: bool) -> None:
        alarms = parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, ""))
        for alarm in alarms:
            if alarm.alarm_id != self._alarm_id:
                continue
            raw_value = "1" if enabled else ""
            if self._field == "enabled":
                alarm.enabled_raw = raw_value
            else:
                alarm.snooze_raw = raw_value
            await self.coordinator.async_set_property(
                *CGS2_PROP_ALARMS, format_cgs2_alarms(alarms))
            return
        raise HomeAssistantError(f"Alarm {self._alarm_id} no longer exists")
