"""Lifecycle management for entities derived from the alarm list."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .cgs2 import CGS2_PROP_ALARMS, parse_cgs2_alarms
from .coordinator import QingpingCoordinator

AlarmEntityFactory = Callable[[str], Iterable[Entity]]


def setup_alarm_entity_manager(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: QingpingCoordinator,
    async_add_entities: AddEntitiesCallback,
    entity_factory: AlarmEntityFactory,
) -> None:
    """Add and remove complete entity sets as alarm IDs change."""
    entities_by_alarm_id: dict[str, list[Entity]] = {}
    entity_registry = er.async_get(hass)

    async def remove_entities(entities: list[Entity]) -> None:
        for entity in entities:
            entity_id = entity.entity_id
            await entity.async_remove(force_remove=True)
            if entity_id and entity_registry.async_get(entity_id) is not None:
                entity_registry.async_remove(entity_id)

    @callback
    def sync_alarm_entities() -> None:
        alarm_ids = [
            alarm.alarm_id
            for alarm in parse_cgs2_alarms(
                coordinator.data.get(CGS2_PROP_ALARMS, "")
            )
        ]
        current_alarm_ids = set(alarm_ids)
        for removed_alarm_id in (
            entities_by_alarm_id.keys() - current_alarm_ids
        ):
            removed_entities = entities_by_alarm_id.pop(removed_alarm_id)
            hass.async_create_task(
                remove_entities(removed_entities),
                f"Remove Qingping alarm {removed_alarm_id} entities",
            )

        new_entities: list[Entity] = []
        for alarm_id in alarm_ids:
            if alarm_id in entities_by_alarm_id:
                continue
            alarm_entities = list(entity_factory(alarm_id))
            entities_by_alarm_id[alarm_id] = alarm_entities
            new_entities.extend(alarm_entities)
        if new_entities:
            async_add_entities(new_entities)

    sync_alarm_entities()
    entry.async_on_unload(
        coordinator.async_add_listener(sync_alarm_entities)
    )
