"""Opt-in read-only test against a physical monitor over local MIoT."""

import os

import pytest
from miio import Device

pytestmark = [pytest.mark.integration, pytest.mark.live_device]

PROPERTIES = (
    (3, 1),
    (3, 4),
    (3, 5),
    (3, 7),
    (3, 8),
    (3, 9),
    (10, 2),
    (11, 1),
)


def test_read_all_supported_properties_from_live_device(socket_enabled):
    host = os.getenv("QINGPING_DEVICE_HOST")
    token = os.getenv("QINGPING_DEVICE_TOKEN")
    if not host or not token:
        pytest.skip(
            "QINGPING_DEVICE_HOST and QINGPING_DEVICE_TOKEN are required")
    device = Device(
        ip=host,
        token=token,
        model="cgllc.airm.cgs2",
        timeout=8,
    )

    info = device.info()
    assert info.model == "cgllc.airm.cgs2"
    result = device.send("get_properties", [
        {"did": "miot", "siid": siid, "piid": piid}
        for siid, piid in PROPERTIES
    ])

    returned = {
        (item["siid"], item["piid"]): item
        for item in result
    }
    assert set(returned) == set(PROPERTIES)
    assert all(item.get("code") == 0 for item in returned.values())
    assert isinstance(returned[(11, 1)].get("value"), str)
