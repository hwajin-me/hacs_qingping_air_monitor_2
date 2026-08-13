"""Verify the custom component inside the Home Assistant container."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys

from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.helpers import config_validation as cv
import voluptuous_serialize

CONFIG_ROOT = Path("/config")
COMPONENT_ROOT = CONFIG_ROOT / "custom_components" / "qingping_air_monitor_2"
DOMAIN = "qingping_air_monitor_2"


def main() -> None:
    sys.path.insert(0, str(CONFIG_ROOT))

    manifest = json.loads((COMPONENT_ROOT / "manifest.json").read_text())
    assert manifest["domain"] == DOMAIN
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "local_polling"

    component = importlib.import_module(f"custom_components.{DOMAIN}")
    config_flow = importlib.import_module(f"custom_components.{DOMAIN}.config_flow")
    constants = importlib.import_module(f"custom_components.{DOMAIN}.const")
    importlib.import_module(f"custom_components.{DOMAIN}.select")
    importlib.import_module(f"custom_components.{DOMAIN}.sensor")
    importlib.import_module(f"custom_components.{DOMAIN}.switch")
    importlib.import_module(f"custom_components.{DOMAIN}.time")

    assert component.DOMAIN == DOMAIN
    assert constants.MODEL == "cgllc.airm.cgs2"
    assert {platform.value for platform in constants.PLATFORMS} == {
        "select",
        "sensor",
        "switch",
        "time",
    }

    schema = config_flow._connection_schema({})
    fields = {str(field) for field in schema.schema}
    assert fields == {CONF_NAME, CONF_HOST, CONF_TOKEN, "pull_interval"}

    alarm_schema = config_flow._alarm_details_schema({})
    serialized = voluptuous_serialize.convert(
        alarm_schema, custom_serializer=cv.custom_serializer
    )
    selectors = {
        field["name"]: field["selector"] for field in serialized
    }
    assert selectors["time"] == {"time": {}}
    assert selectors["weekdays"]["select"]["multiple"] is True
    assert selectors["tone"]["select"]["mode"] == "dropdown"
    assert selectors["enabled"] == {"boolean": {}}
    assert selectors["snooze"] == {"boolean": {}}

    print("Qingping Air Monitor 2 component verification passed")


if __name__ == "__main__":
    main()
