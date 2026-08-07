"""Home Assistant integration setup tests."""

import pytest

from custom_components.qingping_air_monitor_2 import async_setup
from custom_components.qingping_air_monitor_2.miot.const import DOMAIN

pytestmark = pytest.mark.integration


async def test_async_setup_registers_alarm_services(hass):
    assert await async_setup(hass, {}) is True

    for service in ("add_alarm", "delete_alarm", "update_alarm"):
        assert hass.services.has_service(DOMAIN, service)
