# -*- coding: utf-8 -*-
"""
Copyright (C) 2024 Xiaomi Corporation.

The ownership and intellectual property rights of Xiaomi Home Assistant
Integration and related Xiaomi cloud service API interface provided under this
license, including source code and object code (collectively, "Licensed Work"),
are owned by Xiaomi. Subject to the terms and conditions of this License, Xiaomi
hereby grants you a personal, limited, non-exclusive, non-transferable,
non-sublicensable, and royalty-free license to reproduce, use, modify, and
distribute the Licensed Work only for your use of Home Assistant for
non-commercial purposes. For the avoidance of doubt, Xiaomi does not authorize
you to use the Licensed Work for any other purpose, including but not limited
to use Licensed Work to develop applications (APP), Web services, and other
forms of software.

You may reproduce and distribute copies of the Licensed Work, with or without
modifications, whether in source or object form, provided that you must give
any other recipients of the Licensed Work a copy of this License and retain all
copyright and disclaimers.

Xiaomi provides the Licensed Work on an "AS IS" BASIS, WITHOUT WARRANTIES OR
CONDITIONS OF ANY KIND, either express or implied, including, without
limitation, any warranties, undertakes, or conditions of TITLE, NO ERROR OR
OMISSION, CONTINUITY, RELIABILITY, NON-INFRINGEMENT, MERCHANTABILITY, or
FITNESS FOR A PARTICULAR PURPOSE. In any event, you are solely responsible
for any direct, indirect, special, incidental, or consequential damages or
losses arising from the use or inability to use the Licensed Work.

Xiaomi reserves all rights not expressly granted to you in this License.
Except for the rights expressly granted by Xiaomi under this License, Xiaomi
does not authorize you in any form to use the trademarks, copyrights, or other
forms of intellectual property rights of Xiaomi and its affiliates, including,
without limitation, without obtaining other written permission from Xiaomi, you
shall not use "Xiaomi", "Mijia" and other words related to Xiaomi or words that
may make the public associate with Xiaomi in any form to publicize or promote
the software or hardware devices that use the Licensed Work.

Xiaomi has the right to immediately terminate all your authorization under this
License in the event:
1. You assert patent invalidation, litigation, or other claims against patents
or other intellectual property rights of Xiaomi or its affiliates; or,
2. You make, have made, manufacture, sell, or offer to sell products that knock
off Xiaomi or its affiliates' products.

Sensor entities for Qingping Air Monitor 2.
"""
from __future__ import annotations
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONCENTRATION_PARTS_PER_MILLION,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.components.sensor import DEVICE_CLASS_UNITS

from .miot.miot_device import MIoTDevice, MIoTPropertyEntity
from .miot.miot_spec import MIoTSpecProperty
from .miot.const import DOMAIN
from .cgs2 import (
    CGS2_ALARM_FIELDS,
    CGS2_PROP_ALARMS,
    CGS2_PROP_CO2,
    CGS2_PROP_ETVOC,
    CGS2_PROP_NOISE_DECIBEL,
    CGS2_PROP_PM10,
    CGS2_PROP_PM25,
    CGS2_PROP_RELATIVE_HUMIDITY,
    CGS2_PROP_TEMPERATURE,
    is_cgs2_model,
    is_cgs2_sensor_property,
    parse_cgs2_alarms,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a config entry."""
    device_list: list[MIoTDevice] = hass.data[DOMAIN]['devices'][
        config_entry.entry_id]

    new_entities = []
    for miot_device in device_list:
        if not is_cgs2_model(miot_device.model):
            continue
        props = [
            prop
            for platform_props in miot_device.prop_list.values()
            for prop in platform_props
        ]
        for prop in props:
            prop_key = (prop.service.iid, prop.iid)
            if not is_cgs2_sensor_property(*prop_key):
                continue
            if prop_key == CGS2_PROP_ALARMS:
                raw_value = await miot_device.miot_client.get_prop_async(
                    did=miot_device.did, siid=prop.service.iid, piid=prop.iid)
                for alarm in parse_cgs2_alarms(raw_value):
                    for field in CGS2_ALARM_FIELDS:
                        new_entities.append(Cgs2AlarmSensor(
                            miot_device=miot_device,
                            spec=prop,
                            alarm_id=alarm.alarm_id,
                            field=field))
                continue
            new_entities.append(Sensor(miot_device=miot_device, spec=prop))

    if new_entities:
        async_add_entities(new_entities)


class Sensor(MIoTPropertyEntity, SensorEntity):
    """Sensor entities for Qingping Air Monitor 2."""

    def __init__(self, miot_device: MIoTDevice, spec: MIoTSpecProperty) -> None:
        """Initialize the Sensor."""
        super().__init__(miot_device=miot_device, spec=spec)
        self._apply_cgs2_sensor_metadata()
        # Set device_class
        if self._value_list:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_icon = 'mdi:format-text'
            self._attr_native_unit_of_measurement = None
            self._attr_options = self._value_list.descriptions
        else:
            self._attr_device_class = spec.device_class
            if spec.external_unit:
                self._attr_native_unit_of_measurement = spec.external_unit
            else:
                # device_class is not empty but unit is empty.
                # Set the default unit according to device_class.
                unit_sets = DEVICE_CLASS_UNITS.get(
                    self._attr_device_class, None)  # type: ignore
                self._attr_native_unit_of_measurement = list(
                    unit_sets)[0] if unit_sets else None
            # Set suggested precision
            if spec.format_ == float:
                self._attr_suggested_display_precision = spec.precision
            # Set state_class
            if spec.state_class:
                self._attr_state_class = spec.state_class
        # Set icon
        if spec.icon and not self.device_class:
            self._attr_icon = spec.icon

    def _apply_cgs2_sensor_metadata(self) -> None:
        prop_key = (self.service.iid, self.spec.iid)
        if prop_key == CGS2_PROP_RELATIVE_HUMIDITY:
            self.spec.device_class = SensorDeviceClass.HUMIDITY
            self.spec.external_unit = PERCENTAGE
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_TEMPERATURE:
            self.spec.device_class = SensorDeviceClass.TEMPERATURE
            self.spec.external_unit = UnitOfTemperature.CELSIUS
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_CO2:
            self.spec.device_class = SensorDeviceClass.CO2
            self.spec.external_unit = CONCENTRATION_PARTS_PER_MILLION
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_ETVOC:
            self.spec.device_class = (
                SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS)
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_PM25:
            self.spec.device_class = SensorDeviceClass.PM25
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_PM10:
            self.spec.device_class = SensorDeviceClass.PM10
            self.spec.state_class = SensorStateClass.MEASUREMENT
        elif prop_key == CGS2_PROP_NOISE_DECIBEL:
            self.spec.external_unit = SIGNAL_STRENGTH_DECIBELS
            self.spec.state_class = SensorStateClass.MEASUREMENT
            self.spec.icon = 'mdi:volume-high'

    @property
    def native_value(self) -> Any:
        """Return the current value of the sensor."""
        if self._value_range and isinstance(self._value, (int, float)):
            if (
                self._value < self._value_range.min_
                or self._value > self._value_range.max_
            ):
                _LOGGER.info(
                    '%s, data exception, out of range, %s, %s',
                    self.entity_id, self._value, self._value_range)
        if self._value_list:
            return self.get_vlist_description(self._value)
        if isinstance(self._value, str):
            return self._value[:255]
        return self._value


class Cgs2AlarmSensor(MIoTPropertyEntity, SensorEntity):
    """Derived alarm sensor for Qingping Air Monitor 2."""

    def __init__(
        self,
        miot_device: MIoTDevice,
        spec: MIoTSpecProperty,
        alarm_id: str,
        field: str,
    ) -> None:
        super().__init__(miot_device=miot_device, spec=spec)
        self._alarm_id = alarm_id
        self._field = field
        self.entity_id = (
            f'{DOMAIN}.{self.miot_device.did_tag}_alarm_'
            f'{alarm_id}_{field}')
        self._attr_unique_id = self.entity_id
        self._attr_name = f'Alarm {alarm_id} {field.replace("_", " ").title()}'
        self._attr_icon = 'mdi:alarm'
        if field in ('enabled', 'snooze'):
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ['off', 'on']

    @property
    def native_value(self) -> Any:
        """Return the current alarm field value."""
        for alarm in parse_cgs2_alarms(self._value):
            if alarm.alarm_id != self._alarm_id:
                continue
            value = alarm.field_value(self._field)
            if isinstance(value, bool):
                return 'on' if value else 'off'
            return value
        return None
