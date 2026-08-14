"""Local-only config flow for Qingping Air Monitor 2."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers import selector
from miio.exceptions import DeviceException

from . import get_coordinator
from .cgs2 import (
    CGS2_PROP_ALARMS,
    CGS2_TONE_NAMES,
    CGS2_WEEKDAYS,
    Cgs2Alarm,
    cgs2_alarm_choice_label,
    parse_cgs2_alarms,
    remove_cgs2_alarm,
    reorder_cgs2_alarm,
)
from .const import (
    ATTR_ALARM_ID,
    ATTR_ENABLED,
    ATTR_HOST,
    ATTR_POSITION,
    ATTR_SNOOZE,
    ATTR_TIME,
    ATTR_TONE,
    ATTR_WEEKDAYS,
    CONF_PULL_INTERVAL,
    DEFAULT_PULL_INTERVAL,
    DOMAIN,
    MIN_PULL_INTERVAL,
    MODEL,
    NAME,
    SERVICE_ADD_ALARM,
    SERVICE_UPDATE_ALARM,
    STEP_DELETE_ALARM,
    STEP_REORDER_ALARM,
)
from .coordinator import normalize_mac
from .local_client import (
    QingpingDeviceInfo,
    QingpingLocalClient,
    UnsupportedDeviceError,
)

_LOGGER = logging.getLogger(__name__)

TOKEN_VALIDATOR = vol.All(
    cv.string,
    vol.Match(r"^[0-9a-fA-F]{32}$"),
)

TIME_SELECTOR = selector.TimeSelector()
WEEKDAYS_MULTI_SELECT = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=[day for _, day in CGS2_WEEKDAYS],
        multiple=True,
        mode=selector.SelectSelectorMode.DROPDOWN,
        translation_key="weekday",
    )
)
TONE_SELECT = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=list(CGS2_TONE_NAMES),
        mode=selector.SelectSelectorMode.DROPDOWN,
        translation_key="alarm_tone",
    )
)
BOOLEAN_SELECTOR = selector.BooleanSelector()
CONFIRM_DELETE = "confirm_delete"


def _tone_selector(current: str | None = None) -> selector.SelectSelector:
    """Return a tone dropdown that retains an unknown device tone."""
    if not current or current in CGS2_TONE_NAMES:
        return TONE_SELECT
    # A translation-key selector requires every option to have a translation.
    # Firmware can return a future/unknown ringtone hash, so use explicit
    # labels in that exceptional case instead of rendering a missing-key token.
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                {"value": tone, "label": label}
                for tone, label in CGS2_TONE_NAMES.items()
            ] + [{"value": current, "label": current}],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _choice_selector(choices: dict[str, str]) -> selector.SelectSelector:
    """Return a labelled native dropdown for dynamic flow choices."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                {"value": value, "label": label}
                for value, label in choices.items()
            ],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _alarm_details_schema(
    defaults: dict[str, Any], *, current_tone: str | None = None
) -> vol.Schema:
    """Build an alarm form using only frontend-native selectors."""
    return vol.Schema({
        vol.Required(
            ATTR_TIME, default=defaults.get(ATTR_TIME, "07:00:00")
        ): TIME_SELECTOR,
        vol.Required(
            ATTR_WEEKDAYS,
            default=defaults.get(
                ATTR_WEEKDAYS,
                ["mon", "tue", "wed", "thu", "fri"],
            ),
        ): WEEKDAYS_MULTI_SELECT,
        vol.Required(
            ATTR_TONE, default=defaults.get(ATTR_TONE, "fdc366a5")
        ): _tone_selector(current_tone),
        vol.Required(
            ATTR_ENABLED, default=defaults.get(ATTR_ENABLED, True)
        ): BOOLEAN_SELECTOR,
        vol.Required(
            ATTR_SNOOZE, default=defaults.get(ATTR_SNOOZE, False)
        ): BOOLEAN_SELECTOR,
    })


def _connection_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required(
            CONF_NAME, default=defaults.get(CONF_NAME, NAME)
        ): selector.TextSelector(selector.TextSelectorConfig(
            autocomplete="off",
        )),
        vol.Required(
            CONF_HOST, default=defaults.get(CONF_HOST, "")
        ): selector.TextSelector(selector.TextSelectorConfig(
            autocomplete="off",
        )),
        vol.Required(
            CONF_TOKEN, default=defaults.get(CONF_TOKEN, "")
        ): selector.TextSelector(selector.TextSelectorConfig(
            type=selector.TextSelectorType.PASSWORD,
            autocomplete="current-password",
        )),
        vol.Required(
            CONF_PULL_INTERVAL,
            default=defaults.get(CONF_PULL_INTERVAL, DEFAULT_PULL_INTERVAL),
        ): selector.NumberSelector(selector.NumberSelectorConfig(
            min=MIN_PULL_INTERVAL,
            max=3600,
            step=1,
            mode=selector.NumberSelectorMode.BOX,
        )),
    })


def _has_valid_token(data: dict[str, Any]) -> bool:
    try:
        TOKEN_VALIDATOR(data.get(CONF_TOKEN, ""))
    except vol.Invalid:
        return False
    return True


def _normalize_connection_input(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize form text without changing selector value types."""
    normalized = dict(data)
    for key in (CONF_NAME, CONF_HOST, CONF_TOKEN):
        if key in normalized:
            normalized[key] = str(normalized[key]).strip()
    return normalized


def _connection_errors(data: dict[str, Any]) -> dict[str, str]:
    """Validate local fields before attempting network I/O."""
    errors: dict[str, str] = {}
    if not data.get(CONF_NAME):
        errors[CONF_NAME] = "invalid_name"
    if not data.get(CONF_HOST):
        errors[CONF_HOST] = "invalid_host"
    if not _has_valid_token(data):
        errors[CONF_TOKEN] = "invalid_token"
    return errors


def _updated_connection_identity(
    entry: ConfigEntry,
    info: QingpingDeviceInfo,
    host: str,
) -> tuple[str, str, bool]:
    """Return stable unique ID, stored MAC, and wrong-device status."""
    configured_mac = (
        normalize_mac(entry.unique_id)
        or normalize_mac(entry.data.get("mac_address"))
    )
    live_mac = normalize_mac(info.mac_address)
    wrong_device = bool(
        configured_mac and live_mac and configured_mac != live_mac
    )
    unique_id = live_mac or entry.unique_id or host
    stored_mac = (
        info.mac_address
        if live_mac
        else str(entry.data.get("mac_address", ""))
    )
    return unique_id, stored_mac, wrong_device


def _entry_at_host(
    hass: HomeAssistant, host: str
) -> ConfigEntry | None:
    """Return the one existing entry configured for this exact host."""
    matches = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if {**entry.data, **entry.options}.get(CONF_HOST) == host
    ]
    return matches[0] if len(matches) == 1 else None


async def _async_validate_connection(
    hass: HomeAssistant, data: dict[str, Any]
) -> QingpingDeviceInfo:
    client = QingpingLocalClient(
        hass=hass,
        host=data[CONF_HOST],
        token=data[CONF_TOKEN],
    )
    return await client.async_info()


class QingpingAirMonitor2ConfigFlow(
    config_entries.ConfigFlow, domain=DOMAIN
):
    """Configure one monitor by local IP and token."""

    VERSION = 2
    MINOR_VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ):
        """Validate local connectivity and create an entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _normalize_connection_input(user_input)
            errors = _connection_errors(user_input)
            if not errors:
                try:
                    info = await _async_validate_connection(
                        self.hass, user_input)
                except UnsupportedDeviceError:
                    errors["base"] = "unsupported_device"
                except DeviceException:
                    errors["base"] = "cannot_connect"
            if not errors:
                unique_id = normalize_mac(info.mac_address)
                if not unique_id:
                    unique_id = user_input[CONF_HOST]
                existing_entry = await self.async_set_unique_id(unique_id)
                if existing_entry is None:
                    existing_entry = _entry_at_host(
                        self.hass, user_input[CONF_HOST]
                    )
                if existing_entry is not None:
                    (
                        unique_id,
                        stored_mac,
                        wrong_device,
                    ) = _updated_connection_identity(
                        existing_entry, info, user_input[CONF_HOST]
                    )
                    if wrong_device:
                        errors["base"] = "wrong_device"
                    else:
                        was_loaded = (
                            existing_entry.state is ConfigEntryState.LOADED
                        )
                        self.hass.config_entries.async_update_entry(
                            existing_entry,
                            unique_id=unique_id,
                            title=user_input[CONF_NAME],
                            data={
                                CONF_HOST: user_input[CONF_HOST],
                                CONF_TOKEN: user_input[CONF_TOKEN],
                                CONF_PULL_INTERVAL: int(
                                    user_input[CONF_PULL_INTERVAL]
                                ),
                                "model": MODEL,
                                "mac_address": stored_mac,
                            },
                            options={},
                        )
                        if not was_loaded:
                            self.hass.config_entries.async_schedule_reload(
                                existing_entry.entry_id
                            )
                        return self.async_abort(reason="already_configured")
            if user_input is not None and not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_HOST: user_input[CONF_HOST],
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_PULL_INTERVAL:
                            int(user_input[CONF_PULL_INTERVAL]),
                        "model": MODEL,
                        "mac_address": info.mac_address,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_connection_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ):
        """Collect local credentials for a legacy or invalid entry."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ):
        """Validate and store replacement local credentials."""
        entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        if entry is None:
            return self.async_abort(reason="reauth_entry_missing")
        defaults = {
            **entry.data,
            **entry.options,
            CONF_NAME: entry.title,
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _normalize_connection_input(user_input)
            errors = _connection_errors(user_input)
            if not errors:
                try:
                    info = await _async_validate_connection(
                        self.hass, user_input
                    )
                except UnsupportedDeviceError:
                    errors["base"] = "unsupported_device"
                except DeviceException:
                    errors["base"] = "cannot_connect"
            if not errors:
                unique_id, stored_mac, wrong_device = (
                    _updated_connection_identity(
                        entry, info, user_input[CONF_HOST]
                    )
                )
                if wrong_device:
                    errors["base"] = "wrong_device"
                else:
                    was_loaded = entry.state is ConfigEntryState.LOADED
                    self.hass.config_entries.async_update_entry(
                        entry,
                        unique_id=unique_id,
                        title=user_input[CONF_NAME],
                        data={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_TOKEN: user_input[CONF_TOKEN],
                            CONF_PULL_INTERVAL: int(
                                user_input[CONF_PULL_INTERVAL]
                            ),
                            "model": MODEL,
                            "mac_address": stored_mac,
                        },
                        options={},
                    )
                    if not was_loaded:
                        self.hass.config_entries.async_schedule_reload(
                            entry.entry_id
                        )
                    return self.async_abort(reason="reauth_successful")
            defaults = user_input
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_connection_schema(defaults),
            errors=errors,
            last_step=True,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Configure local connection and manage alarms."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry
        self._alarm_to_update: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ):
        return self.async_show_menu(
            step_id="init",
            menu_options=["connection", "alarms"],
        )

    async def async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ):
        """Update IP, token, name, or pull interval."""
        defaults = {
            **self._config_entry.data,
            **self._config_entry.options,
            CONF_NAME: self._config_entry.title,
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _normalize_connection_input(user_input)
            errors = _connection_errors(user_input)
            if not errors:
                try:
                    info = await _async_validate_connection(
                        self.hass, user_input)
                except UnsupportedDeviceError:
                    errors["base"] = "unsupported_device"
                except DeviceException:
                    errors["base"] = "cannot_connect"
            if not errors:
                unique_id, stored_mac, wrong_device = (
                    _updated_connection_identity(
                        self._config_entry, info, user_input[CONF_HOST]
                    )
                )
                if wrong_device:
                    errors["base"] = "wrong_device"
                else:
                    was_loaded = (
                        self._config_entry.state is ConfigEntryState.LOADED
                    )
                    self.hass.config_entries.async_update_entry(
                        self._config_entry,
                        title=user_input[CONF_NAME],
                        unique_id=unique_id,
                        data={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_TOKEN: user_input[CONF_TOKEN],
                            CONF_PULL_INTERVAL:
                                int(user_input[CONF_PULL_INTERVAL]),
                            "model": MODEL,
                            "mac_address": stored_mac,
                        },
                        options={},
                    )
                    if not was_loaded:
                        self.hass.config_entries.async_schedule_reload(
                            self._config_entry.entry_id
                        )
                    return self.async_abort(reason="connection_updated")
            defaults = user_input
        return self.async_show_form(
            step_id="connection",
            data_schema=_connection_schema(defaults),
            errors=errors,
            last_step=True,
        )

    async def async_step_alarms(
        self, user_input: dict[str, Any] | None = None
    ):
        self._coordinator()
        return self.async_show_menu(
            step_id="alarms",
            menu_options=[
                SERVICE_ADD_ALARM,
                SERVICE_UPDATE_ALARM,
                STEP_REORDER_ALARM,
                STEP_DELETE_ALARM,
            ],
        )

    async def async_step_add_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        schema = _alarm_details_schema(user_input or {})
        if user_input is None:
            return self.async_show_form(
                step_id=SERVICE_ADD_ALARM,
                data_schema=schema,
                last_step=True,
            )
        return await self._async_call_alarm_service(
            SERVICE_ADD_ALARM,
            user_input,
            _alarm_details_schema(user_input),
        )

    async def async_step_update_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        alarms = self._alarm_choices()
        if not alarms:
            raise AbortFlow(reason="no_alarms")
        schema = vol.Schema({
            vol.Required(ATTR_ALARM_ID): _choice_selector(alarms),
        })
        if user_input is None:
            return self.async_show_form(
                step_id=SERVICE_UPDATE_ALARM,
                data_schema=schema,
            )
        self._alarm_to_update = str(user_input[ATTR_ALARM_ID])
        return await self.async_step_update_alarm_details()

    async def async_step_update_alarm_details(
        self, user_input: dict[str, Any] | None = None
    ):
        alarm = next(
            (
                item for item in self._alarms()
                if item.alarm_id == self._alarm_to_update
            ),
            None,
        )
        if alarm is None:
            raise AbortFlow(reason="no_alarms")
        defaults = user_input or {
            ATTR_TIME: f"{alarm.time}:00",
            ATTR_WEEKDAYS: alarm.weekday_keys,
            ATTR_TONE: alarm.tone,
            ATTR_ENABLED: alarm.enabled,
            ATTR_SNOOZE: alarm.snooze,
        }
        schema = _alarm_details_schema(
            defaults,
            current_tone=alarm.tone,
        )
        if user_input is None:
            return self.async_show_form(
                step_id="update_alarm_details",
                data_schema=schema,
                last_step=True,
            )
        return await self._async_call_alarm_service(
            SERVICE_UPDATE_ALARM,
            {ATTR_ALARM_ID: alarm.alarm_id, **user_input},
            _alarm_details_schema(user_input, current_tone=alarm.tone),
            step_id="update_alarm_details",
        )

    async def async_step_delete_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        alarms = self._alarm_choices()
        if not alarms:
            raise AbortFlow(reason="no_alarms")
        schema = vol.Schema({
            vol.Required(ATTR_ALARM_ID): _choice_selector(alarms),
            vol.Required(CONFIRM_DELETE, default=False): BOOLEAN_SELECTOR,
        })
        if user_input is None:
            return self.async_show_form(
                step_id=STEP_DELETE_ALARM,
                data_schema=schema,
                last_step=True,
            )
        if not user_input[CONFIRM_DELETE]:
            return self.async_show_form(
                step_id=STEP_DELETE_ALARM,
                data_schema=vol.Schema({
                    vol.Required(
                        ATTR_ALARM_ID,
                        default=user_input[ATTR_ALARM_ID],
                    ): _choice_selector(alarms),
                    vol.Required(
                        CONFIRM_DELETE, default=False
                    ): BOOLEAN_SELECTOR,
                }),
                errors={CONFIRM_DELETE: "delete_not_confirmed"},
                last_step=True,
            )
        alarm_id = user_input[ATTR_ALARM_ID]

        def delete(alarms: list[Cgs2Alarm]) -> list[Cgs2Alarm]:
            remaining = remove_cgs2_alarm(alarms, alarm_id=alarm_id)
            if len(remaining) == len(alarms):
                raise ValueError(f"Alarm {alarm_id} no longer exists")
            return remaining

        return await self._async_update_alarm_list(
            STEP_DELETE_ALARM, delete, schema)

    async def async_step_reorder_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        alarms = self._alarms()
        if len(alarms) < 2:
            raise AbortFlow(reason="not_enough_alarms")
        choices = self._alarm_choices(alarms)
        schema = vol.Schema({
            vol.Required(ATTR_ALARM_ID): _choice_selector(choices),
            vol.Required(ATTR_POSITION): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        {
                            "value": str(position),
                            "label": str(position),
                        }
                        for position in range(1, len(alarms) + 1)
                    ],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        })
        if user_input is None:
            return self.async_show_form(
                step_id=STEP_REORDER_ALARM,
                data_schema=schema,
                last_step=True,
            )
        alarm_id = user_input[ATTR_ALARM_ID]
        position = user_input[ATTR_POSITION]

        def reorder(alarms: list[Cgs2Alarm]) -> list[Cgs2Alarm]:
            return reorder_cgs2_alarm(alarms, alarm_id, position)

        return await self._async_update_alarm_list(
            STEP_REORDER_ALARM, reorder, schema)

    def _alarms(self) -> list[Cgs2Alarm]:
        coordinator = self._coordinator()
        try:
            return parse_cgs2_alarms(
                coordinator.data.get(CGS2_PROP_ALARMS, ""), strict=True
            )
        except ValueError as err:
            _LOGGER.error("Invalid alarm list cannot be managed: %s", err)
            raise AbortFlow(reason="invalid_alarm_data") from err

    def _alarm_choices(
        self, alarms: list[Cgs2Alarm] | None = None
    ) -> dict[str, str]:
        alarms = self._alarms() if alarms is None else alarms
        return {
            alarm.alarm_id: cgs2_alarm_choice_label(
                alarm,
                position,
                self.hass.config.language,
            )
            for position, alarm in enumerate(alarms, start=1)
        }

    def _coordinator(self):
        """Return the loaded entry coordinator or end the alarm flow cleanly."""
        try:
            return get_coordinator(
                self.hass, self._config_entry.entry_id
            )
        except (KeyError, TypeError) as err:
            raise AbortFlow(reason="entry_not_loaded") from err

    async def _async_update_alarm_list(
        self,
        step_id: str,
        update: Callable[[list[Cgs2Alarm]], list[Cgs2Alarm] | None],
        schema: vol.Schema,
    ):
        coordinator = self._coordinator()
        try:
            await coordinator.async_update_alarms(update)
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("Alarm %s operation failed", step_id)
            return self.async_show_form(
                step_id=step_id,
                data_schema=schema,
                errors={"base": "alarm_operation_failed"},
                last_step=True,
            )
        return self.async_abort(reason="alarm_operation_successful")

    async def _async_call_alarm_service(
        self,
        service: str,
        data: dict[str, Any],
        schema: vol.Schema,
        step_id: str | None = None,
    ):
        service_data = {
            **data,
            ATTR_HOST: self._coordinator().client.host,
        }
        try:
            await self.hass.services.async_call(
                DOMAIN, service, service_data, blocking=True)
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("Alarm service %s failed", service)
            return self.async_show_form(
                step_id=step_id or service,
                data_schema=schema,
                errors={"base": "alarm_operation_failed"},
                last_step=True,
            )
        return self.async_abort(reason="alarm_operation_successful")
