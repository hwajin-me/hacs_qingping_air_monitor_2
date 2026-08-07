"""Package-level regression tests for the dedicated integration contract."""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
COMPONENT = ROOT / "custom_components" / "qingping_air_monitor_2"


def test_manifest_is_dedicated_and_local_first():
    manifest = json.loads((COMPONENT / "manifest.json").read_text())

    assert manifest["domain"] == "qingping_air_monitor_2"
    assert manifest["name"] == "Qingping Air Monitor 2"
    assert manifest["integration_type"] == "device"
    assert manifest["iot_class"] == "local_push"


def test_only_sensor_platform_is_shipped():
    platform_names = {
        path.stem
        for path in COMPONENT.glob("*.py")
        if path.stem not in {"__init__", "cgs2", "config_flow"}
    }

    assert platform_names == {"sensor"}


def test_runtime_files_have_no_legacy_domain_identifiers():
    forbidden = (
        "custom_components/xiaomi_home",
        "custom_components.xiaomi_home",
        "ha.xiaomi_home",
        "xiaomi_home_error",
    )

    for path in COMPONENT.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".json", ".yaml"}:
            continue
        text = path.read_text(encoding="utf-8")
        for value in forbidden:
            assert value not in text, f"{value!r} remains in {path}"


def test_notification_translation_keys_match_runtime_code():
    catalog = json.loads(
        (COMPONENT / "miot" / "i18n" / "en.json").read_text()
    )
    client = catalog["miot"]["client"]
    source = (COMPONENT / "miot" / "miot_client.py").read_text()

    for key in (
        "qingping_air_monitor_2_error_title",
        "qingping_air_monitor_2_error",
    ):
        assert key in client
        assert f"miot.client.{key}" in source


def test_alarm_services_are_declared():
    services = (COMPONENT / "services.yaml").read_text()

    assert "add_alarm:" in services
    assert "delete_alarm:" in services
    assert "update_alarm:" in services

