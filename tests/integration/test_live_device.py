"""Opt-in read-only test against a physical monitor over local MIoT."""

import json
import os

import pytest

from custom_components.qingping_air_monitor_2.cgs2 import (
    CGS2_PROP_ALARMS,
    CGS2_SENSOR_PROPS,
    format_cgs2_alarms,
    parse_cgs2_alarms,
)
from custom_components.qingping_air_monitor_2.local_client import (
    QingpingLocalClient,
)

pytestmark = [pytest.mark.integration, pytest.mark.live_device]


async def test_read_all_supported_properties_from_live_device(
    hass, socket_enabled
):
    host = os.getenv("QINGPING_DEVICE_HOST")
    token = os.getenv("QINGPING_DEVICE_TOKEN")
    if not host or not token:
        pytest.skip(
            "QINGPING_DEVICE_HOST and QINGPING_DEVICE_TOKEN are required")
    assert len(token) == 32 and all(
        character in "0123456789abcdefABCDEF" for character in token
    )
    client = QingpingLocalClient(hass, host, token)

    info = await client.async_info()
    assert info.model == "cgllc.airm.cgs2"
    values = await client.async_get_properties()

    assert set(values) == CGS2_SENSOR_PROPS
    alarm_value = values[CGS2_PROP_ALARMS]
    assert isinstance(alarm_value, str)
    alarms = parse_cgs2_alarms(alarm_value, strict=True)
    formatted = format_cgs2_alarms(alarms, source_value=alarm_value)
    if alarm_value.strip().startswith("{"):
        assert json.loads(formatted) == json.loads(alarm_value)
    else:
        assert formatted == alarm_value
