"""Local-only config-flow tests."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import voluptuous_serialize

from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.qingping_air_monitor_2 import (
    async_migrate_entry,
    async_setup_entry,
)
from custom_components.qingping_air_monitor_2.config_flow import (
    BOOLEAN_SELECTOR,
    CONFIRM_DELETE,
    OptionsFlowHandler,
    QingpingAirMonitor2ConfigFlow,
    TIME_SELECTOR,
    TOKEN_VALIDATOR,
    TONE_SELECT,
    WEEKDAYS_MULTI_SELECT,
    _connection_schema,
)
from custom_components.qingping_air_monitor_2.cgs2 import (
    format_cgs2_alarms,
    parse_cgs2_alarms,
)
from custom_components.qingping_air_monitor_2.const import (
    ATTR_ALARM_ID,
    CONF_PULL_INTERVAL,
    DEFAULT_PULL_INTERVAL,
    DOMAIN,
)
from custom_components.qingping_air_monitor_2.local_client import (
    QingpingDeviceInfo,
)

pytestmark = pytest.mark.unit


def _serialized_form_fields(result):
    return {
        field["name"]: field
        for field in voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    }


async def test_initial_flow_only_requests_local_connection(hass):
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass
    flow.context = {}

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


async def test_connection_input_is_normalized_before_validation(hass):
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass
    flow.context = {}

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="aa:bb:cc:dd:ee:99",
            firmware_version="4.5.6",
        ),
    ) as validate:
        result = await flow.async_step_user({
            CONF_NAME: " Bedroom ",
            CONF_HOST: " 192.0.2.99 ",
            CONF_TOKEN: f" {'a' * 32} ",
            CONF_PULL_INTERVAL: 30,
        })

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Bedroom"
    assert result["data"][CONF_HOST] == "192.0.2.99"
    assert result["data"][CONF_TOKEN] == "a" * 32
    validate.assert_awaited_once()
    assert validate.await_args.args[1][CONF_HOST] == "192.0.2.99"


async def test_rediscovery_updates_all_local_credentials(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Existing monitor",
        unique_id="aabbccddeeff",
        data={
            CONF_HOST: "192.0.2.1",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="aa:bb:cc:dd:ee:ff",
            firmware_version="4.5.6",
        ),
    ), patch.object(
        hass.config_entries, "async_schedule_reload"
    ) as schedule_reload:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Existing monitor",
                CONF_HOST: "192.0.2.50",
                CONF_TOKEN: "2" * 32,
                CONF_PULL_INTERVAL: 75,
            },
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.50"
    assert entry.data[CONF_TOKEN] == "2" * 32
    assert entry.data[CONF_PULL_INTERVAL] == 75
    assert entry.options == {}
    schedule_reload.assert_called_once_with(entry.entry_id)


async def test_connection_update_tolerates_a_transient_missing_mac(hass):
    """A MAC-less info response must not be mistaken for another device."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Existing monitor",
        unique_id="aabbccddeeff",
        data={
            CONF_HOST: "192.0.2.1",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
    )
    entry.add_to_hass(hass)
    flow = OptionsFlowHandler(entry)
    flow.hass = hass

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="",
            firmware_version="4.5.6",
        ),
    ), patch.object(
        hass.config_entries, "async_schedule_reload"
    ) as schedule_reload:
        result = await flow.async_step_connection({
            CONF_NAME: "Existing monitor",
            CONF_HOST: "192.0.2.50",
            CONF_TOKEN: "2" * 32,
            CONF_PULL_INTERVAL: 60,
        })

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "connection_updated"
    assert entry.unique_id == "aabbccddeeff"
    assert entry.data["mac_address"] == "aa:bb:cc:dd:ee:ff"
    assert entry.data[CONF_HOST] == "192.0.2.50"
    schedule_reload.assert_called_once_with(entry.entry_id)


@pytest.mark.parametrize(
    ("entry_unique_id", "stored_mac", "live_mac", "expected_unique_id"),
    [
        (
            "aabbccddeeff",
            "aa:bb:cc:dd:ee:ff",
            "",
            "aabbccddeeff",
        ),
        (
            "192.0.2.10",
            "",
            "aa:bb:cc:dd:ee:ff",
            "aabbccddeeff",
        ),
    ],
)
async def test_user_reconfiguration_does_not_duplicate_same_host_entry(
    hass,
    entry_unique_id,
    stored_mac,
    live_mac,
    expected_unique_id,
):
    """Intermittent MAC discovery must update, not duplicate, one device."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Existing monitor",
        unique_id=entry_unique_id,
        data={
            CONF_HOST: "192.0.2.10",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
            "mac_address": stored_mac,
        },
    )
    entry.add_to_hass(hass)
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass
    flow.context = {}

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address=live_mac,
            firmware_version="4.5.6",
        ),
    ), patch.object(hass.config_entries, "async_schedule_reload"):
        result = await flow.async_step_user({
            CONF_NAME: "Existing monitor",
            CONF_HOST: "192.0.2.10",
            CONF_TOKEN: "2" * 32,
            CONF_PULL_INTERVAL: 60,
        })

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.unique_id == expected_unique_id
    assert entry.data[CONF_TOKEN] == "2" * 32


async def test_user_reconfiguration_refuses_different_mac_at_same_host(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Existing monitor",
        unique_id="aabbccddeeff",
        data={
            CONF_HOST: "192.0.2.10",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
    )
    entry.add_to_hass(hass)
    flow = QingpingAirMonitor2ConfigFlow()
    flow.hass = hass
    flow.context = {}

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="aa:bb:cc:dd:ee:99",
            firmware_version="4.5.6",
        ),
    ):
        result = await flow.async_step_user({
            CONF_NAME: "Existing monitor",
            CONF_HOST: "192.0.2.10",
            CONF_TOKEN: "2" * 32,
            CONF_PULL_INTERVAL: 60,
        })

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "wrong_device"}
    assert entry.data[CONF_TOKEN] == "1" * 32


async def test_legacy_entry_migrates_to_local_reauth(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        title="Legacy cloud entry",
        unique_id="legacy-account-id",
        data={"uid": "legacy-user", "cloud_server": "cn"},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)
    assert entry.version == 2
    with pytest.raises(ConfigEntryAuthFailed):
        await async_setup_entry(hass, entry)

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="aa:bb:cc:dd:ee:ff",
            firmware_version="4.5.6",
        ),
    ), patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reauth_confirm"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Bedroom monitor",
                CONF_HOST: "192.0.2.50",
                CONF_TOKEN: "0" * 32,
                CONF_PULL_INTERVAL: 30,
            },
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.unique_id == "aabbccddeeff"
    assert entry.data[CONF_HOST] == "192.0.2.50"
    assert "cloud_server" not in entry.data


async def test_minor_migration_consolidates_connection_options(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=0,
        data={
            CONF_HOST: "192.0.2.1",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
        options={
            CONF_HOST: "192.0.2.2",
            CONF_TOKEN: "2" * 32,
            CONF_PULL_INTERVAL: 45,
            "unrelated_option": True,
        },
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.minor_version == 1
    assert entry.data[CONF_HOST] == "192.0.2.2"
    assert entry.data[CONF_TOKEN] == "2" * 32
    assert entry.data[CONF_PULL_INTERVAL] == 45
    assert entry.options == {"unrelated_option": True}


async def test_connection_options_replace_data_atomically(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Old name",
        unique_id="192.0.2.1",
        data={
            CONF_HOST: "192.0.2.1",
            CONF_TOKEN: "1" * 32,
            CONF_PULL_INTERVAL: 30,
        },
        options={CONF_HOST: "192.0.2.99"},
    )
    entry.add_to_hass(hass)
    flow = OptionsFlowHandler(entry)
    flow.hass = hass

    with patch(
        "custom_components.qingping_air_monitor_2.config_flow."
        "_async_validate_connection",
        return_value=QingpingDeviceInfo(
            model="cgllc.airm.cgs2",
            mac_address="",
            firmware_version="4.5.6",
        ),
    ), patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await flow.async_step_connection({
            CONF_NAME: "New name",
            CONF_HOST: "192.0.2.50",
            CONF_TOKEN: "3" * 32,
            CONF_PULL_INTERVAL: 60,
        })

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "connection_updated"
    assert entry.title == "New name"
    assert entry.unique_id == "192.0.2.1"
    assert entry.data[CONF_HOST] == "192.0.2.50"
    assert entry.data[CONF_TOKEN] == "3" * 32
    assert entry.data[CONF_PULL_INTERVAL] == 60
    assert entry.options == {}
    reload.assert_called_once_with(entry.entry_id)


def test_connection_schema_defaults_to_30_second_polling():
    schema = _connection_schema({CONF_HOST: "192.168.1.10", CONF_TOKEN: "0" * 32})

    validated = schema({
        CONF_NAME: "Monitor",
        CONF_HOST: "192.168.1.10",
        CONF_TOKEN: "0" * 32,
        CONF_PULL_INTERVAL: DEFAULT_PULL_INTERVAL,
    })

    assert validated[CONF_PULL_INTERVAL] == 30


def test_connection_schema_serializes_only_native_selectors():
    fields = voluptuous_serialize.convert(
        _connection_schema({}), custom_serializer=cv.custom_serializer
    )

    assert all("selector" in field for field in fields)
    by_name = {field["name"]: field["selector"] for field in fields}
    assert by_name[CONF_NAME]["text"]["autocomplete"] == "off"
    assert by_name[CONF_HOST]["text"]["autocomplete"] == "off"
    assert by_name[CONF_TOKEN]["text"]["type"] == "password"
    assert by_name[CONF_TOKEN]["text"][
        "autocomplete"
    ] == "current-password"
    assert by_name[CONF_PULL_INTERVAL]["number"]["mode"] == "box"


def test_alarm_fields_use_compatible_form_controls():
    assert isinstance(TIME_SELECTOR, selector.TimeSelector)
    assert isinstance(WEEKDAYS_MULTI_SELECT, selector.SelectSelector)
    assert WEEKDAYS_MULTI_SELECT.config["multiple"] is True
    assert WEEKDAYS_MULTI_SELECT.config["mode"] == "dropdown"
    assert WEEKDAYS_MULTI_SELECT.config["options"] == [
        "mon", "tue", "wed", "thu", "fri", "sat", "sun"
    ]
    assert WEEKDAYS_MULTI_SELECT.config["translation_key"] == "weekday"
    assert isinstance(TONE_SELECT, selector.SelectSelector)
    assert TONE_SELECT.config["options"] == [
        "1d019fd6",
        "6e70b659",
        "8f004886",
        "fdc366a5",
        "ea2d4c02",
        "0961bb77",
        "ba2c2c8c",
        "791bacb3",
    ]
    assert TONE_SELECT.config["translation_key"] == "alarm_tone"


def test_alarm_service_schema_accepts_multiselect_weekdays():
    from custom_components.qingping_air_monitor_2 import (
        ALARM_ADD_SCHEMA,
        ALARM_UPDATE_SCHEMA,
    )

    validated = ALARM_ADD_SCHEMA({
        "time": "07:30:00",
        "weekdays": ["mon", "wed", "fri"],
    })

    assert validated["weekdays"] == ["mon", "wed", "fri"]
    validated = ALARM_UPDATE_SCHEMA({
        "alarm_id": "1",
        "weekdays": ["tue", "thu"],
    })
    assert validated["weekdays"] == ["tue", "thu"]


async def test_add_alarm_form_accepts_selector_values(hass):
    flow = OptionsFlowHandler(SimpleNamespace(entry_id="entry-1"))
    flow.hass = hass

    result = await flow.async_step_add_alarm()
    fields = {
        str(key): value
        for key, value in result["data_schema"].schema.items()
    }
    assert isinstance(fields["time"], selector.TimeSelector)
    assert fields["weekdays"] is WEEKDAYS_MULTI_SELECT
    assert isinstance(fields["tone"], selector.SelectSelector)
    assert fields["tone"].config == TONE_SELECT.config
    assert fields["enabled"] is BOOLEAN_SELECTOR
    assert fields["snooze"] is BOOLEAN_SELECTOR
    serialized_fields = _serialized_form_fields(result)
    assert serialized_fields["time"]["selector"] == {"time": {}}
    assert serialized_fields["weekdays"]["selector"]["select"][
        "multiple"
    ] is True
    assert serialized_fields["weekdays"]["selector"]["select"][
        "mode"
    ] == "dropdown"
    assert serialized_fields["tone"]["selector"]["select"][
        "mode"
    ] == "dropdown"
    assert serialized_fields["enabled"]["selector"] == {"boolean": {}}
    assert serialized_fields["snooze"]["selector"] == {"boolean": {}}
    validated = result["data_schema"]({
        "time": "07:30:00",
        "weekdays": ["mon", "wed", "fri"],
        "tone": "fdc366a5",
    })

    assert validated["time"] == "07:30:00"
    assert validated["weekdays"] == ["mon", "wed", "fri"]
    assert validated["tone"] == "fdc366a5"


@pytest.mark.parametrize("token", ["short", "z" * 32, "0" * 31])
def test_token_must_be_32_hexadecimal_characters(token):
    with pytest.raises(Exception):
        TOKEN_VALIDATOR(token)


async def test_options_flow_only_shows_connection_and_alarms(hass):
    entry = SimpleNamespace(entry_id="entry-1")
    hass.data.setdefault(DOMAIN, {})["entry-1"] = SimpleNamespace()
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


async def test_alarm_options_abort_when_entry_is_not_loaded(hass):
    flow = OptionsFlowHandler(SimpleNamespace(entry_id="not-loaded"))
    flow.hass = hass

    with pytest.raises(AbortFlow) as error:
        await flow.async_step_alarms()

    assert error.value.reason == "entry_not_loaded"


async def test_unknown_current_tone_remains_selectable(hass):
    hass.data.setdefault(DOMAIN, {})["unknown-tone"] = SimpleNamespace(
        data={(11, 1): "9,73000,1,31,future_hash,;"}
    )
    flow = OptionsFlowHandler(SimpleNamespace(
        entry_id="unknown-tone", options={}
    ))
    flow.hass = hass

    await flow.async_step_update_alarm({"alarm_id": "9"})
    result = await flow.async_step_update_alarm_details()
    tone = result["data_schema"].schema["tone"]

    assert isinstance(tone, selector.SelectSelector)
    assert "translation_key" not in tone.config
    assert tone.config["options"][-1] == {
        "value": "future_hash",
        "label": "future_hash",
    }
    assert result["data_schema"]({})["tone"] == "future_hash"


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

        async def async_update_alarms(self, update):
            alarms = parse_cgs2_alarms(self.data[(11, 1)])
            updated = update(alarms)
            value = format_cgs2_alarms(
                alarms if updated is None else updated)
            await self.async_set_property(11, 1, value)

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
    assert set(update_fields) == {"alarm_id"}
    assert isinstance(update_fields["alarm_id"], selector.SelectSelector)
    assert update_fields["alarm_id"].config["options"] == [
        {
            "value": "1",
            "label": (
                "Alarm 1 · 07:00 · "
                "Monday,Tuesday,Wednesday,Thursday,Friday · On"
            ),
        },
        {
            "value": "2",
            "label": (
                "Alarm 2 · 08:00 · "
                "Monday,Tuesday,Wednesday,Thursday,Friday · On"
            ),
        },
        {
            "value": "3",
            "label": (
                "Alarm 3 · 09:00 · "
                "Monday,Tuesday,Wednesday,Thursday,Friday · On"
            ),
        },
    ]
    assert "selector" in _serialized_form_fields(update_form)[
        ATTR_ALARM_ID
    ]

    update_details = await flow.async_step_update_alarm({"alarm_id": "2"})
    update_fields = {
        str(key): value
        for key, value in update_details["data_schema"].schema.items()
    }
    assert update_details["step_id"] == "update_alarm_details"
    assert isinstance(update_fields["time"], selector.TimeSelector)
    assert update_fields["weekdays"] is WEEKDAYS_MULTI_SELECT
    assert isinstance(update_fields["tone"], selector.SelectSelector)
    assert update_fields["tone"].config == TONE_SELECT.config
    assert update_fields["enabled"] is BOOLEAN_SELECTOR
    assert update_fields["snooze"] is BOOLEAN_SELECTOR
    assert all(
        "selector" in field
        for field in _serialized_form_fields(update_details).values()
    )
    defaults = update_details["data_schema"]({})
    assert defaults == {
        "time": "08:00:00",
        "weekdays": ["mon", "tue", "wed", "thu", "fri"],
        "tone": "fdc366a5",
        "enabled": True,
        "snooze": False,
    }

    result = await flow.async_step_reorder_alarm()
    assert result["step_id"] == "reorder_alarm"
    assert all(
        "selector" in field
        for field in _serialized_form_fields(result).values()
    )
    result = await flow.async_step_reorder_alarm({
        "alarm_id": "3",
        "position": "1",
    })
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "alarm_operation_successful"
    assert coordinator.writes[-1] == (
        11,
        1,
        "3,90000,1,31,fdc366a5,;"
        "1,70000,1,31,fdc366a5,;"
        "2,80000,1,31,fdc366a5,;",
    )

    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    delete_form = await flow.async_step_delete_alarm()
    assert all(
        "selector" in field
        for field in _serialized_form_fields(delete_form).values()
    )
    assert isinstance(
        delete_form["data_schema"].schema[CONFIRM_DELETE],
        selector.BooleanSelector,
    )
    unconfirmed = await flow.async_step_delete_alarm({
        "alarm_id": "1",
        CONFIRM_DELETE: False,
    })
    assert unconfirmed["type"] == FlowResultType.FORM
    assert unconfirmed["errors"] == {
        CONFIRM_DELETE: "delete_not_confirmed"
    }
    assert coordinator.writes[-1] == (
        11,
        1,
        "3,90000,1,31,fdc366a5,;"
        "1,70000,1,31,fdc366a5,;"
        "2,80000,1,31,fdc366a5,;",
    )

    result = await flow.async_step_delete_alarm({
        "alarm_id": "1",
        CONFIRM_DELETE: True,
    })
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "alarm_operation_successful"
    assert coordinator.writes[-1] == (
        11,
        1,
        "3,90000,1,31,fdc366a5,;2,80000,1,31,fdc366a5,;",
    )


async def test_config_flow_refuses_malformed_alarm_data(hass):
    coordinator = SimpleNamespace(
        data={(11, 1): "1,73000,1,31,fdc366a5,;BROKEN;"}
    )
    hass.data.setdefault(DOMAIN, {})["entry-broken"] = coordinator
    flow = OptionsFlowHandler(
        SimpleNamespace(entry_id="entry-broken", options={})
    )
    flow.hass = hass

    with pytest.raises(AbortFlow) as error:
        await flow.async_step_update_alarm()

    assert error.value.reason == "invalid_alarm_data"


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

    assert set(translations["config"]["step"]) == {
        "user",
        "reauth_confirm",
    }
    assert "oauth" not in text
    assert "account region" not in text
    strings = json.loads((path.parents[1] / "strings.json").read_text())
    assert strings == translations
    korean = json.loads((path.parent / "ko.json").read_text())

    def key_tree(value):
        if isinstance(value, dict):
            return {key: key_tree(item) for key, item in value.items()}
        return None

    assert key_tree(korean) == key_tree(strings)
