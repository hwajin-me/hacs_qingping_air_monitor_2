"""Package contract tests for the local-only integration."""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
COMPONENT = ROOT / "custom_components" / "qingping_air_monitor_2"


def test_manifest_is_local_polling_only():
    manifest = json.loads((COMPONENT / "manifest.json").read_text())

    assert manifest["domain"] == "qingping_air_monitor_2"
    assert manifest["name"] == "Qingping Air Monitor 2"
    assert manifest["integration_type"] == "device"
    assert manifest["iot_class"] == "local_polling"
    assert manifest["requirements"] == ["python-miio==0.5.12"]
    assert "dependencies" not in manifest
    assert "zeroconf" not in manifest


def test_only_supported_entity_platforms_are_shipped():
    platform_names = {
        path.stem
        for path in COMPONENT.glob("*.py")
        if path.stem not in {
            "__init__",
            "alarm_entity_manager",
            "cgs2",
            "config_flow",
            "const",
            "coordinator",
            "local_client",
        }
    }

    assert platform_names == {"select", "sensor", "switch", "time"}


def test_cloud_transport_code_is_not_shipped():
    assert not (COMPONENT / "miot").exists()
    forbidden = (
        "MIoTOauth",
        "miot_cloud",
        "oauth_redirect",
        "cloud_server",
        "paho.mqtt",
        "_miot-central",
    )
    for path in COMPONENT.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".json", ".yaml"}:
            continue
        text = path.read_text(encoding="utf-8")
        for value in forbidden:
            assert value not in text, f"{value!r} remains in {path}"


def test_alarm_services_are_declared_with_local_host():
    services = (COMPONENT / "services.yaml").read_text()

    assert "add_alarm:" in services
    assert "delete_alarm:" not in services
    assert "update_alarm:" in services
    assert "host:" in services
    assert "did:" not in services
