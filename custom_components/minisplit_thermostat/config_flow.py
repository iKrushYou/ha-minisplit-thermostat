"""Config flow for Mini-split Thermostat."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AWAY_HIGH, CONF_AWAY_LOW, CONF_BAND, CONF_COOL_DRIVE, CONF_FREEZE_OFF,
    CONF_FREEZE_ON, CONF_HEAT_DRIVE, CONF_MAX_TEMP, CONF_MIN_CYCLE, CONF_MIN_TEMP,
    CONF_FAN_SELECT, CONF_REMOTE_SYNC, CONF_SENSOR, CONF_UNIT, DEFAULTS, DOMAIN,
)


def _num(lo, hi, step=1.0, unit=None):
    cfg = {"min": lo, "max": hi, "step": step, "mode": selector.NumberSelectorMode.BOX}
    if unit:
        cfg["unit_of_measurement"] = unit
    return selector.NumberSelector(selector.NumberSelectorConfig(**cfg))


def _tuning_schema(cur: dict[str, Any]) -> vol.Schema:
    g = lambda k: cur.get(k, DEFAULTS[k])  # noqa: E731
    fan_sel = {"suggested_value": cur.get(CONF_FAN_SELECT)} if cur.get(CONF_FAN_SELECT) else {}
    return vol.Schema(
        {
            vol.Optional(CONF_FAN_SELECT, description=fan_sel): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="select")
            ),
            vol.Required(CONF_HEAT_DRIVE, default=g(CONF_HEAT_DRIVE)): _num(50, 95),
            vol.Required(CONF_COOL_DRIVE, default=g(CONF_COOL_DRIVE)): _num(55, 90),
            vol.Required(CONF_BAND, default=g(CONF_BAND)): _num(0, 5, 0.5),
            vol.Required(CONF_MIN_CYCLE, default=g(CONF_MIN_CYCLE)): _num(0, 60, 1, "min"),
            vol.Required(CONF_FREEZE_ON, default=g(CONF_FREEZE_ON)): _num(32, 60),
            vol.Required(CONF_FREEZE_OFF, default=g(CONF_FREEZE_OFF)): _num(35, 65),
            vol.Required(CONF_AWAY_LOW, default=g(CONF_AWAY_LOW)): _num(40, 70),
            vol.Required(CONF_AWAY_HIGH, default=g(CONF_AWAY_HIGH)): _num(70, 95),
            vol.Required(CONF_MIN_TEMP, default=g(CONF_MIN_TEMP)): _num(40, 70),
            vol.Required(CONF_MAX_TEMP, default=g(CONF_MAX_TEMP)): _num(70, 95),
            vol.Required(CONF_REMOTE_SYNC, default=g(CONF_REMOTE_SYNC)): selector.BooleanSelector(),
        }
    )


def _check(data: dict[str, Any]) -> dict[str, str]:
    errors = {}
    if data[CONF_FREEZE_OFF] <= data[CONF_FREEZE_ON]:
        errors[CONF_FREEZE_OFF] = "freeze_order"
    if data[CONF_AWAY_HIGH] <= data[CONF_AWAY_LOW]:
        errors[CONF_AWAY_HIGH] = "away_order"
    if data[CONF_MAX_TEMP] <= data[CONF_MIN_TEMP]:
        errors[CONF_MAX_TEMP] = "range_order"
    return errors


class MiniSplitThermostatConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_UNIT])
            self._abort_if_unique_id_configured()
            if user_input[CONF_UNIT] == user_input[CONF_SENSOR]:
                errors[CONF_SENSOR] = "same_entity"
            else:
                self._data = user_input
                return await self.async_step_tuning()
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): selector.TextSelector(),
                vol.Required(CONF_UNIT): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="climate")
                ),
                vol.Required(CONF_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="temperature")
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_tuning(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check(user_input)
            if not errors:
                return self.async_create_entry(
                    title=self._data[CONF_NAME], data=self._data, options=user_input
                )
        return self.async_show_form(
            step_id="tuning", data_schema=_tuning_schema(user_input or {}), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MiniSplitThermostatOptionsFlow()


class MiniSplitThermostatOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check(user_input)
            if not errors:
                return self.async_create_entry(data=user_input)
        cur = user_input or dict(self.config_entry.options)
        return self.async_show_form(step_id="init", data_schema=_tuning_schema(cur), errors=errors)
