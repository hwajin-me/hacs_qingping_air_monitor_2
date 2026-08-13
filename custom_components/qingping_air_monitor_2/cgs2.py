# -*- coding: utf-8 -*-
"""Qingping Air Monitor 2 helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

CGS2_MODEL: str = 'cgllc.airm.cgs2'

CGS2_PROP_RELATIVE_HUMIDITY: tuple[int, int] = (3, 1)
CGS2_PROP_PM25: tuple[int, int] = (3, 4)
CGS2_PROP_PM10: tuple[int, int] = (3, 5)
CGS2_PROP_TEMPERATURE: tuple[int, int] = (3, 7)
CGS2_PROP_CO2: tuple[int, int] = (3, 8)
CGS2_PROP_ETVOC: tuple[int, int] = (3, 9)
CGS2_PROP_NOISE_DECIBEL: tuple[int, int] = (10, 2)
CGS2_PROP_ALARMS: tuple[int, int] = (11, 1)

CGS2_SENSOR_PROPS: set[tuple[int, int]] = {
    CGS2_PROP_RELATIVE_HUMIDITY,
    CGS2_PROP_PM25,
    CGS2_PROP_PM10,
    CGS2_PROP_TEMPERATURE,
    CGS2_PROP_CO2,
    CGS2_PROP_ETVOC,
    CGS2_PROP_NOISE_DECIBEL,
    CGS2_PROP_ALARMS,
}

CGS2_ALARM_SENSOR_FIELDS: tuple[str, ...] = (
    'weekdays',
)

CGS2_ALARM_SWITCH_FIELDS: tuple[str, ...] = (
    'enabled',
    'snooze',
)

CGS2_TONE_NAMES: dict[str, str] = {
    '1d019fd6': 'Exotic Guitar',
    '6e70b659': 'Lively Piano',
    '8f004886': 'Story Piano',
    'fdc366a5': 'Beep',
    'ea2d4c02': 'Cuckoo',
    '0961bb77': 'Digital Ringtone',
    'ba2c2c8c': 'Digital Ringtone 2',
    '791bacb3': 'Telephone Ringtone',
}

CGS2_TONE_VALUES: dict[str, str] = {
    name.lower(): value
    for value, name in CGS2_TONE_NAMES.items()
}

CGS2_WEEKDAYS: tuple[tuple[int, str], ...] = (
    (1, 'mon'),
    (2, 'tue'),
    (4, 'wed'),
    (8, 'thu'),
    (16, 'fri'),
    (32, 'sat'),
    (64, 'sun'),
)

CGS2_WEEKDAY_ALIASES: dict[str, str] = {
    'monday': 'mon',
    'tuesday': 'tue',
    'wednesday': 'wed',
    'thursday': 'thu',
    'friday': 'fri',
    'saturday': 'sat',
    'sunday': 'sun',
}

CGS2_WEEKDAY_NAMES: dict[str, str] = {
    'mon': 'Monday',
    'tue': 'Tuesday',
    'wed': 'Wednesday',
    'thu': 'Thursday',
    'fri': 'Friday',
    'sat': 'Saturday',
    'sun': 'Sunday',
}


@dataclass
class Cgs2Alarm:
    """Parsed cgllc.airm.cgs2 alarm entry."""

    alarm_id: str
    time_raw: str
    enabled_raw: str
    weekdays_raw: str
    tone: str
    snooze_raw: str

    @property
    def time(self) -> str:
        value = self.time_raw.strip()
        if not value:
            return ''
        try:
            time_int = int(value)
        except ValueError:
            return value
        hour = time_int // 10000
        minute = (time_int % 10000) // 100
        return f'{hour:02d}:{minute:02d}'

    @property
    def enabled(self) -> bool:
        return _raw_bool(self.enabled_raw)

    @property
    def snooze(self) -> bool:
        return _raw_bool(self.snooze_raw)

    @property
    def weekdays(self) -> str:
        try:
            mask = int(self.weekdays_raw or '0')
        except ValueError:
            return self.weekdays_raw
        return ','.join(
            CGS2_WEEKDAY_NAMES[day]
            for bit, day in CGS2_WEEKDAYS
            if mask & bit
        )

    @property
    def weekday_keys(self) -> list[str]:
        """Return selector-compatible weekday keys."""
        try:
            mask = int(self.weekdays_raw or '0')
        except ValueError:
            return []
        return [day for bit, day in CGS2_WEEKDAYS if mask & bit]

    def field_value(self, field: str) -> Any:
        if field == 'enabled':
            return self.enabled
        if field == 'snooze':
            return self.snooze
        if field == 'time':
            return self.time
        if field == 'tone':
            return CGS2_TONE_NAMES.get(self.tone, self.tone)
        if field == 'weekdays':
            return self.weekdays
        return None

    def dump(self) -> str:
        return ','.join([
            self.alarm_id,
            self.time_raw,
            '1' if self.enabled else '',
            self.weekdays_raw,
            self.tone,
            '1' if self.snooze else '',
        ])


def is_cgs2_model(model: Optional[str]) -> bool:
    """Return true for supported Qingping Air Monitor 2 model."""
    return model == CGS2_MODEL


def is_cgs2_sensor_property(siid: int, piid: int) -> bool:
    """Return true for properties exposed by this focused component."""
    return (siid, piid) in CGS2_SENSOR_PROPS


def parse_cgs2_alarms(value: Any) -> list[Cgs2Alarm]:
    """Parse the cgllc.airm.cgs2 alarm-list property."""
    if not isinstance(value, str) or not value:
        return []
    alarms: list[Cgs2Alarm] = []
    for raw_item in value.split(';'):
        item = raw_item.strip()
        if not item:
            continue
        fields = item.split(',')
        if (
            len(fields) < 5
            or not fields[0].isdigit()
            or not fields[1].isdigit()
            or not fields[3].isdigit()
            or not fields[4]
        ):
            continue
        fields.extend([''] * (6 - len(fields)))
        alarms.append(Cgs2Alarm(
            alarm_id=fields[0],
            time_raw=fields[1],
            enabled_raw=fields[2],
            weekdays_raw=fields[3],
            tone=fields[4],
            snooze_raw=fields[5],
        ))
    return alarms


def format_cgs2_alarms(alarms: list[Cgs2Alarm]) -> str:
    """Format alarm entries for the cgllc.airm.cgs2 alarms property."""
    return ''.join(f'{alarm.dump()};' for alarm in alarms)


def cgs2_time_to_raw(value: Any) -> str:
    """Convert HH:MM or MIoT HHMMSS alarm time into raw string."""
    text = str(value).strip()
    if ':' in text:
        parts = text.split(':')
        if len(parts) not in (2, 3) or not all(parts):
            raise ValueError(f'invalid alarm time: {value}')
        try:
            hour, minute = (int(part) for part in parts[:2])
            second = int(parts[2]) if len(parts) == 3 else 0
        except ValueError as err:
            raise ValueError(f'invalid alarm time: {value}') from err
    else:
        if not text.isdigit():
            raise ValueError(f'invalid alarm time: {value}')
        raw_value = int(text)
        hour = raw_value // 10000
        minute = (raw_value % 10000) // 100
        second = raw_value % 100
    if (
        not 0 <= hour <= 23
        or not 0 <= minute <= 59
        or not 0 <= second <= 59
    ):
        raise ValueError(f'invalid alarm time: {value}')
    return str(hour * 10000 + minute * 100 + second)


def cgs2_weekdays_to_raw(value: Any) -> str:
    """Convert weekday list/string or bitmask into raw bitmask string."""
    mask: int | None = None
    if isinstance(value, int):
        mask = value
    elif isinstance(value, list):
        days = value
    else:
        text = str(value).strip()
        if text.isdigit():
            mask = int(text)
        else:
            days = [item.strip() for item in text.split(',') if item.strip()]
    if mask is not None:
        if not 0 <= mask <= 127:
            raise ValueError(f'invalid weekday mask: {value}')
        return str(mask)
    day_set = {
        CGS2_WEEKDAY_ALIASES.get(
            str(day).strip().lower(), str(day).strip().lower()
        )
        for day in days
    }
    valid_days = {day for _, day in CGS2_WEEKDAYS}
    unknown_days = day_set - valid_days
    if unknown_days:
        raise ValueError(
            f"invalid weekdays: {', '.join(sorted(unknown_days))}")
    mask = 0
    for bit, day in CGS2_WEEKDAYS:
        if day in day_set:
            mask |= bit
    return str(mask)


def build_cgs2_alarm(
    alarms: list[Cgs2Alarm],
    time: Any,
    weekdays: Any,
    tone: Optional[str],
    enabled: bool,
    snooze: bool,
) -> Cgs2Alarm:
    """Build a new alarm entry."""
    used_ids = {
        int(alarm.alarm_id)
        for alarm in alarms
        if alarm.alarm_id.isdigit()
    }
    alarm_id = 1
    while alarm_id in used_ids:
        alarm_id += 1
    return Cgs2Alarm(
        alarm_id=str(alarm_id),
        time_raw=cgs2_time_to_raw(time),
        enabled_raw='1' if enabled else '',
        weekdays_raw=cgs2_weekdays_to_raw(weekdays),
        tone=tone or (alarms[0].tone if alarms else 'fdc366a5'),
        snooze_raw='1' if snooze else '',
    )


def remove_cgs2_alarm(
    alarms: list[Cgs2Alarm],
    alarm_id: Optional[Any] = None,
    time: Optional[Any] = None,
) -> list[Cgs2Alarm]:
    """Remove an alarm by id or time."""
    alarm_id_text = str(alarm_id) if alarm_id is not None else None
    time_raw = cgs2_time_to_raw(time) if time is not None else None
    return [
        alarm for alarm in alarms
        if (
            (alarm_id_text is None or alarm.alarm_id != alarm_id_text)
            and (time_raw is None or alarm.time_raw != time_raw)
        )
    ]


def reorder_cgs2_alarm(
    alarms: list[Cgs2Alarm], alarm_id: Any, position: Any
) -> list[Cgs2Alarm]:
    """Move one alarm to a one-based position while preserving the others."""
    alarm_id_text = str(alarm_id)
    try:
        destination = int(position) - 1
    except (TypeError, ValueError) as err:
        raise ValueError(f'invalid alarm position: {position}') from err
    if not 0 <= destination < len(alarms):
        raise ValueError(f'invalid alarm position: {position}')

    reordered = list(alarms)
    for current, alarm in enumerate(reordered):
        if alarm.alarm_id != alarm_id_text:
            continue
        reordered.insert(destination, reordered.pop(current))
        return reordered
    raise ValueError(f'alarm not found: {alarm_id}')


def _raw_bool(value: Any) -> bool:
    return value in (True, 1, '1', 'true', 'True', 'on', 'On')
