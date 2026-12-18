"""Diagnostic entities: what the thermostat decided, learned and is tuned to."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


class DebugEntity(Entity):
    """Reads one value the climate publishes to the shared debug dict."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry, key: str, name: str, icon: str | None = None) -> None:
        self._shared = entry.runtime_data
        self._key = key
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_debug_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def _value(self) -> Any:
        return self._shared.debug.get(self._key)

    @property
    def available(self) -> bool:
        return bool(self._shared.debug)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._shared.debug_listen(self.async_write_ha_state))
