"""Switches: Fan keep (fan while idle) and Boost heat (secondary heaters on now)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_SECONDARY, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    entities: list[SwitchEntity] = [FanKeepSwitch(entry)]
    boost = f"{entry.entry_id}_boost_heat"
    if entry.options.get(CONF_SECONDARY):
        entities.append(BoostHeatSwitch(entry, boost))
    else:
        # No heaters to boost (any more): don't leave a dead switch behind.
        reg = er.async_get(hass)
        if old := reg.async_get_entity_id("switch", DOMAIN, boost):
            reg.async_remove(old)
    async_add_entities(entities)


class FanKeepSwitch(SwitchEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "fan_keep"
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        self._shared = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_fan_keep"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            value = last.state == "on"
        elif self._shared.legacy_fan_keep is not None:
            value = self._shared.legacy_fan_keep
        else:
            value = True
        self._shared.fan_keep = value
        self.async_on_remove(self._shared.listen(self.async_write_ha_state))
        # Tell the climate (it may have started with the default).
        self._shared.set_fan_keep(value)

    @property
    def is_on(self) -> bool:
        return self._shared.fan_keep

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._shared.set_fan_keep(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._shared.set_fan_keep(False)


class BoostHeatSwitch(SwitchEntity):
    """Run the secondary heaters now; the climate turns it off again by itself."""

    _attr_has_entity_name = True
    _attr_translation_key = "boost_heat"
    _attr_icon = "mdi:radiator"
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, unique_id: str) -> None:
        self._shared = entry.runtime_data
        self._attr_unique_id = unique_id
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._shared.listen_boost(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self._shared.boost

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._shared.request_boost(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._shared.request_boost(False)
