"""Sensor entities for Qingping Air Monitor 2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfDensity,
    UnitOfRatio,
    UnitOfSoundPressure,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import get_coordinator
from .alarm_entity_manager import setup_alarm_entity_manager
from .cgs2 import (
    CGS2_ALARM_SENSOR_FIELDS,
    CGS2_PROP_ALARMS,
    CGS2_PROP_CO2,
    CGS2_PROP_ETVOC,
    CGS2_PROP_NOISE_DECIBEL,
    CGS2_PROP_PM10,
    CGS2_PROP_PM25,
    CGS2_PROP_RELATIVE_HUMIDITY,
    CGS2_PROP_TEMPERATURE,
    cgs2_alarm_display_name,
    parse_cgs2_alarms,
)
from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import QingpingCoordinator


@dataclass(frozen=True, kw_only=True)
class QingpingSensorDescription(SensorEntityDescription):
    """Description of one local MIoT property."""

    property_key: tuple[int, int]


SENSORS = (
    QingpingSensorDescription(
        key="humidity",
        name="Humidity",
        property_key=CGS2_PROP_RELATIVE_HUMIDITY,
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    QingpingSensorDescription(
        key="temperature",
        name="Temperature",
        property_key=CGS2_PROP_TEMPERATURE,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    QingpingSensorDescription(
        key="carbon_dioxide",
        name="Carbon dioxide",
        property_key=CGS2_PROP_CO2,
        device_class=SensorDeviceClass.CO2,
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    QingpingSensorDescription(
        key="etvoc",
        name="eTVOC index",
        property_key=CGS2_PROP_ETVOC,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chemical-weapon",
    ),
    QingpingSensorDescription(
        key="pm25",
        name="PM2.5",
        property_key=CGS2_PROP_PM25,
        device_class=SensorDeviceClass.PM25,
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    QingpingSensorDescription(
        key="pm10",
        name="PM10",
        property_key=CGS2_PROP_PM10,
        device_class=SensorDeviceClass.PM10,
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    QingpingSensorDescription(
        key="sound_pressure",
        name="Sound noise",
        property_key=CGS2_PROP_NOISE_DECIBEL,
        device_class=SensorDeviceClass.SOUND_PRESSURE,
        native_unit_of_measurement=UnitOfSoundPressure.DECIBEL,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:volume-high",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up environmental and alarm sensors."""
    coordinator = get_coordinator(hass, entry.entry_id)
    async_add_entities([
        QingpingPropertySensor(coordinator, description)
        for description in SENSORS
    ])

    setup_alarm_entity_manager(
        hass,
        entry,
        coordinator,
        async_add_entities,
        lambda alarm_id: (
            QingpingAlarmSensor(
                coordinator=coordinator,
                alarm_id=alarm_id,
                field=field,
            )
            for field in CGS2_ALARM_SENSOR_FIELDS
        ),
    )


class QingpingEntity(CoordinatorEntity[QingpingCoordinator]):
    """Base entity for one locally connected monitor."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: QingpingCoordinator) -> None:
        super().__init__(coordinator)
        self._device_unique_id = coordinator.device_unique_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_unique_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=coordinator.entry.title,
            sw_version=coordinator.device_info.firmware_version,
        )


class QingpingPropertySensor(QingpingEntity, SensorEntity):
    """One environmental measurement."""

    entity_description: QingpingSensorDescription

    def __init__(
        self,
        coordinator: QingpingCoordinator,
        description: QingpingSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self._device_unique_id}_{description.key}"

    @property
    def available(self) -> bool:
        """Return unavailable after repeated omissions from polling."""
        return (
            super().available
            and self.coordinator.is_property_available(
                self.entity_description.property_key
            )
        )

    @property
    def native_value(self) -> Any:
        """Return the latest locally polled value."""
        return self.coordinator.data.get(self.entity_description.property_key)


class QingpingAlarmSensor(QingpingEntity, SensorEntity):
    """One field derived from the alarm-list property."""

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
        self._attr_unique_id = (
            f"{self._device_unique_id}_alarm_{alarm_id}_{field}")
        self._attr_name = self._display_name() or (
            f"Alarm {alarm_id} {field.replace('_', ' ').title()}"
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
            self._field,
            self.coordinator.hass.config.language,
        )

    @property
    def available(self) -> bool:
        """Return unavailable after this alarm is deleted."""
        return (
            super().available
            and self.coordinator.is_property_available(CGS2_PROP_ALARMS)
            and any(
                alarm.alarm_id == self._alarm_id
                for alarm in parse_cgs2_alarms(
                    self.coordinator.data.get(CGS2_PROP_ALARMS, "")
                )
            )
        )

    @property
    def native_value(self) -> Any:
        """Return the selected field from the latest alarm list."""
        raw_value = self.coordinator.data.get(CGS2_PROP_ALARMS, "")
        for alarm in parse_cgs2_alarms(raw_value):
            if alarm.alarm_id != self._alarm_id:
                continue
            value = alarm.field_value(self._field)
            return value
        return None
