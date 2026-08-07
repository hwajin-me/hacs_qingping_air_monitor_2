"""Home Assistant integration setup tests."""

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

    for service in ("add_alarm", "delete_alarm", "update_alarm"):
        assert hass.services.has_service(DOMAIN, service)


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
    for field in ("enabled", "snooze"):
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"aabbccddeeff_alarm_1_{field}",
            suggested_object_id=f"old_alarm_1_{field}",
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
    assert len(states) == 10
    assert len(switches) == 2
    for field in ("enabled", "snooze"):
        assert entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"aabbccddeeff_alarm_1_{field}"
        ) is None
    assert any(state.state == "23.4" for state in states)
    assert any(state.state == "08:10" for state in states)
    assert any(
        state.state == "Monday,Tuesday,Wednesday,Thursday,Friday"
        for state in states
    )

    enabled_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("alarm_1_enabled")
    )
    snooze_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("alarm_1_snooze")
    )
    assert hass.states.get(enabled_entity_id).state == "on"
    assert hass.states.get(snooze_entity_id).state == "off"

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
