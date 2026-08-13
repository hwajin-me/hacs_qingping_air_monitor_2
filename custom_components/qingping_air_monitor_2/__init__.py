"""Qingping Air Monitor 2 local-only integration."""

from __future__ import annotations

from typing import Any, Optional
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers import entity_registry as er
from miio.exceptions import DeviceException

from .cgs2 import (
    CGS2_TONE_VALUES,
    Cgs2Alarm,
    build_cgs2_alarm,
    cgs2_time_to_raw,
    cgs2_weekdays_to_raw,
)
from .const import (
    ATTR_ALARM_ID,
    ATTR_ENABLED,
    ATTR_HOST,
    ATTR_SNOOZE,
    ATTR_TIME,
    ATTR_TONE,
    ATTR_WEEKDAYS,
    CONF_PULL_INTERVAL,
    DOMAIN,
    PLATFORMS,
    SERVICE_ADD_ALARM,
    SERVICE_UPDATE_ALARM,
)
from .coordinator import QingpingCoordinator
from .local_client import QingpingLocalClient

_LOGGER = logging.getLogger(__name__)

WEEKDAYS_SERVICE_VALUE = vol.Any(cv.string, [cv.string])

ALARM_ADD_SCHEMA = vol.Schema({
    vol.Optional(ATTR_HOST): cv.string,
    vol.Required(ATTR_TIME): cv.string,
    vol.Optional(
        ATTR_WEEKDAYS, default="mon,tue,wed,thu,fri"
    ): WEEKDAYS_SERVICE_VALUE,
    vol.Optional(ATTR_TONE, default="beep"): cv.string,
    vol.Optional(ATTR_ENABLED, default=True): cv.boolean,
    vol.Optional(ATTR_SNOOZE, default=False): cv.boolean,
})

ALARM_UPDATE_SCHEMA = vol.Schema({
    vol.Optional(ATTR_HOST): cv.string,
    vol.Optional(ATTR_ALARM_ID): cv.string,
    vol.Optional(ATTR_TIME): cv.string,
    vol.Optional(ATTR_WEEKDAYS): WEEKDAYS_SERVICE_VALUE,
    vol.Optional(ATTR_TONE): cv.string,
    vol.Optional(ATTR_ENABLED): cv.boolean,
    vol.Optional(ATTR_SNOOZE): cv.boolean,
})


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register alarm services."""
    hass.data.setdefault(DOMAIN, {})

    async def add_alarm(call: ServiceCall) -> None:
        await _async_handle_alarm_service(hass, call.data, "add")

    async def update_alarm(call: ServiceCall) -> None:
        await _async_handle_alarm_service(hass, call.data, "update")

    if not hass.services.has_service(DOMAIN, SERVICE_ADD_ALARM):
        hass.services.async_register(
            DOMAIN, SERVICE_ADD_ALARM, add_alarm, schema=ALARM_ADD_SCHEMA)
    if not hass.services.has_service(DOMAIN, SERVICE_UPDATE_ALARM):
        hass.services.async_register(
            DOMAIN, SERVICE_UPDATE_ALARM, update_alarm,
            schema=ALARM_UPDATE_SCHEMA)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry
) -> bool:
    """Set up one monitor using only its local IP and token."""
    config = {**entry.data, **entry.options}
    if CONF_HOST not in config or CONF_TOKEN not in config:
        raise ConfigEntryAuthFailed(
            "Local IP address and token are required after migration"
        )
    client = QingpingLocalClient(
        hass=hass,
        host=config[CONF_HOST],
        token=config[CONF_TOKEN],
    )
    try:
        device_info = await client.async_info()
    except DeviceException as err:
        raise ConfigEntryNotReady(
            f"Unable to connect locally to {config[CONF_HOST]}: {err}"
        ) from err

    coordinator = QingpingCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        device_info=device_info,
    )
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    entity_registry = er.async_get(hass)
    if not device_info.mac_address:
        # Before the entry-id fallback was introduced, MAC-less devices used
        # unique IDs beginning with an underscore. Migrate them in place so
        # existing entity IDs and recorder history are retained.
        for registry_entry in er.async_entries_for_config_entry(
            entity_registry, entry.entry_id
        ):
            if not registry_entry.unique_id.startswith("_"):
                continue
            new_unique_id = f"{coordinator.device_unique_id}{registry_entry.unique_id}"
            if entity_registry.async_get_entity_id(
                registry_entry.domain, DOMAIN, new_unique_id
            ) is None:
                entity_registry.async_update_entity(
                    registry_entry.entity_id, new_unique_id=new_unique_id
                )
    for registry_entry in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        if (
            registry_entry.domain in {"button", "sensor"}
            and registry_entry.unique_id.endswith("_delete")
        ):
            entity_registry.async_remove(registry_entry.entity_id)

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_migrate_entry(
    hass: HomeAssistant, entry: ConfigEntry
) -> bool:
    """Move legacy cloud entries to the local credential reauth flow."""
    if entry.version == 1:
        hass.config_entries.async_update_entry(
            entry, version=2, minor_version=1
        )
        _LOGGER.info(
            "Migrated legacy entry %s; local credentials are now required",
            entry.entry_id,
        )
        return True
    if entry.version == 2 and entry.minor_version < 1:
        # Connection options used to shadow entry.data. That meant a later
        # rediscovery could update the host in data while setup kept using an
        # older host/token from options. Keep exactly one source of truth.
        connection_keys = {CONF_HOST, CONF_TOKEN, CONF_PULL_INTERVAL}
        data = {
            **entry.data,
            **{
                key: value
                for key, value in entry.options.items()
                if key in connection_keys
            },
        }
        options = {
            key: value
            for key, value in entry.options.items()
            if key not in connection_keys
        }
        hass.config_entries.async_update_entry(
            entry,
            data=data,
            options=options,
            version=2,
            minor_version=1,
        )
        _LOGGER.info(
            "Consolidated local connection settings for %s", entry.entry_id
        )
        return True
    return entry.version == 2


async def async_unload_entry(
    hass: HomeAssistant, entry: ConfigEntry
) -> bool:
    """Unload a local monitor."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def _async_reload_entry(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def get_coordinator(
    hass: HomeAssistant, entry_id: str
) -> QingpingCoordinator:
    """Return a coordinator for platform setup."""
    return hass.data[DOMAIN][entry_id]


def _find_coordinator(
    hass: HomeAssistant, host: Optional[str]
) -> QingpingCoordinator:
    coordinators = [
        item for item in hass.data.get(DOMAIN, {}).values()
        if isinstance(item, QingpingCoordinator)
        and (host is None or item.client.host == host)
    ]
    if not coordinators:
        raise HomeAssistantError("Qingping Air Monitor 2 not found")
    if len(coordinators) > 1:
        raise HomeAssistantError(
            "host does not identify exactly one configured monitor")
    return coordinators[0]


async def _async_handle_alarm_service(
    hass: HomeAssistant, data: dict[str, Any], action: str
) -> None:
    coordinator = _find_coordinator(hass, data.get(ATTR_HOST))

    def update(alarms: list[Cgs2Alarm]) -> list[Cgs2Alarm]:
        if action == "add":
            tone = data.get(ATTR_TONE)
            if tone:
                tone = CGS2_TONE_VALUES.get(tone.lower(), tone)
            alarms.append(build_cgs2_alarm(
                alarms=alarms,
                time=data[ATTR_TIME],
                weekdays=data[ATTR_WEEKDAYS],
                tone=tone,
                enabled=data[ATTR_ENABLED],
                snooze=data[ATTR_SNOOZE],
            ))
            return alarms
        return _update_alarm(alarms, data)

    await coordinator.async_update_alarms(update)


def _update_alarm(
    alarms: list[Cgs2Alarm], data: dict[str, Any]
) -> list[Cgs2Alarm]:
    if data.get(ATTR_ALARM_ID) is None and data.get(ATTR_TIME) is None:
        raise HomeAssistantError("alarm_id or time is required")
    alarm_id = data.get(ATTR_ALARM_ID)
    editable_fields = {
        ATTR_TIME,
        ATTR_WEEKDAYS,
        ATTR_TONE,
        ATTR_ENABLED,
        ATTR_SNOOZE,
    }
    if alarm_id is not None and not editable_fields.intersection(data):
        raise HomeAssistantError("at least one alarm field is required")
    if alarm_id is None and not (
        editable_fields - {ATTR_TIME}
    ).intersection(data):
        raise HomeAssistantError(
            "at least one alarm field besides the matching time is required"
        )
    match_time = None
    if alarm_id is None and data.get(ATTR_TIME) is not None:
        match_time = cgs2_time_to_raw(data[ATTR_TIME])
    if alarm_id is not None:
        matches = [
            alarm for alarm in alarms
            if alarm.alarm_id == str(alarm_id)
        ]
    else:
        matches = []
        for alarm in alarms:
            try:
                alarm_time = cgs2_time_to_raw(alarm.time_raw)
            except ValueError:
                continue
            if match_time is not None and alarm_time == match_time:
                matches.append(alarm)
        if len(matches) > 1:
            raise HomeAssistantError(
                "Multiple alarms have this time; alarm_id is required"
            )
    if not matches:
        raise HomeAssistantError("alarm not found")

    alarm = matches[0]
    if ATTR_TIME in data:
        alarm.time_raw = cgs2_time_to_raw(data[ATTR_TIME])
    if ATTR_WEEKDAYS in data:
        alarm.weekdays_raw = cgs2_weekdays_to_raw(data[ATTR_WEEKDAYS])
    if ATTR_TONE in data:
        tone = data[ATTR_TONE]
        alarm.tone = CGS2_TONE_VALUES.get(tone.lower(), tone)
    if ATTR_ENABLED in data:
        alarm.enabled_raw = "1" if data[ATTR_ENABLED] else ""
    if ATTR_SNOOZE in data:
        alarm.snooze_raw = "1" if data[ATTR_SNOOZE] else ""
    return alarms
