"""Local-only config-flow tests."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector

from custom_components.qingping_air_monitor_2.config_flow import (
    OptionsFlowHandler,
    QingpingAirMonitor2ConfigFlow,
    TIME_SELECTOR,
    TOKEN_VALIDATOR,
    TONE_SELECTOR,
    WEEKDAYS_SELECTOR,
    _connection_schema,
)
from custom_components.qingping_air_monitor_2.const import (
    CONF_PULL_INTERVAL,
    DEFAULT_PULL_INTERVAL,
    DOMAIN,
)

pytestmark = pytest.mark.unit


async def test_initial_flow_only_requests_local_connection(hass):
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass

    result = await flow.async_step_user()

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert {str(key) for key in result["data_schema"].schema} == {
        CONF_NAME,
        CONF_HOST,
        CONF_TOKEN,
        CONF_PULL_INTERVAL,
    }


async def test_home_assistant_flow_manager_loads_config_flow(hass):
    result = await hass.config_entries.flow.async_init(
        "qingping_air_monitor_2",
        context={"source": SOURCE_USER},
    )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"


def test_connection_schema_defaults_to_30_second_polling():
    schema = _connection_schema({CONF_HOST: "192.168.1.10", CONF_TOKEN: "0" * 32})

    validated = schema({
        CONF_NAME: "Monitor",
        CONF_HOST: "192.168.1.10",
        CONF_TOKEN: "0" * 32,
        CONF_PULL_INTERVAL: DEFAULT_PULL_INTERVAL,
    })

    assert validated[CONF_PULL_INTERVAL] == 30


def test_alarm_fields_use_native_selectors():
    assert isinstance(TIME_SELECTOR, selector.TimeSelector)
    assert isinstance(WEEKDAYS_SELECTOR, selector.SelectSelector)
    assert WEEKDAYS_SELECTOR.config["multiple"] is True
    assert [
        option["value"] for option in WEEKDAYS_SELECTOR.config["options"]
    ] == ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

    assert isinstance(TONE_SELECTOR, selector.SelectSelector)
    assert [
        option["label"] for option in TONE_SELECTOR.config["options"]
    ] == [
        "Exotic Guitar",
        "Lively Piano",
        "Story Piano",
        "Beep",
        "Cuckoo",
        "Digital Ringtone",
        "Digital Ringtone 2",
        "Telephone Ringtone",
    ]


async def test_add_alarm_form_accepts_selector_values(hass):
    flow = OptionsFlowHandler(SimpleNamespace(entry_id="entry-1"))
    flow.hass = hass

    result = await flow.async_step_add_alarm()
    fields = {
        str(key): value
        for key, value in result["data_schema"].schema.items()
    }
    assert isinstance(fields["time"], selector.TimeSelector)
    assert isinstance(fields["weekdays"], selector.SelectSelector)
    assert fields["weekdays"].config["multiple"] is True
    assert isinstance(fields["tone"], selector.SelectSelector)
    validated = result["data_schema"]({
        "time": "07:30:00",
        "weekdays": ["mon", "wed", "fri"],
        "tone": "Beep",
    })

    assert validated["time"] == "07:30:00"
    assert validated["weekdays"] == ["mon", "wed", "fri"]
    assert validated["tone"] == "Beep"


@pytest.mark.parametrize("token", ["short", "z" * 32, "0" * 31])
def test_token_must_be_32_hexadecimal_characters(token):
    with pytest.raises(Exception):
        TOKEN_VALIDATOR(token)


async def test_options_flow_only_shows_connection_and_alarms(hass):
    entry = SimpleNamespace(entry_id="entry-1")
    flow = OptionsFlowHandler(entry)
    flow.hass = hass

    result = await flow.async_step_init()

    assert result["type"] == FlowResultType.MENU
    assert result["menu_options"] == ["connection", "alarms"]

    result = await flow.async_step_alarms()
    assert result["menu_options"] == [
        "add_alarm",
        "update_alarm",
        "reorder_alarm",
        "delete_alarm",
    ]


async def test_reorder_and_delete_alarm_are_config_flow_only(hass):
    class FakeCoordinator:
        def __init__(self):
            self.data = {
                (11, 1): (
                    "1,70000,1,31,fdc366a5,;"
                    "2,80000,1,31,fdc366a5,;"
                    "3,90000,1,31,fdc366a5,;"
                )
            }
            self.writes = []

        async def async_set_property(self, siid, piid, value):
            self.writes.append((siid, piid, value))
            self.data[(siid, piid)] = value

    coordinator = FakeCoordinator()
    hass.data.setdefault(DOMAIN, {})["entry-1"] = coordinator
    entry = SimpleNamespace(entry_id="entry-1", options={})
    flow = OptionsFlowHandler(entry)
    flow.hass = hass

    update_form = await flow.async_step_update_alarm()
    update_fields = {
        str(key): value
        for key, value in update_form["data_schema"].schema.items()
    }
    assert isinstance(update_fields["time"], selector.TimeSelector)
    assert isinstance(update_fields["weekdays"], selector.SelectSelector)
    assert update_fields["weekdays"].config["multiple"] is True
    assert isinstance(update_fields["tone"], selector.SelectSelector)

    result = await flow.async_step_reorder_alarm()
    assert result["step_id"] == "reorder_alarm"
    result = await flow.async_step_reorder_alarm({
        "alarm_id": "3",
        "position": "1",
    })
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert coordinator.writes[-1] == (
        11,
        1,
        "3,90000,1,31,fdc366a5,;"
        "1,70000,1,31,fdc366a5,;"
        "2,80000,1,31,fdc366a5,;",
    )

    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_delete_alarm({"alarm_id": "1"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert coordinator.writes[-1] == (
        11,
        1,
        "3,90000,1,31,fdc366a5,;2,80000,1,31,fdc366a5,;",
    )


def test_translations_contain_no_cloud_login_steps():
    path = (
        Path(__file__).parents[2]
        / "custom_components"
        / "qingping_air_monitor_2"
        / "translations"
        / "en.json"
    )
    translations = json.loads(path.read_text())
    text = json.dumps(translations).lower()

    assert set(translations["config"]["step"]) == {"user"}
    assert "oauth" not in text
    assert "account region" not in text
    strings = json.loads((path.parents[1] / "strings.json").read_text())
    assert strings == translations
