"""Local-only config flow for Qingping Air Monitor 2."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers import selector
from miio.exceptions import DeviceException

from . import get_coordinator
from .cgs2 import CGS2_PROP_ALARMS, parse_cgs2_alarms
from .const import (
    ATTR_ALARM_ID,
    ATTR_ENABLED,
    ATTR_HOST,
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
    SERVICE_DELETE_ALARM,
    SERVICE_UPDATE_ALARM,
)
from .local_client import (
    QingpingDeviceInfo,
    QingpingLocalClient,
    UnsupportedDeviceError,
)

TOKEN_VALIDATOR = vol.All(
    cv.string,
    vol.Match(r"^[0-9a-fA-F]{32}$"),
)


def _connection_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required(
            CONF_NAME, default=defaults.get(CONF_NAME, NAME)
        ): selector.TextSelector(),
        vol.Required(
            CONF_HOST, default=defaults.get(CONF_HOST, "")
        ): selector.TextSelector(),
        vol.Required(
            CONF_TOKEN, default=defaults.get(CONF_TOKEN, "")
        ): selector.TextSelector(selector.TextSelectorConfig(
            type=selector.TextSelectorType.PASSWORD,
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
    MINOR_VERSION = 0

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ):
        """Validate local connectivity and create an entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not _has_valid_token(user_input):
                errors[CONF_TOKEN] = "invalid_token"
            else:
                try:
                    info = await _async_validate_connection(
                        self.hass, user_input)
                except UnsupportedDeviceError:
                    errors["base"] = "unsupported_device"
                except DeviceException:
                    errors["base"] = "cannot_connect"
            if not errors:
                unique_id = info.mac_address.replace(":", "")
                if not unique_id:
                    unique_id = user_input[CONF_HOST]
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured(
                    updates={CONF_HOST: user_input[CONF_HOST]})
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
            if not _has_valid_token(user_input):
                errors[CONF_TOKEN] = "invalid_token"
            else:
                try:
                    info = await _async_validate_connection(
                        self.hass, user_input)
                except UnsupportedDeviceError:
                    errors["base"] = "unsupported_device"
                except DeviceException:
                    errors["base"] = "cannot_connect"
            if not errors:
                unique_id = info.mac_address.replace(":", "")
                if (
                    self._config_entry.unique_id
                    and unique_id != self._config_entry.unique_id
                ):
                    errors["base"] = "wrong_device"
                else:
                    self.hass.config_entries.async_update_entry(
                        self._config_entry, title=user_input[CONF_NAME])
                    return self.async_create_entry(
                        title="",
                        data={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_TOKEN: user_input[CONF_TOKEN],
                            CONF_PULL_INTERVAL:
                                int(user_input[CONF_PULL_INTERVAL]),
                        },
                    )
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
        return self.async_show_menu(
            step_id="alarms",
            menu_options=[
                SERVICE_ADD_ALARM,
                SERVICE_UPDATE_ALARM,
                SERVICE_DELETE_ALARM,
            ],
        )

    async def async_step_add_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        schema = vol.Schema({
            vol.Required(ATTR_TIME): cv.string,
            vol.Optional(
                ATTR_WEEKDAYS, default="mon,tue,wed,thu,fri"
            ): cv.string,
            vol.Optional(ATTR_TONE, default="beep"): cv.string,
            vol.Optional(ATTR_ENABLED, default=True): cv.boolean,
            vol.Optional(ATTR_SNOOZE, default=False): cv.boolean,
        })
        if user_input is None:
            return self.async_show_form(
                step_id=SERVICE_ADD_ALARM,
                data_schema=schema,
                last_step=True,
            )
        return await self._async_call_alarm_service(
            SERVICE_ADD_ALARM, user_input, schema)

    async def async_step_update_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        alarms = self._alarm_choices()
        if not alarms:
            raise AbortFlow(reason="no_alarms")
        schema = vol.Schema({
            vol.Required(ATTR_ALARM_ID): vol.In(alarms),
            vol.Optional(ATTR_TIME): cv.string,
            vol.Optional(ATTR_WEEKDAYS): cv.string,
            vol.Optional(ATTR_TONE): cv.string,
            vol.Optional(ATTR_ENABLED): cv.boolean,
            vol.Optional(ATTR_SNOOZE): cv.boolean,
        })
        if user_input is None:
            return self.async_show_form(
                step_id=SERVICE_UPDATE_ALARM,
                data_schema=schema,
                last_step=True,
            )
        return await self._async_call_alarm_service(
            SERVICE_UPDATE_ALARM, user_input, schema)

    async def async_step_delete_alarm(
        self, user_input: dict[str, Any] | None = None
    ):
        alarms = self._alarm_choices()
        if not alarms:
            raise AbortFlow(reason="no_alarms")
        schema = vol.Schema({
            vol.Required(ATTR_ALARM_ID): vol.In(alarms),
        })
        if user_input is None:
            return self.async_show_form(
                step_id=SERVICE_DELETE_ALARM,
                data_schema=schema,
                last_step=True,
            )
        return await self._async_call_alarm_service(
            SERVICE_DELETE_ALARM, user_input, schema)

    def _alarm_choices(self) -> dict[str, str]:
        coordinator = get_coordinator(
            self.hass, self._config_entry.entry_id)
        return {
            alarm.alarm_id: f"{alarm.time} · {alarm.weekdays}"
            for alarm in parse_cgs2_alarms(
                coordinator.data.get(CGS2_PROP_ALARMS, ""))
        }

    async def _async_call_alarm_service(
        self,
        service: str,
        data: dict[str, Any],
        schema: vol.Schema,
    ):
        service_data = {
            **data,
            ATTR_HOST: (
                self._config_entry.options.get(CONF_HOST)
                or self._config_entry.data[CONF_HOST]
            ),
        }
        try:
            await self.hass.services.async_call(
                DOMAIN, service, service_data, blocking=True)
        except Exception:  # pylint: disable=broad-exception-caught
            return self.async_show_form(
                step_id=service,
                data_schema=schema,
                errors={"base": "alarm_operation_failed"},
                last_step=True,
            )
        return self.async_create_entry(
            title="", data=dict(self._config_entry.options))
