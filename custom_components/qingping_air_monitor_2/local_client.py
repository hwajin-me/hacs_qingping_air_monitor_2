"""Local MIoT client for Qingping Air Monitor 2."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from miio import Device
from miio.exceptions import DeviceException

from .cgs2 import CGS2_MODEL, CGS2_SENSOR_PROPS

_LOGGER = logging.getLogger(__name__)


class UnsupportedDeviceError(DeviceException):
    """Raised when the local device is not Qingping Air Monitor 2."""


@dataclass(frozen=True)
class QingpingDeviceInfo:
    """Device identity returned by miIO.info."""

    model: str
    mac_address: str
    firmware_version: str


class QingpingLocalClient:
    """Serialize local UDP requests to one Qingping Air Monitor 2."""

    def __init__(self, hass: HomeAssistant, host: str, token: str) -> None:
        self.host = host
        self._hass = hass
        self._device = Device(
            ip=host,
            token=token,
            model=CGS2_MODEL,
            timeout=5,
        )
        self._request_lock = asyncio.Lock()

    async def async_info(self) -> QingpingDeviceInfo:
        """Read and validate local device identity."""
        try:
            async with self._request_lock:
                info = await self._hass.async_add_executor_job(
                    self._device.info)
        except DeviceException:
            raise
        except (OSError, TypeError, ValueError) as err:
            raise DeviceException(
                f"Unable to connect to {self.host}: {err}") from err
        model = str(info.model or "")
        if model != CGS2_MODEL:
            raise UnsupportedDeviceError(
                f"Unsupported model {model or 'unknown'}; expected {CGS2_MODEL}"
            )
        return QingpingDeviceInfo(
            model=model,
            mac_address=str(info.mac_address or "").lower(),
            firmware_version=str(info.firmware_version or ""),
        )

    async def async_get_properties(self) -> dict[tuple[int, int], Any]:
        """Read every supported property in one local MIoT request."""
        return await self._async_get_properties(CGS2_SENSOR_PROPS)

    async def async_get_property(self, siid: int, piid: int) -> Any:
        """Read one property without creating a full UDP response."""
        property_key = (siid, piid)
        values = await self._async_get_properties({property_key})
        if property_key not in values:
            raise DeviceException(
                f"Property siid={siid} piid={piid} was omitted from the response"
            )
        return values[property_key]

    async def _async_get_properties(
        self,
        property_keys: set[tuple[int, int]],
    ) -> dict[tuple[int, int], Any]:
        """Read selected supported properties in one local MIoT request."""
        params = [
            {"did": "miot", "siid": siid, "piid": piid}
            for siid, piid in sorted(property_keys)
        ]
        try:
            async with self._request_lock:
                for attempt in range(2):
                    try:
                        result = await self._hass.async_add_executor_job(
                            self._device.send, "get_properties", params
                        )
                        break
                    except TypeError:
                        if attempt:
                            raise
                        _LOGGER.warning(
                            "Retrying one undecodable property response from %s",
                            self.host,
                        )
        except DeviceException:
            raise
        except (OSError, TypeError, ValueError) as err:
            raise DeviceException(
                f"Unable to poll {self.host}: {err}") from err
        if not isinstance(result, list):
            raise DeviceException("Invalid get_properties response")

        values: dict[tuple[int, int], Any] = {}
        for item in result:
            if not isinstance(item, dict):
                continue
            key = (item.get("siid"), item.get("piid"))
            if key not in property_keys:
                continue
            if item.get("code") != 0:
                _LOGGER.warning(
                    "Local property read failed for siid=%s piid=%s: %s",
                    key[0], key[1], item.get("code"),
                )
                continue
            # A successful status without a value is still an unusable
            # property response. Treat it as omitted so an old cached value
            # eventually becomes unavailable instead of exposing `unknown`
            # as if the property were fresh.
            if "value" not in item or item["value"] is None:
                _LOGGER.warning(
                    "Local property response has no value for siid=%s piid=%s",
                    key[0], key[1],
                )
                continue
            values[key] = item["value"]
        if not values:
            raise DeviceException("No supported properties returned")
        return values

    async def async_set_property(
        self, siid: int, piid: int, value: Any
    ) -> None:
        """Write one property through local MIoT."""
        params = [{
            "did": "miot",
            "siid": siid,
            "piid": piid,
            "value": value,
        }]
        try:
            async with self._request_lock:
                result = await self._hass.async_add_executor_job(
                    self._device.send, "set_properties", params
                )
        except DeviceException:
            raise
        except (OSError, TypeError, ValueError) as err:
            raise DeviceException(
                f"Unable to write {self.host}: {err}") from err
        if not isinstance(result, list) or not result:
            raise DeviceException(f"Local set_properties failed: {result}")
        first_result = result[0]
        if (
            not isinstance(first_result, dict)
            or first_result.get("code") != 0
        ):
            raise DeviceException(f"Local set_properties failed: {result}")
