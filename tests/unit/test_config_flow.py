"""Focused config-flow tests."""

from pathlib import Path
from types import SimpleNamespace

import json
import pytest

from homeassistant.data_entry_flow import FlowResultType

from custom_components.qingping_air_monitor_2.config_flow import (
    OptionsFlowHandler,
    QingpingAirMonitor2ConfigFlow,
    _annotate_central_gateways,
    _configured_alarm_choices,
    _device_choices,
    _selected_devices,
    _selected_homes,
)
from custom_components.qingping_air_monitor_2.miot.const import DOMAIN

pytestmark = pytest.mark.unit


HOME_INFO = {
    "uid": "user-1",
    "homes": {
        "home_list": {
            "home-1": {"home_name": "Home", "group_id": "group-1"},
            "home-2": {"home_name": "Other", "group_id": "group-2"},
        }
    },
    "devices": {
        "qingping-1": {
            "did": "qingping-1",
            "name": "Bedroom monitor",
            "model": "cgllc.airm.cgs2",
            "home_id": "home-1",
            "home_name": "Home",
            "room_name": "Bedroom",
        },
        "unsupported-1": {
            "did": "unsupported-1",
            "name": "Other device",
            "model": "other.model",
            "home_id": "home-2",
        },
    },
}


def test_device_selection_only_keeps_qingping_air_monitor_2():
    choices = _device_choices(HOME_INFO)

    assert set(choices) == {"qingping-1"}
    assert set(_selected_devices(HOME_INFO, list(choices))) == {"qingping-1"}
    assert set(_selected_homes(HOME_INFO, list(choices))) == {"home-1"}


def test_central_gateway_is_only_attached_to_matching_home():
    home_info = {
        "homes": {
            "home_list": {
                "home-1": {"group_id": "group-1"},
                "home-2": {"group_id": "group-2"},
            }
        },
        "devices": {
            "gateway-1": {"home_id": "home-1"},
        },
    }

    _annotate_central_gateways(
        home_info,
        {
            "group-1": {"did": "gateway-1"},
            "group-2": {"did": "gateway-2"},
        },
    )

    homes = home_info["homes"]["home_list"]
    assert homes["home-1"]["central_did"] == "gateway-1"
    assert "central_did" not in homes["home-2"]


async def test_initial_flow_only_requests_notice_and_region(hass):
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass

    notice = await flow.async_step_eula()
    account = await flow.async_step_account()

    assert notice["type"] == FlowResultType.FORM
    assert notice["step_id"] == "eula"
    assert {str(key) for key in notice["data_schema"].schema} == {"eula"}
    assert account["type"] == FlowResultType.FORM
    assert account["step_id"] == "account"
    assert {str(key) for key in account["data_schema"].schema} == {
        "cloud_server"
    }


async def test_options_flow_shows_focused_menu(hass, monkeypatch):
    client = SimpleNamespace(refresh_oauth_info_async=_async_true)

    async def fake_get_client(**kwargs):
        return client

    monkeypatch.setattr(
        "custom_components.qingping_air_monitor_2.config_flow."
        "get_miot_instance_async",
        fake_get_client,
    )
    entry = SimpleNamespace(entry_id="entry-1")
    flow = OptionsFlowHandler(entry)
    flow.hass = hass

    result = await flow.async_step_init()

    assert result["type"] == FlowResultType.MENU
    assert result["menu_options"] == [
        "alarms",
        "refresh_devices",
        "local_network",
    ]


async def test_alarm_choices_parse_each_alarm(hass):
    prop = SimpleNamespace(
        iid=1,
        service=SimpleNamespace(iid=11),
    )

    class Client:
        async def get_prop_async(self, **kwargs):
            return "8,81000,1,31,6e70b659,1;"

    device = SimpleNamespace(
        did="qingping-1",
        model="cgllc.airm.cgs2",
        name="Bedroom monitor",
        prop_list={"sensor": [prop]},
        miot_client=Client(),
    )
    hass.data.setdefault(DOMAIN, {}).setdefault("devices", {})["entry-1"] = [
        device
    ]
    entry = SimpleNamespace(entry_id="entry-1")

    choices = await _configured_alarm_choices(hass, entry)

    assert choices == {
        "qingping-1|8": "Bedroom monitor · 08:10 · mon,tue,wed,thu,fri"
    }


def test_translation_only_exposes_focused_options():
    translation_path = (
        Path(__file__).parents[2]
        / "custom_components"
        / "qingping_air_monitor_2"
        / "translations"
        / "en.json"
    )
    translations = json.loads(translation_path.read_text())

    config_steps = set(translations["config"]["step"])
    option_steps = set(translations["options"]["step"])
    assert config_steps == {
        "eula", "account", "oauth", "oauth_error", "device_select"
    }
    assert option_steps == {
        "init",
        "alarms",
        "add_alarm",
        "update_alarm",
        "delete_alarm",
        "refresh_devices",
        "local_network",
    }


async def _async_true():
    return True
