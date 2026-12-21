"""Diagnostic binary sensors (see debug.py)."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .debug import DebugEntity

BINARY = [
    ("approach_active", "Soft approach active", "mdi:thermostat-auto"),
    ("secondary_heat_active", "Secondary heat active", "mdi:radiator"),
    ("boost_heat", "Boost heat active", "mdi:radiator"),
    ("learning_paused", "Learning paused", "mdi:school-outline"),
    ("dry_cycle_active", "Dry cycle active", "mdi:water-off-outline"),
    ("freeze_guard", "Freeze guard active", "mdi:snowflake-alert"),
    ("away", "Away", "mdi:account-arrow-right"),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(DebugBinary(entry, *b) for b in BINARY)


class DebugBinary(DebugEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        v = self._value
        return None if v is None else bool(v)
