"""Constants for Qingping Air Monitor 2."""

from homeassistant.const import Platform

DOMAIN = "qingping_air_monitor_2"
NAME = "Qingping Air Monitor 2"
MODEL = "cgllc.airm.cgs2"
MANUFACTURER = "Qingping"

PLATFORMS = [
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

CONF_PULL_INTERVAL = "pull_interval"
DEFAULT_PULL_INTERVAL = 30
MIN_PULL_INTERVAL = 10

SERVICE_ADD_ALARM = "add_alarm"
SERVICE_UPDATE_ALARM = "update_alarm"
STEP_DELETE_ALARM = "delete_alarm"
STEP_REORDER_ALARM = "reorder_alarm"

ATTR_POSITION = "position"

ATTR_HOST = "host"
ATTR_ALARM_ID = "alarm_id"
ATTR_TIME = "time"
ATTR_WEEKDAYS = "weekdays"
ATTR_TONE = "tone"
ATTR_ENABLED = "enabled"
ATTR_SNOOZE = "snooze"
