"""Local-only config-flow tests."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.qingping_air_monitor_2.config_flow import (
    OptionsFlowHandler,
    QingpingAirMonitor2ConfigFlow,
    TOKEN_VALIDATOR,
    _connection_schema,
)
from custom_components.qingping_air_monitor_2.const import (
    CONF_PULL_INTERVAL,
    DEFAULT_PULL_INTERVAL,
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
