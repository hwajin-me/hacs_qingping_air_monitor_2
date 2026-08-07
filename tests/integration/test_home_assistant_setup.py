"""Home Assistant integration setup tests."""

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
    class FakeLocalClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:ff",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            return {
                (3, 1): 45,
                (3, 4): 8,
                (3, 5): 10,
                (3, 7): 23.4,
                (3, 8): 650,
                (3, 9): 120,
                (10, 2): 32,
                (11, 1): "1,81000,1,31,6e70b659,;",
            }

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

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        FakeLocalClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    states = hass.states.async_all("sensor")
    assert len(states) == 12
    assert any(state.state == "23.4" for state in states)
    assert any(state.state == "08:10" for state in states)
