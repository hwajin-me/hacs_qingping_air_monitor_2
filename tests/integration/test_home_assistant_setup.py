"""Home Assistant integration setup tests."""

import asyncio

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers import entity_registry as er

from custom_components.qingping_air_monitor_2 import async_setup
from custom_components.qingping_air_monitor_2.const import (
    CONF_PULL_INTERVAL,
    DOMAIN,
)
from custom_components.qingping_air_monitor_2.local_client import (
    QingpingDeviceInfo,
)

pytestmark = pytest.mark.integration


async def test_async_setup_registers_alarm_services(hass):
    assert await async_setup(hass, {}) is True

    for service in ("add_alarm", "update_alarm"):
        assert hass.services.has_service(DOMAIN, service)
    assert not hass.services.has_service(DOMAIN, "delete_alarm")


async def test_config_entry_creates_local_coordinator_and_sensors(hass):
    clients = []

    class FakeLocalClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 1): 45,
                (3, 4): 8,
                (3, 5): 10,
                (3, 7): 23.4,
                (3, 8): 650,
                (3, 9): 120,
                (10, 2): 32,
                (11, 1): "1,81000,1,31,6e70b659,;",
            }
            self.writes = []
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:ff",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            return dict(self.properties)

        async def async_set_property(self, siid, piid, value):
            self.writes.append((siid, piid, value))
            self.properties[(siid, piid)] = value

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Bedroom monitor",
        unique_id="aabbccddeeff",
        data={
            "host": "192.0.2.10",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    for field in ("enabled", "snooze", "time", "tone"):
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"aabbccddeeff_alarm_1_{field}",
            suggested_object_id=f"old_alarm_1_{field}",
            config_entry=entry,
        )
    legacy_delete_button = entity_registry.async_get_or_create(
        "button",
        DOMAIN,
        "aabbccddeeff_alarm_1_delete",
        suggested_object_id="old_alarm_1_delete",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        FakeLocalClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    states = hass.states.async_all("sensor")
    switches = hass.states.async_all("switch")
    times = hass.states.async_all("time")
    selects = hass.states.async_all("select")
    assert len(states) == 8
    assert len(switches) == 2
    assert len(times) == 1
    assert len(selects) == 1
    assert not hass.states.async_all("button")
    assert entity_registry.async_get(legacy_delete_button.entity_id) is None
    for field in ("enabled", "snooze", "time", "tone"):
        assert entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"aabbccddeeff_alarm_1_{field}"
        ) is None
    assert any(state.state == "23.4" for state in states)
    assert any(
        state.state == "Monday,Tuesday,Wednesday,Thursday,Friday"
        for state in states
    )

    enabled_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("enabled")
    )
    snooze_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("snooze")
    )
    time_entity_id = times[0].entity_id
    tone_entity_id = selects[0].entity_id
    assert hass.states.get(enabled_entity_id).state == "on"
    assert hass.states.get(snooze_entity_id).state == "off"
    assert "Alarm 1 (08:10) Enabled" in (
        hass.states.get(enabled_entity_id).attributes["friendly_name"]
    )
    assert hass.states.get(time_entity_id).state == "08:10:00"
    assert hass.states.get(tone_entity_id).state == "Lively Piano"

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": enabled_entity_id}, blocking=True)
    assert clients[0].writes[-1] == (
        11, 1, "1,81000,,31,6e70b659,;")
    assert hass.states.get(enabled_entity_id).state == "off"

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": snooze_entity_id}, blocking=True)
    assert clients[0].writes[-1] == (
        11, 1, "1,81000,,31,6e70b659,1;")
    assert hass.states.get(snooze_entity_id).state == "on"

    await hass.services.async_call(
        "time",
        "set_value",
        {"entity_id": time_entity_id, "time": "09:20:00"},
        blocking=True,
    )
    assert clients[0].writes[-1] == (
        11, 1, "1,92000,,31,6e70b659,1;")
    assert hass.states.get(time_entity_id).state == "09:20:00"
    assert "Alarm 1 (09:20) Enabled" in (
        hass.states.get(enabled_entity_id).attributes["friendly_name"]
    )

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": tone_entity_id, "option": "Beep"},
        blocking=True,
    )
    assert clients[0].writes[-1] == (
        11, 1, "1,92000,,31,fdc366a5,1;")
    assert hass.states.get(tone_entity_id).state == "Beep"


async def test_partial_refresh_after_alarm_toggle_preserves_all_alarms(hass):
    clients = []

    class PartialRefreshClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 7): 23.4,
                (11, 1): (
                    "1,70000,,31,fdc366a5,;"
                    "2,80000,1,31,6e70b659,;"
                ),
            }
            self.omit_alarms_once = False
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:11",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            if self.omit_alarms_once:
                self.omit_alarms_once = False
                return {(3, 7): self.properties[(3, 7)]}
            return dict(self.properties)

        async def async_set_property(self, siid, piid, value):
            await asyncio.sleep(0)
            self.properties[(siid, piid)] = value
            self.omit_alarms_once = True

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Bedroom monitor",
        unique_id="aabbccddee11",
        data={
            "host": "192.0.2.11",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        PartialRefreshClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    enabled_switches = {
        state.attributes["friendly_name"]: state.entity_id
        for state in hass.states.async_all("switch")
        if state.entity_id.endswith("enabled")
    }
    alarm_1 = next(
        entity_id for name, entity_id in enabled_switches.items()
        if "Alarm 1" in name
    )
    alarm_2 = next(
        entity_id for name, entity_id in enabled_switches.items()
        if "Alarm 2" in name
    )

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": alarm_1}, blocking=True)

    assert clients[0].properties[(11, 1)] == (
        "1,70000,1,31,fdc366a5,;2,80000,1,31,6e70b659,;"
    )
    assert hass.states.get(alarm_1).state == "on"
    assert hass.states.get(alarm_2).state == "on"

    snooze_2 = next(
        state.entity_id for state in hass.states.async_all("switch")
        if state.entity_id.endswith("snooze")
        and "Alarm 2" in state.attributes["friendly_name"]
    )
    await asyncio.gather(
        hass.services.async_call(
            "switch", "turn_off", {"entity_id": alarm_1}, blocking=True),
        hass.services.async_call(
            "switch", "turn_on", {"entity_id": snooze_2}, blocking=True),
    )

    assert clients[0].properties[(11, 1)] == (
        "1,70000,,31,fdc366a5,;2,80000,1,31,6e70b659,1;"
    )
    assert hass.states.get(alarm_1).state == "off"
    assert hass.states.get(snooze_2).state == "on"

    await hass.services.async_call(
        DOMAIN,
        "update_alarm",
        {"alarm_id": "2", "time": "07:00"},
        blocking=True,
    )
    assert clients[0].properties[(11, 1)] == (
        "1,70000,,31,fdc366a5,;2,70000,1,31,6e70b659,1;"
    )
