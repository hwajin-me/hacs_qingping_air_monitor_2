"""Editable alarm tones for Qingping Air Monitor 2."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
    CGS2_TONE_NAMES,
    CGS2_TONE_VALUES,
    Cgs2Alarm,
    cgs2_alarm_display_name,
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
    setup_alarm_entity_manager(
        hass,
        entry,
        coordinator,
        async_add_entities,
        lambda alarm_id: [QingpingAlarmToneSelect(coordinator, alarm_id)],
    )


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
        device_unique_id = coordinator.device_unique_id
        self._attr_unique_id = (
            f"{device_unique_id}_alarm_{alarm_id}_tone")
        self._attr_name = self._display_name() or f"Alarm {alarm_id} Tone"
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
            "tone",
            self.coordinator.hass.config.language,
        )

    @property
    def options(self) -> list[str]:
        """Return official tones and preserve an unknown current hash."""
        options = list(CGS2_TONE_NAMES.values())
        alarm = self._alarm()
        if alarm:
            current = CGS2_TONE_NAMES.get(alarm.tone, alarm.tone)
            if current not in options:
                options.append(current)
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
        def update(alarms: list[Cgs2Alarm]) -> None:
            for alarm in alarms:
                if alarm.alarm_id != self._alarm_id:
                    continue
                alarm.tone = CGS2_TONE_VALUES.get(option.lower(), option)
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
