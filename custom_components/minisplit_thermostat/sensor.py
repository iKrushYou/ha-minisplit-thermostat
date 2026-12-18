"""Diagnostic sensors (see debug.py)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .debug import DebugEntity

# key, name, icon, numeric
SENSORS = [
    ("room_error", "Room error", "mdi:delta", True),
    ("room_raw", "Room reading (raw)", "mdi:thermometer", True),
    ("room_corrected", "Room reading (corrected)", "mdi:thermometer-check", True),
    ("unit_setpoint", "Unit setpoint", "mdi:thermostat", True),
    ("unit_temperature", "Unit reading", "mdi:thermometer-lines", True),
    ("approach_setpoint", "Soft approach setpoint", "mdi:thermostat-auto", True),
    ("approach_p", "Soft approach P term", "mdi:alpha-p-box-outline", True),
    ("approach_i", "Soft approach I term", "mdi:alpha-i-box-outline", True),
    ("unit_bias_heat", "Learned unit offset (heat)", "mdi:school-outline", True),
    ("unit_bias_cool", "Learned unit offset (cool)", "mdi:school-outline", True),
    ("learned_coast_heat", "Learned coast (heat)", "mdi:school-outline", True),
    ("learned_coast_cool", "Learned coast (cool)", "mdi:school-outline", True),
    ("last_overshoot", "Last overshoot", "mdi:chart-bell-curve", True),
    ("last_decision", "Last decision", "mdi:message-text-outline", False),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(DebugSensor(entry, *s) for s in SENSORS)


class DebugSensor(DebugEntity, SensorEntity):
    def __init__(self, entry: ConfigEntry, key: str, name: str, icon: str, numeric: bool) -> None:
        super().__init__(entry, key, name, icon)
        if numeric:
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = entry.runtime_data.temp_unit
            self._attr_suggested_display_precision = 1

    @property
    def native_value(self) -> Any:
        v = self._value
        if isinstance(v, str):
            return v[:255]
        return v

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._key == "last_decision":
            return {"tuning": self._shared.debug.get("tuning")}
        return None
