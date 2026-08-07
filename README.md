# Qingping Air Monitor 2 for Home Assistant

HACS custom component for Qingping Air Monitor 2 (`cgllc.airm.cgs2`).

This component uses Xiaomi's MIoT communication layer, but it is intentionally scoped to one device model and one Home Assistant platform: `sensor`.

## Supported Device

- Manufacturer: Qingping
- Model name: Qingping Air Monitor 2
- MIoT model: `cgllc.airm.cgs2`
- Product page: https://home.miot-spec.com/p/cgllc.airm.cgs2
- Home Assistant Qingping reference: https://www.home-assistant.io/integrations/qingping

## Exposed Sensors

- Humidity
- Temperature
- CO2
- eTVOC
- Sound Noise Decibel
- PM 2.5
- PM 10
- Alarm Clock Alarm List as derived alarm sensors

Alarm list entries are split into five sensors per alarm:

- `enabled`
- `snooze`
- `time`
- `tone`
- `weekdays`

## Local First

Property reads, writes, and actions use the local central hub or LAN route first when available. Cloud is used only as a fallback.

## Alarm Services

Use Home Assistant services under `qingping_air_monitor_2`:

- `add_alarm`
- `delete_alarm`
- `update_alarm`

Example:

```yaml
service: qingping_air_monitor_2.add_alarm
data:
  time: "08:10"
  weekdays: "mon,tue,wed,thu,fri"
  tone: "beep"
  enabled: true
  snooze: false
```

When multiple monitors are configured, include the MIoT `did` field.
