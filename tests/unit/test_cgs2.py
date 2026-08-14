"""Unit tests for Qingping Air Monitor 2 alarm helpers."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def _load_cgs2():
    module_path = (
        Path(__file__).parents[2]
        / "custom_components"
        / "qingping_air_monitor_2"
        / "cgs2.py"
    )
    spec = importlib.util.spec_from_file_location("qingping_cgs2", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_supported_model_and_properties_are_explicit():
    cgs2 = _load_cgs2()

    assert cgs2.CGS2_MODEL == "cgllc.airm.cgs2"
    assert cgs2.CGS2_SENSOR_PROPS == {
        (3, 1),
        (3, 4),
        (3, 5),
        (3, 7),
        (3, 8),
        (3, 9),
        (10, 2),
        (11, 1),
    }


def test_parse_alarm_list_exposes_all_fields():
    cgs2 = _load_cgs2()
    alarms = cgs2.parse_cgs2_alarms(
        "3,73000,,31,fdc366a5,;"
        "4,81000,1,31,6e70b659,;"
        "8,84000,1,31,ba2c2c8c,1;"
    )

    assert len(alarms) == 3
    assert alarms[0].time == "07:30"
    assert alarms[0].enabled is False
    assert alarms[0].weekdays == "Monday,Tuesday,Wednesday,Thursday,Friday"
    assert alarms[0].weekday_keys == ["mon", "tue", "wed", "thu", "fri"]
    assert alarms[0].field_value("tone") == "Beep"
    assert alarms[1].field_value("tone") == "Lively Piano"
    assert alarms[2].snooze is True


def test_alarm_display_name_uses_current_position_instead_of_firmware_id():
    cgs2 = _load_cgs2()
    raw = (
        "7,73000,1,31,fdc366a5,;"
        "3,81000,1,31,6e70b659,;"
    )

    assert cgs2.cgs2_alarm_display_name(
        raw, "7", "enabled"
    ) == "Alarm 1 (07:30) Enabled"
    assert cgs2.cgs2_alarm_display_name(
        raw, "3", "tone"
    ) == "Alarm 2 (08:10) Tone"
    assert cgs2.cgs2_alarm_display_name(
        raw, "3", "tone", "ko-KR"
    ) == "알람 2 (08:10) 알람음"
    assert cgs2.cgs2_alarm_display_name(
        raw, "missing", "time"
    ) is None

    alarm = cgs2.parse_cgs2_alarms(raw)[0]
    assert cgs2.cgs2_alarm_choice_label(
        alarm, 1, "ko"
    ) == "알람 1 · 07:30 · 월요일,화요일,수요일,목요일,금요일 · 켜짐"


def test_alarm_round_trip_preserves_wire_format():
    cgs2 = _load_cgs2()
    raw = (
        "3,73000,,31,fdc366a5,;"
        "8,84000,1,31,ba2c2c8c,1;"
    )

    assert cgs2.format_cgs2_alarms(cgs2.parse_cgs2_alarms(raw)) == raw


def test_json_alarm_protocol_is_parsed_and_preserved():
    cgs2 = _load_cgs2()
    raw = json.dumps({
        "protocol": 1,
        "alarms": [{
            "local_id": 7,
            "hhmmss": 73000,
            "enabled": 1,
            "repeat": "1,3,5",
            "ringtone": "fdc366a5",
            "delayable": 0,
            "future_field": "preserve-me",
        }],
    })

    alarms = cgs2.parse_cgs2_alarms(raw, strict=True)

    assert len(alarms) == 1
    assert alarms[0].alarm_id == "7"
    assert alarms[0].time == "07:30"
    assert alarms[0].weekdays_raw == "21"
    alarms[0].enabled_raw = ""
    formatted = json.loads(
        cgs2.format_cgs2_alarms(alarms, source_value=raw)
    )
    assert formatted["protocol"] == 1
    assert formatted["alarms"][0] == {
        "future_field": "preserve-me",
        "enabled": 0,
        "hhmmss": 73000,
        "delayable": 0,
        "repeat": "1,3,5",
        "local_id": 7,
        "ringtone": "fdc366a5",
    }


def test_strict_alarm_parsing_refuses_data_loss():
    cgs2 = _load_cgs2()
    raw = "1,73000,1,31,fdc366a5,,future;BROKEN;"

    assert cgs2.parse_cgs2_alarms(raw)[0].extra_fields == ("future",)
    with pytest.raises(ValueError, match="invalid alarm entry"):
        cgs2.parse_cgs2_alarms(raw, strict=True)

    for invalid in (
        "1,250000,1,31,fdc366a5,;",
        "1,73000,2,31,fdc366a5,;",
        "1,73000,1,255,fdc366a5,;",
        "1,73000,1,31,fdc366a5,2;",
    ):
        with pytest.raises(ValueError, match="invalid alarm entry"):
            cgs2.parse_cgs2_alarms(invalid, strict=True)

    with pytest.raises(ValueError, match="duplicate IDs"):
        cgs2.parse_cgs2_alarms(
            "1,70000,1,31,fdc366a5,;1,80000,1,31,fdc366a5,;",
            strict=True,
        )


@pytest.mark.parametrize("local_id", [None, True, -1, "not-an-id"])
def test_json_alarm_requires_a_valid_local_id(local_id):
    """A malformed identity must never be rewritten as alarm zero."""
    cgs2 = _load_cgs2()
    alarm = {
        "hhmmss": 73000,
        "enabled": 1,
        "repeat": "1,2,3,4,5",
        "ringtone": "fdc366a5",
        "delayable": 0,
    }
    if local_id is not None:
        alarm["local_id"] = local_id
    raw = json.dumps({"alarms": [alarm]})

    assert cgs2.parse_cgs2_alarms(raw) == []
    with pytest.raises(ValueError, match="invalid JSON alarm entry"):
        cgs2.parse_cgs2_alarms(raw, strict=True)


def test_strict_json_alarm_rejects_non_roundtrippable_repeat_boolean():
    """Python bool is an int subclass but is not a valid weekday mask."""
    cgs2 = _load_cgs2()
    raw = json.dumps({"alarms": [{
        "local_id": 1,
        "hhmmss": 73000,
        "enabled": 1,
        "repeat": True,
        "ringtone": "fdc366a5",
        "delayable": 0,
    }]})

    assert cgs2.parse_cgs2_alarms(raw) == []
    with pytest.raises(ValueError, match="invalid JSON alarm entry"):
        cgs2.parse_cgs2_alarms(raw, strict=True)


def test_official_ringtone_names_map_to_wire_hashes():
    cgs2 = _load_cgs2()

    assert cgs2.CGS2_TONE_NAMES == {
        "1d019fd6": "Exotic Guitar",
        "6e70b659": "Lively Piano",
        "8f004886": "Story Piano",
        "fdc366a5": "Beep",
        "ea2d4c02": "Cuckoo",
        "0961bb77": "Digital Ringtone",
        "ba2c2c8c": "Digital Ringtone 2",
        "791bacb3": "Telephone Ringtone",
    }
    assert cgs2.CGS2_TONE_VALUES["beep"] == "fdc366a5"


def test_build_alarm_uses_first_available_id_and_normalizes_inputs():
    cgs2 = _load_cgs2()
    alarms = cgs2.parse_cgs2_alarms(
        "1,74000,,31,ea2d4c02,;3,80000,1,31,fdc366a5,;"
    )

    alarm = cgs2.build_cgs2_alarm(
        alarms=alarms,
        time="08:10:00",
        weekdays=["monday", "wed", "friday"],
        tone="6e70b659",
        enabled=True,
        snooze=False,
    )

    assert alarm.alarm_id == "2"
    assert alarm.time_raw == "81000"
    assert alarm.weekdays_raw == "21"
    assert alarm.dump() == "2,81000,1,21,6e70b659,"


def test_build_alarm_enforces_device_limit():
    cgs2 = _load_cgs2()
    alarms = [
        cgs2.Cgs2Alarm(str(index), "70000", "1", "31", "fdc366a5", "")
        for index in range(1, 101)
    ]

    with pytest.raises(ValueError, match="maximum of 100"):
        cgs2.build_cgs2_alarm(
            alarms, "08:00", ["mon"], "fdc366a5", True, False
        )


def test_remove_alarm_by_id_or_time():
    cgs2 = _load_cgs2()
    alarms = cgs2.parse_cgs2_alarms(
        "1,74000,,31,ea2d4c02,;2,81000,1,31,6e70b659,;"
    )

    assert [item.alarm_id for item in cgs2.remove_cgs2_alarm(
        alarms, alarm_id="1"
    )] == ["2"]
    assert [item.alarm_id for item in cgs2.remove_cgs2_alarm(
        alarms, time="08:10"
    )] == ["1"]


def test_reorder_alarm_moves_it_to_one_based_position():
    cgs2 = _load_cgs2()
    alarms = cgs2.parse_cgs2_alarms(
        "1,70000,1,31,fdc366a5,;"
        "2,80000,1,31,fdc366a5,;"
        "3,90000,1,31,fdc366a5,;"
    )

    reordered = cgs2.reorder_cgs2_alarm(alarms, alarm_id="3", position="1")

    assert [alarm.alarm_id for alarm in reordered] == ["3", "1", "2"]
    assert [alarm.alarm_id for alarm in alarms] == ["1", "2", "3"]


@pytest.mark.parametrize(
    ("alarm_id", "position"),
    [("missing", "1"), ("1", "0"), ("1", "4"), ("1", "invalid")],
)
def test_invalid_alarm_reorder_is_rejected(alarm_id, position):
    cgs2 = _load_cgs2()
    alarms = cgs2.parse_cgs2_alarms(
        "1,70000,1,31,fdc366a5,;2,80000,1,31,fdc366a5,;"
    )

    with pytest.raises(ValueError):
        cgs2.reorder_cgs2_alarm(alarms, alarm_id, position)


@pytest.mark.parametrize("value", [None, 123, "", "invalid"])
def test_invalid_alarm_list_values_are_safe(value):
    cgs2 = _load_cgs2()

    assert cgs2.parse_cgs2_alarms(value) == []


@pytest.mark.parametrize(
    "value",
    ["24:00", "08:60", "08:10:60", "invalid", "invalid:time", "246000"],
)
def test_invalid_alarm_times_are_rejected(value):
    cgs2 = _load_cgs2()

    with pytest.raises(ValueError):
        cgs2.cgs2_time_to_raw(value)


def test_raw_alarm_time_is_validated_and_normalized():
    cgs2 = _load_cgs2()

    assert cgs2.cgs2_time_to_raw(81000) == "81000"
    assert cgs2.cgs2_time_to_raw("08:10:30") == "81030"


@pytest.mark.parametrize("value", [128, "255", "monday,noday"])
def test_invalid_alarm_weekdays_are_rejected(value):
    cgs2 = _load_cgs2()

    with pytest.raises(ValueError):
        cgs2.cgs2_weekdays_to_raw(value)
