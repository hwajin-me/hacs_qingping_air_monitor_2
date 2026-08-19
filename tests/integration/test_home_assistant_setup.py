"""Home Assistant integration setup tests."""

import asyncio
import json

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from miio.exceptions import DeviceException

from custom_components.qingping_air_monitor_2 import (
    async_setup,
    async_setup_entry,
)
from homeassistant.exceptions import ConfigEntryNotReady
from custom_components.qingping_air_monitor_2.config_flow import (
    CONFIRM_DELETE,
    OptionsFlowHandler,
)
from custom_components.qingping_air_monitor_2.const import (
    CONF_PULL_INTERVAL,
    DOMAIN,
)
from custom_components.qingping_air_monitor_2.coordinator import (
    QingpingCoordinator,
)
from custom_components.qingping_air_monitor_2.local_client import (
    QingpingDeviceInfo,
)
from custom_components.qingping_air_monitor_2.sensor import (
    QingpingPropertySensor,
    SENSORS,
)

pytestmark = pytest.mark.integration


async def test_async_setup_registers_alarm_services(hass):
    assert await async_setup(hass, {}) is True

    for service in ("add_alarm", "update_alarm"):
        assert hass.services.has_service(DOMAIN, service)
    assert not hass.services.has_service(DOMAIN, "delete_alarm")


async def test_missing_mac_uses_distinct_config_entry_identity(hass):
    class Client:
        def __init__(self, host):
            self.host = host

    info = QingpingDeviceInfo(
        model="cgllc.airm.cgs2",
        mac_address="",
        firmware_version="4.5.6",
    )
    entries = [
        MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "host": host,
                "token": "0" * 32,
                CONF_PULL_INTERVAL: 30,
            },
        )
        for host in ("192.0.2.1", "192.0.2.2")
    ]
    coordinators = [
        QingpingCoordinator(hass, entry, Client(entry.data["host"]), info)
        for entry in entries
    ]
    entities = [
        QingpingPropertySensor(coordinator, SENSORS[0])
        for coordinator in coordinators
    ]

    assert coordinators[0].device_unique_id == entries[0].entry_id
    assert coordinators[1].device_unique_id == entries[1].entry_id
    assert entities[0].unique_id != entities[1].unique_id
    assert entities[0].device_info["identifiers"] != (
        entities[1].device_info["identifiers"]
    )

    known_mac_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="aabbccddeeff",
        data={
            "host": "192.0.2.4",
            "token": "0" * 32,
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
    )
    assert QingpingCoordinator(
        hass,
        known_mac_entry,
        Client("192.0.2.4"),
        info,
    ).device_unique_id == "aabbccddeeff"

    host_identity_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="192.0.2.5",
        data={"host": "192.0.2.5", "token": "0" * 32},
    )
    late_mac_info = QingpingDeviceInfo(
        model="cgllc.airm.cgs2",
        mac_address="aa:bb:cc:dd:ee:05",
        firmware_version="4.5.6",
    )
    assert QingpingCoordinator(
        hass,
        host_identity_entry,
        Client("192.0.2.5"),
        late_mac_info,
    ).device_unique_id == host_identity_entry.entry_id


async def test_missing_mac_legacy_entity_unique_id_is_migrated(hass):
    class MaclessClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return {(3, 7): 23.0, (11, 1): ""}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={
            "host": "192.0.2.3",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    legacy = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "_temperature",
        suggested_object_id="legacy_temperature",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        MaclessClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    migrated = entity_registry.async_get(legacy.entity_id)
    assert migrated is not None
    assert migrated.unique_id == f"{entry.entry_id}_temperature"


async def test_transient_missing_mac_keeps_and_migrates_mac_identity(hass):
    class IntermittentMacClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return {(3, 7): 23.0, (11, 1): ""}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id="aabbccddeeff",
        data={
            "host": "192.0.2.6",
            "token": "0" * 32,
            "mac_address": "aa:bb:cc:dd:ee:ff",
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    unstable = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_temperature",
        suggested_object_id="unstable_temperature",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        IntermittentMacClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.device_unique_id == "aabbccddeeff"
    migrated = entity_registry.async_get(unstable.entity_id)
    assert migrated is not None
    assert migrated.unique_id == "aabbccddeeff_temperature"


async def test_late_mac_discovery_does_not_duplicate_device_registry(hass):
    class LateMacClient:
        mac_address = ""

        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address=self.mac_address,
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return {(3, 7): 23.0, (11, 1): ""}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Late MAC monitor",
        unique_id="192.0.2.65",
        data={
            "host": "192.0.2.65",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        LateMacClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)

        LateMacClient.mac_address = "aa:bb:cc:dd:ee:65"
        hass.config_entries.async_update_entry(
            entry,
            unique_id="aabbccddee65",
            data={**entry.data, "mac_address": "aa:bb:cc:dd:ee:65"},
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    devices = [
        device
        for device in dr.async_get(hass).devices.values()
        if entry.entry_id in device.config_entries
    ]
    assert len(devices) == 1
    assert devices[0].identifiers == {(DOMAIN, "aabbccddee65")}


async def test_device_registry_identity_migration_merges_an_existing_target(hass):
    class MacClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:64",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return {(3, 7): 23.0, (11, 1): ""}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Merged monitor",
        unique_id="aabbccddee64",
        data={
            "host": "192.0.2.64",
            "token": "0" * 32,
            "mac_address": "aa:bb:cc:dd:ee:64",
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    old_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
    )
    old_device = device_registry.async_update_device(
        old_device.id,
        name_by_user="Original custom device name",
    )
    stable_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "aabbccddee64")},
    )
    entity_registry = er.async_get(hass)
    stable_entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "aabbccddee64_temperature",
        suggested_object_id="stable_temperature",
        config_entry=entry,
        device_id=stable_device.id,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        MacClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    devices = [
        device
        for device in device_registry.devices.values()
        if entry.entry_id in device.config_entries
    ]
    assert len(devices) == 1
    assert devices[0].id == old_device.id
    assert devices[0].identifiers == {(DOMAIN, "aabbccddee64")}
    assert devices[0].name_by_user == "Original custom device name"
    assert entity_registry.async_get(stable_entity.entity_id).device_id == (
        old_device.id
    )


async def test_setup_refuses_a_different_device_at_the_configured_host(hass):
    class WrongDeviceClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:99",
                firmware_version="4.5.6",
            )

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id="aabbccddeeff",
        data={
            "host": "192.0.2.7",
            "token": "0" * 32,
            "mac_address": "aa:bb:cc:dd:ee:ff",
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        WrongDeviceClient,
    ), pytest.raises(ConfigEntryNotReady, match="does not match"):
        await async_setup_entry(hass, entry)

    assert entry.entry_id not in hass.data.get(DOMAIN, {})


async def test_platform_setup_failure_does_not_leak_a_live_coordinator(hass):
    class WorkingClient:
        def __init__(self, hass, host, token):
            self.host = host

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:77",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return {(3, 7): 23.0, (11, 1): ""}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id="aabbccddee77",
        data={
            "host": "192.0.2.77",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        WorkingClient,
    ), patch.object(
        hass.config_entries,
        "async_forward_entry_setups",
        side_effect=RuntimeError("platform setup failed"),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.entry_id not in hass.data.get(DOMAIN, {})


async def test_initial_alarm_omission_cleans_only_legacy_alarm_entities(hass):
    """A partial first poll must not preserve old sensor-based controls."""
    class InitiallyPartialClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.polls = 0

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:88",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            self.polls += 1
            if self.polls == 1:
                return {(3, 7): 23.0}
            return {
                (3, 7): 23.0,
                (11, 1): "1,73000,1,31,fdc366a5,;",
            }

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Partial monitor",
        unique_id="aabbccddee88",
        data={
            "host": "192.0.2.88",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    legacy_entries = [
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"aabbccddee88_alarm_1_{field}",
            suggested_object_id=f"legacy_alarm_1_{field}",
            config_entry=entry,
        )
        for field in ("enabled", "snooze", "time", "tone")
    ]
    current_switch = entity_registry.async_get_or_create(
        "switch",
        DOMAIN,
        "aabbccddee88_alarm_1_enabled",
        suggested_object_id="alarm_1_enabled",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        InitiallyPartialClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert all(
        entity_registry.async_get(item.entity_id) is None
        for item in legacy_entries
    )
    assert entity_registry.async_get(current_switch.entity_id) is not None
    assert hass.states.get(current_switch.entity_id) is None

    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(current_switch.entity_id).state == "on"
    alarm_entries = [
        item
        for item in er.async_entries_for_config_entry(
            entity_registry, entry.entry_id
        )
        if "_alarm_1_" in item.unique_id
    ]
    assert len(alarm_entries) == 5


async def test_malformed_initial_alarm_list_preserves_current_registry(hass):
    class InitiallyMalformedClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.polls = 0

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:66",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            self.polls += 1
            alarm_value = (
                "1,70000,1,31,fdc366a5,;"
                "2,BAD,1,31,fdc366a5,;"
                if self.polls == 1
                else (
                    "1,70000,1,31,fdc366a5,;"
                    "2,80000,1,31,fdc366a5,;"
                )
            )
            return {(3, 7): 23.0, (11, 1): alarm_value}

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Malformed monitor",
        unique_id="aabbccddee66",
        data={
            "host": "192.0.2.66",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    existing = entity_registry.async_get_or_create(
        "switch",
        DOMAIN,
        "aabbccddee66_alarm_2_enabled",
        suggested_object_id="custom_alarm_two",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        InitiallyMalformedClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entity_registry.async_get(existing.entity_id) is not None
    assert hass.states.get(existing.entity_id) is None

    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(existing.entity_id).state == "on"


async def test_config_entry_creates_local_coordinator_and_sensors(hass):
    clients = []

    class FakeLocalClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 1): 45,
                (3, 4): 8,
                (3, 5): 10,
                (3, 7): 23.4,
                (3, 8): 650,
                (3, 9): 120,
                (10, 2): 32,
                (11, 1): "1,81000,1,31,6e70b659,;",
            }
            self.writes = []
            self.property_reads = []
            self.fail_property_read_once = False
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:ff",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            return dict(self.properties)

        async def async_get_property(self, siid, piid):
            self.property_reads.append((siid, piid))
            if self.fail_property_read_once:
                self.fail_property_read_once = False
                raise DeviceException(
                    "byte indices must be integers or slices, not str"
                )
            return self.properties[(siid, piid)]

        async def async_set_property(self, siid, piid, value):
            self.writes.append((siid, piid, value))
            self.properties[(siid, piid)] = value

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Bedroom monitor",
        unique_id="aabbccddeeff",
        data={
            "host": "192.0.2.10",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    for field in ("enabled", "snooze", "time", "tone"):
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"aabbccddeeff_alarm_1_{field}",
            suggested_object_id=f"old_alarm_1_{field}",
            config_entry=entry,
        )
    legacy_delete_button = entity_registry.async_get_or_create(
        "button",
        DOMAIN,
        "aabbccddeeff_alarm_1_delete",
        suggested_object_id="old_alarm_1_delete",
        config_entry=entry,
    )

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        FakeLocalClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    states = hass.states.async_all("sensor")
    switches = hass.states.async_all("switch")
    times = hass.states.async_all("time")
    selects = hass.states.async_all("select")
    assert len(states) == 8
    assert len(switches) == 2
    assert len(times) == 1
    assert len(selects) == 1
    assert not hass.states.async_all("button")
    assert entity_registry.async_get(legacy_delete_button.entity_id) is None
    for field in ("enabled", "snooze", "time", "tone"):
        assert entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"aabbccddeeff_alarm_1_{field}"
        ) is None
    assert any(state.state == "23.4" for state in states)
    assert any(
        state.state == "Monday,Tuesday,Wednesday,Thursday,Friday"
        for state in states
    )

    enabled_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("enabled")
    )
    snooze_entity_id = next(
        state.entity_id for state in switches
        if state.entity_id.endswith("snooze")
    )
    time_entity_id = times[0].entity_id
    tone_entity_id = selects[0].entity_id
    assert hass.states.get(enabled_entity_id).state == "on"
    assert hass.states.get(snooze_entity_id).state == "off"
    assert "Alarm 1 (08:10) Enabled" in (
        hass.states.get(enabled_entity_id).attributes["friendly_name"]
    )
    assert hass.states.get(time_entity_id).state == "08:10:00"
    assert hass.states.get(tone_entity_id).state == "Lively Piano"

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": enabled_entity_id}, blocking=True)
    assert clients[0].property_reads == [(11, 1)]
    assert clients[0].writes[-1] == (
        11, 1, "1,81000,,31,6e70b659,;")
    assert hass.states.get(enabled_entity_id).state == "off"

    clients[0].fail_property_read_once = True
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": snooze_entity_id}, blocking=True)
    assert clients[0].writes[-1] == (
        11, 1, "1,81000,,31,6e70b659,1;")
    assert hass.states.get(snooze_entity_id).state == "on"

    await hass.services.async_call(
        "time",
        "set_value",
        {"entity_id": time_entity_id, "time": "09:20:00"},
        blocking=True,
    )
    assert clients[0].writes[-1] == (
        11, 1, "1,92000,,31,6e70b659,1;")
    assert hass.states.get(time_entity_id).state == "09:20:00"
    assert "Alarm 1 (09:20) Enabled" in (
        hass.states.get(enabled_entity_id).attributes["friendly_name"]
    )

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": tone_entity_id, "option": "Beep"},
        blocking=True,
    )
    assert clients[0].writes[-1] == (
        11, 1, "1,92000,,31,fdc366a5,1;")
    assert hass.states.get(tone_entity_id).state == "Beep"

    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_add_alarm({
        "time": "06:30:00",
        "weekdays": ["mon", "wed", "fri"],
        "tone": "fdc366a5",
        "enabled": True,
        "snooze": False,
    })
    assert result["type"].value == "abort"
    assert result["reason"] == "alarm_operation_successful"
    assert clients[0].writes[-1] == (
        11,
        1,
        "1,92000,,31,fdc366a5,1;2,63000,1,21,fdc366a5,;",
    )

    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_update_alarm({"alarm_id": "2"})
    assert result["step_id"] == "update_alarm_details"
    result = await flow.async_step_update_alarm_details({
        "time": "06:45:00",
        "weekdays": ["tue", "thu"],
        "tone": "Cuckoo",
        "enabled": False,
        "snooze": True,
    })
    assert result["type"].value == "abort"
    assert result["reason"] == "alarm_operation_successful"
    assert clients[0].writes[-1] == (
        11,
        1,
        "1,92000,,31,fdc366a5,1;2,64500,,10,ea2d4c02,1;",
    )

    # Entity labels follow visible alarm order while unique IDs continue to
    # use the stable firmware alarm ID. Reordering must update every label.
    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_reorder_alarm({
        "alarm_id": "2",
        "position": "1",
    })
    assert result["reason"] == "alarm_operation_successful"
    await hass.async_block_till_done()

    expected_labels = {
        ("switch", "_alarm_2_enabled"): "Alarm 1 (06:45) Enabled",
        ("switch", "_alarm_2_snooze"): "Alarm 1 (06:45) Snooze",
        ("time", "_alarm_2_time"): "Alarm 1 (06:45) Time",
        ("select", "_alarm_2_tone"): "Alarm 1 (06:45) Tone",
        ("sensor", "_alarm_2_weekdays"): "Alarm 1 (06:45) Weekdays",
        ("switch", "_alarm_1_enabled"): "Alarm 2 (09:20) Enabled",
    }
    for (domain, unique_id_suffix), expected_label in expected_labels.items():
        registry_entry = next(
            item
            for item in er.async_entries_for_config_entry(
                entity_registry, entry.entry_id
            )
            if item.domain == domain
            and item.unique_id.endswith(unique_id_suffix)
        )
        assert expected_label in hass.states.get(
            registry_entry.entity_id
        ).attributes["friendly_name"]

    alarm_2_entity_ids = {
        item.entity_id
        for item in er.async_entries_for_config_entry(
            entity_registry, entry.entry_id
        )
        if "_alarm_2_" in item.unique_id
    }
    assert len(alarm_2_entity_ids) == 5

    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_delete_alarm({
        "alarm_id": "2",
        CONFIRM_DELETE: True,
    })
    assert result["reason"] == "alarm_operation_successful"
    await hass.async_block_till_done()
    for entity_id in alarm_2_entity_ids:
        assert hass.states.get(entity_id) is None
        assert entity_registry.async_get(entity_id) is None

    # The device reuses the first available firmware ID. A newly added alarm
    # with ID 2 must get a fresh complete entity set after the old set was
    # removed, without requiring an integration reload.
    flow = OptionsFlowHandler(entry)
    flow.hass = hass
    result = await flow.async_step_add_alarm({
        "time": "05:50:00",
        "weekdays": [],
        "tone": "fdc366a5",
        "enabled": True,
        "snooze": False,
    })
    assert result["reason"] == "alarm_operation_successful"
    await hass.async_block_till_done()
    replacement_entries = [
        item
        for item in er.async_entries_for_config_entry(
            entity_registry, entry.entry_id
        )
        if "_alarm_2_" in item.unique_id
    ]
    assert len(replacement_entries) == 5
    assert all(
        hass.states.get(item.entity_id) is not None
        and hass.states.get(item.entity_id).state != "unavailable"
        for item in replacement_entries
    )


async def test_partial_refresh_after_alarm_toggle_preserves_all_alarms(hass):
    clients = []

    class PartialRefreshClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 7): 23.4,
                (11, 1): (
                    "1,70000,,31,fdc366a5,;"
                    "2,80000,1,31,6e70b659,;"
                ),
            }
            self.omit_alarms_once = False
            self.omit_alarms_always = False
            self.return_stale_after_write = False
            self.stale_alarm_value_once = None
            self.fail_after_next_write = False
            self.fail_verification_once = False
            self.stale_after_failed_verification = None
            self.return_alarm_only_once = False
            self.alarm_only_after_write = False
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:11",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            if self.fail_verification_once:
                self.fail_verification_once = False
                raise DeviceException("monitor busy after write")
            if self.stale_after_failed_verification is not None:
                result = dict(self.properties)
                result[(11, 1)] = self.stale_after_failed_verification
                self.stale_after_failed_verification = None
                return result
            if self.return_alarm_only_once:
                self.return_alarm_only_once = False
                return {(11, 1): self.properties[(11, 1)]}
            if self.stale_alarm_value_once is not None:
                result = dict(self.properties)
                result[(11, 1)] = self.stale_alarm_value_once
                self.stale_alarm_value_once = None
                return result
            if self.omit_alarms_once or self.omit_alarms_always:
                self.omit_alarms_once = False
                return {(3, 7): self.properties[(3, 7)]}
            return dict(self.properties)

        async def async_get_property(self, siid, piid):
            if self.stale_after_failed_verification is not None:
                value = self.stale_after_failed_verification
                self.stale_after_failed_verification = None
                return value
            if self.stale_alarm_value_once is not None:
                value = self.stale_alarm_value_once
                self.stale_alarm_value_once = None
                return value
            return self.properties[(siid, piid)]

        async def async_set_property(self, siid, piid, value):
            await asyncio.sleep(0)
            previous = self.properties.get((siid, piid))
            self.properties[(siid, piid)] = value
            if self.fail_after_next_write:
                self.fail_after_next_write = False
                self.fail_verification_once = True
                self.stale_after_failed_verification = previous
            elif self.return_stale_after_write:
                self.stale_alarm_value_once = previous
                self.return_stale_after_write = False
            elif self.alarm_only_after_write:
                self.return_alarm_only_once = True
            else:
                self.omit_alarms_once = True

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Bedroom monitor",
        unique_id="aabbccddee11",
        data={
            "host": "192.0.2.11",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        PartialRefreshClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    enabled_switches = {
        state.attributes["friendly_name"]: state.entity_id
        for state in hass.states.async_all("switch")
        if state.entity_id.endswith("enabled")
    }
    alarm_1 = next(
        entity_id for name, entity_id in enabled_switches.items()
        if "Alarm 1" in name
    )
    alarm_2 = next(
        entity_id for name, entity_id in enabled_switches.items()
        if "Alarm 2" in name
    )

    # Simulate a Mi Home change after the last HA poll. The HA mutation must
    # start from this fresh device value rather than its cached alarm list.
    clients[0].properties[(11, 1)] = (
        "1,70000,,31,fdc366a5,;2,81500,1,31,6e70b659,;"
    )

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": alarm_1}, blocking=True)

    assert clients[0].properties[(11, 1)] == (
        "1,70000,1,31,fdc366a5,;2,81500,1,31,6e70b659,;"
    )
    assert hass.states.get(alarm_1).state == "on"
    assert hass.states.get(alarm_2).state == "on"

    snooze_2 = next(
        state.entity_id for state in hass.states.async_all("switch")
        if state.entity_id.endswith("snooze")
        and "Alarm 2" in state.attributes["friendly_name"]
    )
    await asyncio.gather(
        hass.services.async_call(
            "switch", "turn_off", {"entity_id": alarm_1}, blocking=True),
        hass.services.async_call(
            "switch", "turn_on", {"entity_id": snooze_2}, blocking=True),
    )

    assert clients[0].properties[(11, 1)] == (
        "1,70000,,31,fdc366a5,;2,81500,1,31,6e70b659,1;"
    )
    assert hass.states.get(alarm_1).state == "off"
    assert hass.states.get(snooze_2).state == "on"

    coordinator = hass.data[DOMAIN][entry.entry_id]
    clients[0].fail_after_next_write = True
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": alarm_1}, blocking=True
    )
    assert hass.states.get(alarm_1).state == "on"
    assert coordinator.last_update_success is True

    # The next write may receive the pre-write alarm list once. It must apply
    # the pending guard before editing a different alarm, otherwise alarm 1 is
    # silently reverted while changing alarm 2.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": snooze_2}, blocking=True
    )
    assert clients[0].properties[(11, 1)] == (
        "1,70000,1,31,fdc366a5,;2,81500,1,31,6e70b659,;"
    )
    assert hass.states.get(alarm_1).state == "on"
    assert hass.states.get(snooze_2).state == "off"

    temperature = next(
        state.entity_id
        for state in hass.states.async_all("sensor")
        if state.state == "23.4"
    )
    clients[0].alarm_only_after_write = True
    for _ in range(4):
        await hass.services.async_call(
            "switch", "toggle", {"entity_id": alarm_1}, blocking=True
        )
    assert hass.states.get(temperature).state == "23.4"

    # Also change another alarm outside HA. The stale-response guard must use
    # the fresh pre-write device value, not the coordinator's older cache.
    clients[0].properties[(11, 1)] = (
        "1,70000,,31,ea2d4c02,;2,81500,1,31,6e70b659,1;"
    )
    clients[0].return_stale_after_write = True
    await hass.services.async_call(
        DOMAIN,
        "update_alarm",
        {"alarm_id": "2", "time": "07:00"},
        blocking=True,
    )
    assert clients[0].properties[(11, 1)] == (
        "1,70000,,31,ea2d4c02,;2,70000,1,31,6e70b659,1;"
    )
    assert coordinator.data[(11, 1)] == clients[0].properties[(11, 1)]

    with pytest.raises(Exception, match="at least one alarm field"):
        await hass.services.async_call(
            DOMAIN,
            "update_alarm",
            {"alarm_id": "2"},
            blocking=True,
        )

    writes_before = clients[0].properties[(11, 1)]
    with pytest.raises(Exception, match="alarm_id is required"):
        await hass.services.async_call(
            DOMAIN,
            "update_alarm",
            {"time": "07:00", "tone": "Cuckoo"},
            blocking=True,
        )
    assert clients[0].properties[(11, 1)] == writes_before

    clients[0].omit_alarms_always = True
    for _ in range(3):
        await coordinator.async_refresh()
    # An omitted alarm-list property is not an explicit empty alarm list.
    # Preserve the last known alarms instead of intermittently exposing them
    # as unavailable/unknown.
    assert hass.states.get(alarm_1).state == "off"
    clients[0].omit_alarms_always = False
    await coordinator.async_refresh()
    assert hass.states.get(alarm_1).state == "off"

    # A malformed response is another kind of omission, not an authoritative
    # deletion. It must not replace the last valid list or remove entities.
    valid_alarm_value = clients[0].properties[(11, 1)]
    clients[0].properties[(11, 1)] = "BROKEN;"
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.data[(11, 1)] == valid_alarm_value
    assert hass.states.get(alarm_1) is not None
    assert hass.states.get(alarm_2) is not None
    clients[0].properties[(11, 1)] = valid_alarm_value


async def test_json_alarm_protocol_is_preserved_on_toggle(hass):
    clients = []

    class JsonAlarmClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 7): 22.5,
                (11, 1): json.dumps({
                    "protocol": 1,
                    "alarms": [{
                        "local_id": 4,
                        "hhmmss": 73000,
                        "enabled": 1,
                        "repeat": "1,2,3,4,5",
                        "ringtone": "fdc366a5",
                        "delayable": 0,
                        "future_field": "keep",
                    }],
                }),
            }
            self.writes = []
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:22",
                firmware_version="4.5.6",
            )

        async def async_get_properties(self):
            return dict(self.properties)

        async def async_get_property(self, siid, piid):
            return self.properties[(siid, piid)]

        async def async_set_property(self, siid, piid, value):
            self.writes.append((siid, piid, value))
            self.properties[(siid, piid)] = value

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="JSON monitor",
        unique_id="aabbccddee22",
        data={
            "host": "192.0.2.22",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        JsonAlarmClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    enabled = next(
        state.entity_id
        for state in hass.states.async_all("switch")
        if state.entity_id.endswith("enabled")
    )
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": enabled}, blocking=True
    )

    written = json.loads(clients[0].writes[-1][2])
    assert written["protocol"] == 1
    assert written["alarms"][0]["enabled"] == 0
    assert written["alarms"][0]["future_field"] == "keep"


async def test_malformed_alarm_list_is_never_overwritten(hass):
    clients = []

    class MalformedAlarmClient:
        def __init__(self, hass, host, token):
            self.host = host
            self.properties = {
                (3, 7): 22.5,
                (11, 1): "1,73000,1,31,fdc366a5,;BROKEN;",
            }
            self.writes = []
            clients.append(self)

        async def async_info(self):
            return QingpingDeviceInfo(
                model="cgllc.airm.cgs2",
                mac_address="aa:bb:cc:dd:ee:33",
                firmware_version="4.3.1",
            )

        async def async_get_properties(self):
            return dict(self.properties)

        async def async_get_property(self, siid, piid):
            return self.properties[(siid, piid)]

        async def async_set_property(self, siid, piid, value):
            self.writes.append((siid, piid, value))

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Malformed monitor",
        unique_id="aabbccddee33",
        data={
            "host": "192.0.2.33",
            "token": "0" * 32,
            CONF_PULL_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.qingping_air_monitor_2.QingpingLocalClient",
        MalformedAlarmClient,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    enabled = next(
        state.entity_id
        for state in hass.states.async_all("switch")
        if state.entity_id.endswith("enabled")
    )
    with pytest.raises(Exception, match="invalid alarm list"):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": enabled}, blocking=True
        )
    assert clients[0].writes == []
