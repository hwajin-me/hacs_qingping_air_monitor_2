"""Editable alarm tones for Qingping Air Monitor 2."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
    CGS2_TONE_NAMES,
    CGS2_TONE_VALUES,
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
    """Set up an editable tone select for every alarm."""
    coordinator = get_coordinator(hass, entry.entry_id)
    device_unique_id = coordinator.device_info.mac_address.replace(":", "")
    entity_registry = er.async_get(hass)
    for alarm in parse_cgs2_alarms(
        coordinator.data.get(CGS2_PROP_ALARMS, "")
    ):
        old_entity_id = entity_registry.async_get_entity_id(
            "sensor",
            DOMAIN,
            f"{device_unique_id}_alarm_{alarm.alarm_id}_tone",
        )
        if old_entity_id:
            entity_registry.async_remove(old_entity_id)

    known_alarm_ids: set[str] = set()

    @callback
    def add_new_alarm_entities() -> None:
        new_entities: list[SelectEntity] = []
        for alarm in parse_cgs2_alarms(
            coordinator.data.get(CGS2_PROP_ALARMS, "")
        ):
            if alarm.alarm_id in known_alarm_ids:
                continue
            known_alarm_ids.add(alarm.alarm_id)
            new_entities.append(
                QingpingAlarmToneSelect(coordinator, alarm.alarm_id))
        if new_entities:
            async_add_entities(new_entities)

    add_new_alarm_entities()
    entry.async_on_unload(
        coordinator.async_add_listener(add_new_alarm_entities))


class QingpingAlarmToneSelect(
    CoordinatorEntity[QingpingCoordinator], SelectEntity
):
    """Locally select one alarm tone."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:music-note"

    def __init__(
        self,
        coordinator: QingpingCoordinator,
        alarm_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._alarm_id = alarm_id
        device_unique_id = coordinator.device_info.mac_address.replace(":", "")
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_tone")
        self._attr_name = f"Alarm {alarm_id} Tone"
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
    def options(self) -> list[str]:
        """Return official tones and preserve an unknown current hash."""
        options = list(CGS2_TONE_NAMES.values())
        alarm = self._alarm()
        if alarm and alarm.tone not in CGS2_TONE_NAMES:
            options.append(alarm.tone)
        return options

    @property
    def current_option(self) -> str | None:
        """Return the latest locally polled alarm tone."""
        alarm = self._alarm()
        if alarm is None:
            return None
        return CGS2_TONE_NAMES.get(alarm.tone, alarm.tone)

    async def async_select_option(self, option: str) -> None:
        """Write a new alarm tone through local MIoT."""
        alarms = parse_cgs2_alarms(
            self.coordinator.data.get(CGS2_PROP_ALARMS, ""))
        for alarm in alarms:
            if alarm.alarm_id != self._alarm_id:
                continue
            alarm.tone = CGS2_TONE_VALUES.get(option.lower(), option)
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
