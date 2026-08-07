# -*- coding: utf-8 -*-
"""
Copyright (C) 2024 Xiaomi Corporation.

The ownership and intellectual property rights of Xiaomi Home Assistant
Integration and related Xiaomi cloud service API interface provided under this
license, including source code and object code (collectively, "Licensed Work"),
are owned by Xiaomi. Subject to the terms and conditions of this License, Xiaomi
hereby grants you a personal, limited, non-exclusive, non-transferable,
non-sublicensable, and royalty-free license to reproduce, use, modify, and
distribute the Licensed Work only for your use of Home Assistant for
non-commercial purposes. For the avoidance of doubt, Xiaomi does not authorize
you to use the Licensed Work for any other purpose, including but not limited
to use Licensed Work to develop applications (APP), Web services, and other
forms of software.

You may reproduce and distribute copies of the Licensed Work, with or without
modifications, whether in source or object form, provided that you must give
any other recipients of the Licensed Work a copy of this License and retain all
copyright and disclaimers.

Xiaomi provides the Licensed Work on an "AS IS" BASIS, WITHOUT WARRANTIES OR
CONDITIONS OF ANY KIND, either express or implied, including, without
limitation, any warranties, undertakes, or conditions of TITLE, NO ERROR OR
OMISSION, CONTINUITY, RELIABILITY, NON-INFRINGEMENT, MERCHANTABILITY, or
FITNESS FOR A PARTICULAR PURPOSE. In any event, you are solely responsible
for any direct, indirect, special, incidental, or consequential damages or
losses arising from the use or inability to use the Licensed Work.

Xiaomi reserves all rights not expressly granted to you in this License.
Except for the rights expressly granted by Xiaomi under this License, Xiaomi
does not authorize you in any form to use the trademarks, copyrights, or other
forms of intellectual property rights of Xiaomi and its affiliates, including,
without limitation, without obtaining other written permission from Xiaomi, you
shall not use "Xiaomi", "Mijia" and other words related to Xiaomi or words that
may make the public associate with Xiaomi in any form to publicize or promote
the software or hardware devices that use the Licensed Work.

Xiaomi has the right to immediately terminate all your authorization under this
License in the event:
1. You assert patent invalidation, litigation, or other claims against patents
or other intellectual property rights of Xiaomi or its affiliates; or,
2. You make, have made, manufacture, sell, or offer to sell products that knock
off Xiaomi or its affiliates' products.

Config flow for Qingping Air Monitor 2.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import traceback
from typing import Any, Optional

from aiohttp import web
from aiohttp.hdrs import METH_GET
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import zeroconf
from homeassistant.components.webhook import (
    async_generate_path as webhook_async_generate_path,
    async_register as webhook_async_register,
    async_unregister as webhook_async_unregister,
)
from homeassistant.components.zeroconf import HaAsyncZeroconf
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.instance_id import async_get
import homeassistant.helpers.config_validation as cv

from .cgs2 import CGS2_MODEL, CGS2_PROP_ALARMS, parse_cgs2_alarms
from .miot.const import (
    CLOUD_SERVERS,
    DEFAULT_CLOUD_SERVER,
    DEFAULT_CTRL_MODE,
    DEFAULT_INTEGRATION_LANGUAGE,
    DEFAULT_NICK_NAME,
    DOMAIN,
    MIHOME_CERT_EXPIRE_MARGIN,
    NETWORK_REFRESH_INTERVAL,
    OAUTH2_CLIENT_ID,
    OAUTH_REDIRECT_URL,
    SUPPORT_CENTRAL_GATEWAY_CTRL,
)
from .miot.miot_client import MIoTClient, get_miot_instance_async
from .miot.miot_cloud import MIoTHttpClient, MIoTOauthClient
from .miot.miot_error import MIoTConfigError, MIoTError, MIoTErrorCode
from .miot.miot_i18n import MIoTI18n
from .miot.miot_mdns import MipsService
from .miot.miot_network import MIoTNetwork
from .miot.miot_storage import MIoTCert, MIoTStorage
from .miot.web_pages import oauth_redirect_page

_LOGGER = logging.getLogger(__name__)

HOME_SOURCES = ('home_list', 'share_home_list', 'separated_shared_list')
ALARM_SERVICES = ('add_alarm', 'update_alarm', 'delete_alarm')


class QingpingAirMonitor2ConfigFlow(
    config_entries.ConfigFlow, domain=DOMAIN
):
    """Configure a Qingping Air Monitor 2 account and device."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._main_loop = asyncio.get_running_loop()
        self._virtual_did = str(secrets.randbits(64))
        self._storage_path = ''
        self._uuid = ''
        self._uid = ''
        self._cloud_server = DEFAULT_CLOUD_SERVER
        self._nick_name = DEFAULT_NICK_NAME
        self._oauth_redirect_url_full = ''
        self._auth_info: dict[str, Any] = {}
        self._home_info: dict[str, Any] = {}
        self._device_choices: dict[str, str] = {}

        self._miot_storage: MIoTStorage
        self._miot_network: MIoTNetwork
        self._mips_service: MipsService
        self._miot_i18n: MIoTI18n
        self._miot_oauth: Optional[MIoTOauthClient] = None
        self._miot_http: Optional[MIoTHttpClient] = None

        self._oauth_url = ''
        self._oauth_task: Optional[asyncio.Task[None]] = None
        self._oauth_code_future: Optional[asyncio.Future[str]] = None
        self._oauth_error: Optional[str] = None

    async def async_step_user(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Initialize shared MIoT services and show the risk notice."""
        self.hass.data.setdefault(DOMAIN, {})
        self.hass.data[DOMAIN].setdefault(self._virtual_did, {})
        self._storage_path = self.hass.config.path('.storage', DOMAIN)

        self._miot_storage = self.hass.data[DOMAIN].get('miot_storage')
        if self._miot_storage is None:
            self._miot_storage = MIoTStorage(
                root_path=self._storage_path, loop=self._main_loop)
            self.hass.data[DOMAIN]['miot_storage'] = self._miot_storage

        network_config = await self._miot_storage.load_user_config_async(
            uid='global_config', cloud_server='all',
            keys=['network_detect_addr'])
        network_addresses = network_config.get('network_detect_addr', {})
        self._miot_network = self.hass.data[DOMAIN].get('miot_network')
        if self._miot_network is None:
            self._miot_network = MIoTNetwork(
                ip_addr_list=network_addresses.get('ip', []),
                url_addr_list=network_addresses.get('url', []),
                refresh_interval=NETWORK_REFRESH_INTERVAL,
                loop=self._main_loop,
            )
            self.hass.data[DOMAIN]['miot_network'] = self._miot_network
            await self._miot_network.init_async()

        self._mips_service = self.hass.data[DOMAIN].get('mips_service')
        if self._mips_service is None:
            aiozc: HaAsyncZeroconf = await zeroconf.async_get_async_instance(
                self.hass)
            self._mips_service = MipsService(
                aiozc=aiozc, loop=self._main_loop)
            self.hass.data[DOMAIN]['mips_service'] = self._mips_service
            await self._mips_service.init_async()

        return await self.async_step_eula(user_input)

    async def async_step_eula(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Require acceptance of the upstream MIoT license notice."""
        if user_input is not None:
            if user_input.get('eula') is True:
                return await self.async_step_account()
            return self._show_eula_form('eula_not_agree')
        return self._show_eula_form()

    def _show_eula_form(self, error: Optional[str] = None):
        return self.async_show_form(
            step_id='eula',
            data_schema=vol.Schema({
                vol.Required('eula', default=False): bool,
            }),
            errors={'base': error} if error else {},
        )

    async def async_step_account(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Collect only the Xiaomi account region."""
        if user_input is None:
            return self.async_show_form(
                step_id='account',
                data_schema=vol.Schema({
                    vol.Required(
                        'cloud_server', default=self._cloud_server
                    ): vol.In(CLOUD_SERVERS),
                }),
            )

        self._cloud_server = user_input['cloud_server']
        ha_uuid = await async_get(self.hass)
        if not ha_uuid:
            raise AbortFlow(reason='ha_uuid_get_failed')
        self._uuid = hashlib.sha256(
            f'{ha_uuid}.{self._virtual_did}.{self._cloud_server}'.encode()
        ).hexdigest()[:32]
        self._oauth_redirect_url_full = (
            f'{OAUTH_REDIRECT_URL}'
            f'{webhook_async_generate_path(webhook_id=self._virtual_did)}'
        )
        self._miot_i18n = MIoTI18n(
            lang=DEFAULT_INTEGRATION_LANGUAGE, loop=self._main_loop)
        await self._miot_i18n.init_async()
        return await self.async_step_oauth()

    async def async_step_oauth(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Authenticate the Xiaomi account."""
        try:
            if self._miot_oauth is None:
                self._miot_oauth = MIoTOauthClient(
                    client_id=OAUTH2_CLIENT_ID,
                    redirect_url=self._oauth_redirect_url_full,
                    cloud_server=self._cloud_server,
                    uuid=self._uuid,
                    loop=self._main_loop,
                )
                self._oauth_url = self._miot_oauth.gen_auth_url(
                    redirect_url=self._oauth_redirect_url_full)
                _register_oauth_webhook(
                    self.hass, self._virtual_did, self._miot_oauth.state,
                    self._miot_i18n)
                self._oauth_code_future = _oauth_future(
                    self.hass, self._virtual_did, self._main_loop)
            if self._oauth_task is None:
                self._oauth_task = self.hass.async_create_task(
                    self._finish_oauth())
            if self._oauth_task.done():
                if error := self._oauth_task.exception():
                    self._oauth_error = str(error)
                    return self.async_show_progress_done(
                        next_step_id='oauth_error')
                if self._miot_oauth is not None:
                    await self._miot_oauth.deinit_async()
                    self._miot_oauth = None
                return self.async_show_progress_done(
                    next_step_id='device_select')
        except Exception as err:  # pylint: disable=broad-exception-caught
            _LOGGER.error('OAuth setup failed: %s', traceback.format_exc())
            self._oauth_error = str(err)
            return self.async_show_progress_done(next_step_id='oauth_error')

        return self.async_show_progress(
            step_id='oauth',
            progress_action='oauth',
            description_placeholders={
                'link_left': f'<a href="{self._oauth_url}" target="_blank">',
                'link_right': '</a>',
            },
            progress_task=self._oauth_task,
        )

    async def _finish_oauth(self) -> None:
        if self._oauth_code_future is None or self._miot_oauth is None:
            raise MIoTConfigError('oauth_client_error')
        oauth_code = await self._oauth_code_future
        if not oauth_code:
            raise MIoTConfigError('oauth_code_error')

        try:
            self._auth_info = await self._miot_oauth.get_access_token_async(
                code=oauth_code)
            self._miot_http = MIoTHttpClient(
                cloud_server=self._cloud_server,
                client_id=OAUTH2_CLIENT_ID,
                access_token=self._auth_info['access_token'],
            )
            try:
                self._nick_name = (
                    await self._miot_http.get_user_info_async() or {}
                ).get('miliaoNick', DEFAULT_NICK_NAME)
            except (json.JSONDecodeError, MIoTError):
                self._nick_name = DEFAULT_NICK_NAME
            self._home_info = await self._miot_http.get_devices_async()
            self._uid = self._home_info['uid']
            if self._uid == self._nick_name:
                self._nick_name = DEFAULT_NICK_NAME
            await self.async_set_unique_id(f'{self._cloud_server}{self._uid}')
            self._abort_if_unique_id_configured()
            if not await self._miot_storage.update_user_config_async(
                uid=self._uid,
                cloud_server=self._cloud_server,
                config={'auth_info': self._auth_info},
            ):
                raise MIoTError('failed to save OAuth credentials')
            await self._prepare_local_gateway_access()
            self._device_choices = _device_choices(self._home_info)
            if not self._device_choices:
                raise MIoTConfigError('no_devices')
        except (AbortFlow, MIoTConfigError):
            raise
        except Exception as err:
            raise MIoTConfigError('get_homeinfo_error') from err
        finally:
            webhook_async_unregister(self.hass, self._virtual_did)
            if self._miot_http is not None:
                await self._miot_http.deinit_async()
                self._miot_http = None

    async def _prepare_local_gateway_access(self) -> None:
        """Annotate local gateways and provision their certificate."""
        if self._cloud_server not in SUPPORT_CENTRAL_GATEWAY_CTRL:
            return
        _annotate_central_gateways(
            self._home_info, self._mips_service.get_services())

        certificate = MIoTCert(
            storage=self._miot_storage,
            uid=self._uid,
            cloud_server=self._cloud_server,
        )
        if await certificate.user_cert_remaining_time_async(
            did=self._virtual_did
        ) >= MIHOME_CERT_EXPIRE_MARGIN:
            return
        user_key = await certificate.load_user_key_async()
        if user_key is None:
            user_key = certificate.gen_user_key()
            if not await certificate.update_user_key_async(key=user_key):
                raise MIoTError('failed to save local gateway key')
        if self._miot_http is None:
            raise MIoTError('HTTP client unavailable')
        csr = certificate.gen_user_csr(
            user_key=user_key, did=self._virtual_did)
        cert = await self._miot_http.get_central_cert_async(csr)
        if not cert or not await certificate.update_user_cert_async(cert=cert):
            raise MIoTError('failed to save local gateway certificate')

    async def async_step_oauth_error(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Show an OAuth failure and permit retry."""
        if user_input is not None:
            webhook_async_unregister(self.hass, self._virtual_did)
            if self._miot_oauth is not None:
                await self._miot_oauth.deinit_async()
            self._oauth_error = None
            self._oauth_task = None
            self._miot_oauth = None
            return await self.async_step_account()
        return self.async_show_form(
            step_id='oauth_error',
            data_schema=vol.Schema({}),
            errors={'base': self._oauth_error or 'oauth_failed'},
        )

    async def async_step_device_select(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Select only Qingping Air Monitor 2 devices."""
        if user_input is None:
            return self.async_show_form(
                step_id='device_select',
                data_schema=vol.Schema({
                    vol.Required(
                        'devices', default=list(self._device_choices)
                    ): cv.multi_select(
                        self._device_choices),
                }),
                last_step=True,
            )
        selected = user_input.get('devices', [])
        if not selected:
            return self.async_show_form(
                step_id='device_select',
                data_schema=vol.Schema({
                    vol.Required('devices'): cv.multi_select(
                        self._device_choices),
                }),
                errors={'base': 'no_devices_selected'},
                last_step=True,
            )

        devices = _selected_devices(self._home_info, selected)
        if not await self._miot_storage.save_async(
            domain='miot_devices',
            name=f'{self._uid}_{self._cloud_server}',
            data=devices,
        ):
            raise AbortFlow(reason='storage_error')

        return self.async_create_entry(
            title=(
                f'{self._nick_name}: {self._uid} '
                f'[{CLOUD_SERVERS[self._cloud_server]}]'
            ),
            data={
                'virtual_did': self._virtual_did,
                'uuid': self._uuid,
                'integration_language': DEFAULT_INTEGRATION_LANGUAGE,
                'storage_path': self._storage_path,
                'uid': self._uid,
                'nick_name': self._nick_name,
                'cloud_server': self._cloud_server,
                'oauth_redirect_url': self._oauth_redirect_url_full,
                'ctrl_mode': DEFAULT_CTRL_MODE,
                'home_selected': _selected_homes(self._home_info, selected),
                'area_name_rule': 'room',
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Focused options for devices, alarms, and local LAN transport."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry
        self._miot_client: Optional[MIoTClient] = None
        self._home_info: dict[str, Any] = {}
        self._device_choices: dict[str, str] = {}

    async def async_step_init(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Show a short menu instead of generic Xiaomi options."""
        try:
            self._miot_client = await get_miot_instance_async(
                hass=self.hass, entry_id=self._config_entry.entry_id)
        except Exception as err:
            raise AbortFlow(
                reason='options_unavailable',
                description_placeholders={'error': str(err)},
            ) from err
        if not await self._miot_client.refresh_oauth_info_async():
            raise AbortFlow(reason='reauth_required')
        return self.async_show_menu(
            step_id='init',
            menu_options=[
                'alarms', 'refresh_devices', 'local_network',
            ],
        )

    async def async_step_alarms(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Show alarm operations."""
        return self.async_show_menu(
            step_id='alarms',
            menu_options=list(ALARM_SERVICES),
        )

    async def async_step_add_alarm(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Create an alarm through the integration service."""
        devices = _configured_device_choices(self.hass, self._config_entry)
        if not devices:
            raise AbortFlow(reason='no_devices')
        schema = vol.Schema({
            vol.Required('did'): vol.In(devices),
            vol.Required('time'): cv.string,
            vol.Optional(
                'weekdays', default='mon,tue,wed,thu,fri'
            ): cv.string,
            vol.Optional('tone', default='beep'): cv.string,
            vol.Optional('enabled', default=True): cv.boolean,
            vol.Optional('snooze', default=False): cv.boolean,
        })
        if user_input is None:
            return self.async_show_form(
                step_id='add_alarm', data_schema=schema, last_step=True)
        return await self._call_alarm_service('add_alarm', user_input, schema)

    async def async_step_update_alarm(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Update an existing alarm through the integration service."""
        alarms = await _configured_alarm_choices(
            self.hass, self._config_entry)
        if not alarms:
            raise AbortFlow(reason='no_alarms')
        schema = vol.Schema({
            vol.Required('alarm'): vol.In(alarms),
            vol.Optional('time'): cv.string,
            vol.Optional('weekdays'): cv.string,
            vol.Optional('tone'): cv.string,
            vol.Optional('enabled'): cv.boolean,
            vol.Optional('snooze'): cv.boolean,
        })
        if user_input is None:
            return self.async_show_form(
                step_id='update_alarm', data_schema=schema, last_step=True)
        service_data = dict(user_input)
        did, alarm_id = service_data.pop('alarm').split('|', 1)
        service_data.update({'did': did, 'alarm_id': alarm_id})
        return await self._call_alarm_service(
            'update_alarm', service_data, schema)

    async def async_step_delete_alarm(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Delete an existing alarm through the integration service."""
        alarms = await _configured_alarm_choices(
            self.hass, self._config_entry)
        if not alarms:
            raise AbortFlow(reason='no_alarms')
        schema = vol.Schema({vol.Required('alarm'): vol.In(alarms)})
        if user_input is None:
            return self.async_show_form(
                step_id='delete_alarm', data_schema=schema, last_step=True)
        did, alarm_id = user_input['alarm'].split('|', 1)
        return await self._call_alarm_service(
            'delete_alarm', {'did': did, 'alarm_id': alarm_id}, schema)

    async def _call_alarm_service(
        self, service: str, data: dict[str, Any], schema: vol.Schema
    ):
        try:
            await self.hass.services.async_call(
                DOMAIN, service, data, blocking=True)
        except Exception as err:  # pylint: disable=broad-exception-caught
            _LOGGER.error('%s failed: %s', service, traceback.format_exc())
            return self.async_show_form(
                step_id=service,
                data_schema=schema,
                errors={'base': 'alarm_operation_failed'},
                description_placeholders={'error': str(err)},
                last_step=True,
            )
        return self.async_create_entry(title='', data={})

    async def async_step_refresh_devices(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Refresh and select Qingping devices from the Xiaomi account."""
        if self._miot_client is None:
            return await self.async_step_init()
        if not self._home_info:
            self._home_info = await self._miot_client.miot_http.get_devices_async()
            _annotate_central_gateways(
                self._home_info,
                self._miot_client.mips_service.get_services(),
            )
            self._device_choices = _device_choices(self._home_info)
        if not self._device_choices:
            raise AbortFlow(reason='no_devices')

        current = [
            did for did, info in self._miot_client.device_list.items()
            if info.get('model') == CGS2_MODEL and did in self._device_choices
        ]
        schema = vol.Schema({
            vol.Required('devices', default=current): cv.multi_select(
                self._device_choices),
        })
        if user_input is None:
            return self.async_show_form(
                step_id='refresh_devices', data_schema=schema, last_step=True)
        selected = user_input.get('devices', [])
        if not selected:
            return self.async_show_form(
                step_id='refresh_devices',
                data_schema=schema,
                errors={'base': 'no_devices_selected'},
                last_step=True,
            )

        entry_data = dict(self._config_entry.data)
        old_devices = {
            did for did, info in self._miot_client.device_list.items()
            if info.get('model') == CGS2_MODEL
        }
        devices = _selected_devices(self._home_info, selected)
        if not await self._miot_client.miot_storage.save_async(
            domain='miot_devices',
            name=f'{entry_data["uid"]}_{entry_data["cloud_server"]}',
            data=devices,
        ):
            raise AbortFlow(reason='storage_error')
        removed = sorted(old_devices - set(selected))
        if removed:
            await self._miot_client.miot_storage.update_user_config_async(
                uid=entry_data['uid'],
                cloud_server=entry_data['cloud_server'],
                config={'devices_remove': removed},
            )
        entry_data['home_selected'] = _selected_homes(
            self._home_info, selected)
        self.hass.config_entries.async_update_entry(
            self._config_entry, data=entry_data)
        self.hass.async_create_task(
            self.hass.config_entries.async_reload(self._config_entry.entry_id))
        return self.async_create_entry(title='', data={})

    async def async_step_local_network(
        self, user_input: Optional[dict[str, Any]] = None
    ):
        """Configure network interfaces used by local MIoT transport."""
        if self._miot_client is None:
            return await self.async_step_init()
        storage = self._miot_client.miot_storage
        current = await storage.load_user_config_async(
            'global_config', 'all', ['net_interfaces', 'enable_subscribe'])
        network_info = await self._miot_client.miot_network.get_network_info_async()
        interfaces = {
            name: f'{name} ({info.ip}/{info.netmask})'
            for name, info in network_info.items()
        }
        selected = [
            name for name in current.get('net_interfaces', [])
            if name in interfaces
        ]
        schema = vol.Schema({
            vol.Required(
                'net_interfaces', default=selected
            ): cv.multi_select(interfaces),
            vol.Required(
                'enable_subscribe',
                default=current.get('enable_subscribe', False),
            ): cv.boolean,
        })
        if user_input is None:
            return self.async_show_form(
                step_id='local_network', data_schema=schema, last_step=True)

        if not await storage.update_user_config_async(
            'global_config', 'all', {
                'net_interfaces': user_input['net_interfaces'],
                'enable_subscribe': user_input['enable_subscribe'],
            }
        ):
            raise AbortFlow(reason='storage_error')
        await self._miot_client.miot_lan.update_net_ifs_async(
            net_ifs=user_input['net_interfaces'])
        await self._miot_client.miot_lan.update_subscribe_option(
            enable_subscribe=user_input['enable_subscribe'])
        return self.async_create_entry(title='', data={})


def _iter_homes(home_info: dict[str, Any]):
    for source in HOME_SOURCES:
        for home_id, home in home_info.get('homes', {}).get(source, {}).items():
            yield home_id, home


def _annotate_central_gateways(
    home_info: dict[str, Any], services: dict[str, dict[str, Any]]
) -> None:
    """Attach a discovered central gateway only to its actual home."""
    devices = home_info.get('devices', {})
    for home_id, home in _iter_homes(home_info):
        service = services.get(home.get('group_id'))
        central_did = service.get('did') if service else None
        if central_did and any(
            info.get('home_id') == home_id and did == central_did
            for did, info in devices.items()
        ):
            home['central_did'] = central_did


def _device_choices(home_info: dict[str, Any]) -> dict[str, str]:
    return {
        did: (
            f'{info.get("name", "Qingping Air Monitor 2")} · '
            f'{info.get("home_name", "")} {info.get("room_name", "")} · '
            f'{did}'
        ).strip(' ·')
        for did, info in home_info.get('devices', {}).items()
        if info.get('model') == CGS2_MODEL
    }


def _selected_devices(
    home_info: dict[str, Any], selected: list[str]
) -> dict[str, dict[str, Any]]:
    selected_set = set(selected)
    return {
        did: info for did, info in home_info.get('devices', {}).items()
        if did in selected_set and info.get('model') == CGS2_MODEL
    }


def _selected_homes(
    home_info: dict[str, Any], selected: list[str]
) -> dict[str, dict[str, Any]]:
    selected_home_ids = {
        info.get('home_id')
        for info in _selected_devices(home_info, selected).values()
    }
    return {
        home_id: home for home_id, home in _iter_homes(home_info)
        if home_id in selected_home_ids
    }


def _configured_device_choices(
    hass, config_entry: config_entries.ConfigEntry
) -> dict[str, str]:
    return {
        device.did: f'{device.name} · {device.did}'
        for device in hass.data.get(DOMAIN, {}).get('devices', {}).get(
            config_entry.entry_id, [])
        if device.model == CGS2_MODEL
    }


async def _configured_alarm_choices(
    hass, config_entry: config_entries.ConfigEntry
) -> dict[str, str]:
    choices: dict[str, str] = {}
    devices = hass.data.get(DOMAIN, {}).get('devices', {}).get(
        config_entry.entry_id, [])
    for device in devices:
        if device.model != CGS2_MODEL:
            continue
        alarm_prop = next((
            prop
            for props in device.prop_list.values()
            for prop in props
            if (prop.service.iid, prop.iid) == CGS2_PROP_ALARMS
        ), None)
        if alarm_prop is None:
            continue
        raw = await device.miot_client.get_prop_async(
            did=device.did,
            siid=alarm_prop.service.iid,
            piid=alarm_prop.iid,
        )
        for alarm in parse_cgs2_alarms(raw):
            choices[f'{device.did}|{alarm.alarm_id}'] = (
                f'{device.name} · {alarm.time} · {alarm.weekdays}'
            )
    return choices


def _register_oauth_webhook(
    hass, webhook_id: str, state: str, i18n: MIoTI18n
) -> None:
    webhook_async_unregister(hass, webhook_id)
    hass.data[DOMAIN][webhook_id]['oauth_state'] = state
    hass.data[DOMAIN][webhook_id]['i18n'] = i18n
    webhook_async_register(
        hass,
        domain=DOMAIN,
        name='Qingping Air Monitor 2 OAuth callback',
        webhook_id=webhook_id,
        handler=_handle_oauth_webhook,
        allowed_methods=(METH_GET,),
    )


def _oauth_future(hass, webhook_id: str, loop) -> asyncio.Future[str]:
    future = hass.data[DOMAIN][webhook_id].get('fut_oauth_code')
    if future is None or future.done():
        future = loop.create_future()
        hass.data[DOMAIN][webhook_id]['fut_oauth_code'] = future
    return future


async def _handle_oauth_webhook(hass, webhook_id, request):
    """Handle the Xiaomi OAuth callback."""
    i18n: Optional[MIoTI18n] = hass.data[DOMAIN][webhook_id].get('i18n')
    try:
        data = dict(request.query)
        if not data.get('code') or not data.get('state'):
            raise MIoTConfigError(
                'invalid oauth code or state',
                MIoTErrorCode.CODE_CONFIG_INVALID_INPUT,
            )
        expected_state = hass.data[DOMAIN][webhook_id]['oauth_state']
        if data['state'] != expected_state:
            raise MIoTConfigError(
                'inconsistent OAuth state',
                MIoTErrorCode.CODE_CONFIG_INVALID_STATE,
            )
        future = hass.data[DOMAIN][webhook_id].pop('fut_oauth_code')
        future.set_result(data['code'])
        success = i18n.translate('oauth2.success') if i18n else {}
        hass.data[DOMAIN][webhook_id].pop('oauth_state', None)
        hass.data[DOMAIN][webhook_id].pop('i18n', None)
        return web.Response(
            body=await oauth_redirect_page(
                title=success.get('title', 'Success'),
                content=success.get(
                    'content', 'Return to Home Assistant to continue.'),
                button=success.get('button', 'Close'),
                success=True,
            ),
            content_type='text/html',
        )
    except Exception as err:  # pylint: disable=broad-exception-caught
        failure = i18n.translate('oauth2.fail') if i18n else {}
        return web.Response(
            body=await oauth_redirect_page(
                title=failure.get('title', 'Authentication failed'),
                content=str(failure.get(
                    'content', '{error_msg}')).replace(
                        '{error_msg}', str(err)),
                button=failure.get('button', 'Close'),
                success=False,
            ),
            content_type='text/html',
        )
