"""Fan keep switch: run the unit's fan while the thermostat is idle."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([FanKeepSwitch(entry)])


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
