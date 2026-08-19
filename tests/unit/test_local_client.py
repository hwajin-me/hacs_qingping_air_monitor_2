"""Tests for the local MIoT client and polling coordinator."""

from types import SimpleNamespace
import socket

import pytest
from miio.exceptions import DeviceException

from custom_components.qingping_air_monitor_2.cgs2 import (
    CGS2_PROP_ALARMS,
    CGS2_PROP_TEMPERATURE,
)
from custom_components.qingping_air_monitor_2.local_client import (
    QingpingLocalClient,
    UnsupportedDeviceError,
)

pytestmark = pytest.mark.unit


class FakeDevice:
    def __init__(self, ip, token, model, timeout):
        self.ip = ip
        self.token = token
        self.model = model
        self.timeout = timeout
        self.commands = []
        self.info_result = SimpleNamespace(
            model="cgllc.airm.cgs2",
            mac_address="AA:BB:CC:DD:EE:FF",
            firmware_version="4.3.1",
        )

    def info(self):
        return self.info_result

    def send(self, method, params):
        self.commands.append((method, params))
        if method == "get_properties":
            return [
                {"did": "miot", "siid": 3, "piid": 7, "code": 0, "value": 23.4},
                {"did": "miot", "siid": 11, "piid": 1, "code": 0, "value": ""},
            ]
        return [{"did": "miot", "siid": 11, "piid": 1, "code": 0}]


@pytest.fixture
def fake_device(monkeypatch):
    monkeypatch.setattr(
        "custom_components.qingping_air_monitor_2.local_client.Device",
        FakeDevice,
    )


async def test_client_validates_model_and_reads_supported_properties(
    hass, fake_device
):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)

    info = await client.async_info()
    values = await client.async_get_properties()

    assert info.mac_address == "aa:bb:cc:dd:ee:ff"
    assert values[CGS2_PROP_TEMPERATURE] == 23.4
    assert values[CGS2_PROP_ALARMS] == ""
    method, params = client._device.commands[0]
    assert method == "get_properties"
    assert len(params) == 8
    assert all(param["did"] == "miot" for param in params)


async def test_client_ignores_success_responses_without_values(
    hass, fake_device
):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)
    client._device.send = lambda method, params: [
        {"siid": 3, "piid": 7, "code": 0, "value": None},
        {"siid": 11, "piid": 1, "code": 0, "value": ""},
    ]

    values = await client.async_get_properties()

    assert CGS2_PROP_TEMPERATURE not in values
    assert values[CGS2_PROP_ALARMS] == ""


async def test_client_reads_one_property_without_requesting_full_snapshot(
    hass, fake_device
):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)

    value = await client.async_get_property(*CGS2_PROP_ALARMS)

    method, params = client._device.commands[0]
    assert method == "get_properties"
    assert params == [{"did": "miot", "siid": 11, "piid": 1}]
    assert value == ""


async def test_client_retries_one_transient_undecodable_read(hass, fake_device):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)
    original_send = client._device.send
    calls = 0

    def flaky_send(method, params):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TypeError("byte indices must be integers or slices, not str")
        return original_send(method, params)

    client._device.send = flaky_send

    assert await client.async_get_property(*CGS2_PROP_ALARMS) == ""
    assert calls == 2


async def test_client_rejects_other_models(hass, fake_device):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)
    client._device.info_result.model = "other.device"

    with pytest.raises(UnsupportedDeviceError):
        await client.async_info()


async def test_client_normalizes_dns_errors(hass, fake_device):
    client = QingpingLocalClient(hass, "invalid.local", "0" * 32)

    def raise_dns_error():
        raise socket.gaierror("not found")

    client._device.info = raise_dns_error

    with pytest.raises(DeviceException, match="Unable to connect"):
        await client.async_info()


async def test_alarm_write_uses_local_set_properties(hass, fake_device):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)

    await client.async_set_property(11, 1, "1,81000,1,31,6e70b659,;")

    method, params = client._device.commands[0]
    assert method == "set_properties"
    assert params == [{
        "did": "miot",
        "siid": 11,
        "piid": 1,
        "value": "1,81000,1,31,6e70b659,;",
    }]


@pytest.mark.parametrize("method", ["get_properties", "set_properties"])
async def test_client_normalizes_protocol_value_errors(
    hass, fake_device, method
):
    client = QingpingLocalClient(hass, "192.168.1.10", "0" * 32)

    def raise_value_error(called_method, params):
        if called_method == method:
            raise ValueError("malformed protocol response")
        return []

    client._device.send = raise_value_error

    with pytest.raises(DeviceException):
        if method == "get_properties":
            await client.async_get_properties()
        else:
            await client.async_set_property(11, 1, "")
