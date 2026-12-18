"""Mini-split Thermostat: wraps a mini-split and drives it from a room sensor."""
from __future__ import annotations

from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant


class Shared:
    """State shared by the entry's climate and Fan keep switch."""

    def __init__(self) -> None:
        self.fan_keep = True
        # Set by the climate when it restores a 0.1.x state that kept fan keep in
        # its fan mode; the switch takes it if it has no state of its own yet.
        self.legacy_fan_keep: bool | None = None
        self._listeners: list[Callable[[], None]] = []
        # Debug values from the climate (see climate.debug_values), for the diagnostic
        # sensors; they listen through debug_listen.
        self.debug: dict = {}
        self._debug_listeners: list[Callable[[], None]] = []

    def listen(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def debug_listen(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._debug_listeners.append(cb)
        return lambda: self._debug_listeners.remove(cb)

    def set_debug(self, values: dict) -> None:
        if values == self.debug:
            return
        self.debug = values
        for cb in list(self._debug_listeners):
            cb()

    def set_fan_keep(self, value: bool) -> None:
        self.fan_keep = value
        for cb in list(self._listeners):
            cb()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    entry.runtime_data = Shared()
    entry.runtime_data.temp_unit = hass.config.units.temperature_unit
    # Climate first: it may hand an old fan-keep setting to the switch.
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.CLIMATE])
    await hass.config_entries.async_forward_entry_setups(
        entry, [Platform.SWITCH, Platform.SENSOR, Platform.BINARY_SENSOR]
    )
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(
        entry, [Platform.CLIMATE, Platform.SWITCH, Platform.SENSOR, Platform.BINARY_SENSOR]
    )
