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

Alarm forms use Home Assistant native controls: a time picker, multi-select
weekday dropdown, ringtone dropdown, and boolean toggles. English and Korean
flow translations are included.

Restarting Home Assistant does not copy a changed source checkout into its
configuration directory. After a manual update, install the component first:

```sh
./install.sh /path/to/home-assistant-config
```

Then restart Home Assistant and confirm that the integration page reports
version `0.1.13` or newer. HACS users should download the updated integration
before restarting.

All reads and writes are sent directly to UDP port `54321` on the configured
device. Xiaomi account login, OAuth, MQTT, central gateway, and Cloud fallback
are not implemented or used. Home Assistant must be able to receive UDP replies
from the monitor; routed VLANs may require firewall or NAT configuration.

## Sensors

- Humidity
- Temperature
- CO2
- eTVOC index
- Sound noise decibel
- PM2.5
- PM10
- One weekday sensor per alarm
- Two locally controlled switches per alarm: enabled and snooze
- One editable `time` entity per alarm
- One editable ringtone `select` per alarm

Weekdays are displayed as full English names, for example
`Monday,Tuesday,Wednesday,Thursday,Friday`.
Alarm switch names include their current time, for example
`Alarm 1 (08:10) Enabled`.
The alarm number is the current visible list position, not the firmware's
internal alarm ID, and labels are updated after a time edit or reorder.

The ringtone selector provides Exotic Guitar, Lively Piano, Story Piano, Beep,
Cuckoo, Digital Ringtone, Digital Ringtone 2, and Telephone Ringtone. Ringtone
preview is not exposed because the device's local MIoT specification has no
playback action; the Mi Home plugin previews remote audio on the phone instead.

The device reports eTVOC as a unitless VOC index. It is intentionally not
labelled as µg/m³ because the monitor's configured display unit is a separate
MIoT property and requires a nonlinear conversion.

## Alarm Management

Use **Configure → Manage alarms** on the integration entry to add, update,
reorder, or delete alarms. Alarm deletion is available only in this config
flow and is not exposed as an entity or service.

Both alarm wire formats used by device firmware (CSV and JSON) are supported.
The integration preserves the format and unknown fields returned by the device
when changing an alarm.

Adding and updating are also available as services:

- `qingping_air_monitor_2.add_alarm`
- `qingping_air_monitor_2.update_alarm`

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
