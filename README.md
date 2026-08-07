# Qingping Air Monitor 2 for Home Assistant

Local-only HACS integration for Qingping Air Monitor 2
(`cgllc.airm.cgs2`).

## Configuration

Add **Qingping Air Monitor 2** from Home Assistant integrations and enter:

- Name
- Local IP address
- 32-character miIO token
- Pull interval in seconds (minimum 10, default 30)

The integration validates `miIO.info` before saving and rejects every model
except `cgllc.airm.cgs2`.

All reads and writes are sent directly to UDP port `54321` on the configured
device. Xiaomi account login, OAuth, MQTT, central gateway, and Cloud fallback
are not implemented or used. Home Assistant must be able to receive UDP replies
from the monitor; routed VLANs may require firewall or NAT configuration.

## Sensors

- Humidity
- Temperature
- CO2
- eTVOC
- Sound noise decibel
- PM2.5
- PM10
- Three derived sensors per alarm: time, tone, weekdays
- Two locally controlled switches per alarm: enabled and snooze

Weekdays are displayed as full English names, for example
`Monday,Tuesday,Wednesday,Thursday,Friday`.

## Alarm Management

Use **Configure → Manage alarms** on the integration entry, or call:

- `qingping_air_monitor_2.add_alarm`
- `qingping_air_monitor_2.update_alarm`
- `qingping_air_monitor_2.delete_alarm`

When multiple monitors are configured, provide `host` to target one local IP.

```yaml
action: qingping_air_monitor_2.add_alarm
data:
  host: 192.168.1.50
  time: "08:10"
  weekdays: "mon,tue,wed,thu,fri"
  tone: beep
  enabled: true
  snooze: false
```

The local host/token flow follows the same approach documented by
[Xiaomi Miot for Home Assistant](https://github.com/al-one/hass-xiaomi-miot).

## Docker Integration Test

Run Home Assistant Container and the integration checks on port `8125`:

```sh
tests/docker/run_integration_test.sh
```

See [`tests/docker/README.md`](tests/docker/README.md) for logs, cleanup, and
custom port instructions.
