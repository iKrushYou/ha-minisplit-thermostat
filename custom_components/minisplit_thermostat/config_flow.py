"""Config flow for Mini-split Thermostat."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_AWAY_HIGH, CONF_AWAY_LOW, CONF_BAND, CONF_COOL_DRIVE, CONF_FREEZE_OFF,
    CONF_FREEZE_ON, CONF_HEAT_DRIVE, CONF_MAX_TEMP, CONF_MIN_CYCLE, CONF_MIN_TEMP,
    CONF_DRY, CONF_DRY_MIN_COOL, CONF_DRY_MINUTES, CONF_DRY_SPEED,
    CONF_APPROACH, CONF_APPROACH_ZONE, CONF_SENSOR_OFFSET, CONF_BOOST_HOURS, CONF_BOOST_STOP, CONF_FAN_SELECT, CONF_REMOTE_SYNC, CONF_SEC_START, CONF_SEC_STOP, CONF_SECONDARY,
    CONF_SENSOR, CONF_SPEED_MAP, CONF_UNIT, DEFAULTS,
    DOMAIN,
)
from .speed import parse_speed_map, resolve


def _num(lo, hi, step=1.0, unit=None):
    cfg = {"min": lo, "max": hi, "step": step, "mode": selector.NumberSelectorMode.BOX}
    if unit:
        cfg["unit_of_measurement"] = unit
    return selector.NumberSelector(selector.NumberSelectorConfig(**cfg))


def _tuning_schema(
    cur: dict[str, Any], shown: list[str] | None = None, tu: str = "°F"
) -> vol.Schema:
    g = lambda k: cur.get(k, DEFAULTS[k])  # noqa: E731
    fan_sel = {"suggested_value": cur.get(CONF_FAN_SELECT)} if cur.get(CONF_FAN_SELECT) else {}
    return vol.Schema(
        {
            vol.Optional(CONF_FAN_SELECT, description=fan_sel): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="select")
            ),
            vol.Optional(
                CONF_SPEED_MAP, description={"suggested_value": g(CONF_SPEED_MAP)}
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            vol.Required(CONF_HEAT_DRIVE, default=g(CONF_HEAT_DRIVE)): _num(50, 95, 1, tu),
            vol.Required(CONF_COOL_DRIVE, default=g(CONF_COOL_DRIVE)): _num(55, 90, 1, tu),
            vol.Required(CONF_SENSOR_OFFSET, default=g(CONF_SENSOR_OFFSET)): _num(-10, 10, 0.1, tu),
            vol.Required(CONF_BAND, default=g(CONF_BAND)): _num(0, 5, 0.5, tu),
            vol.Required(CONF_MIN_CYCLE, default=g(CONF_MIN_CYCLE)): _num(0, 60, 1, "min"),
            vol.Required(CONF_APPROACH, default=g(CONF_APPROACH)): selector.BooleanSelector(),
            vol.Required(CONF_APPROACH_ZONE, default=g(CONF_APPROACH_ZONE)): _num(0.5, 10, 0.5, tu),
            vol.Required(CONF_FREEZE_ON, default=g(CONF_FREEZE_ON)): _num(32, 60, 1, tu),
            vol.Required(CONF_FREEZE_OFF, default=g(CONF_FREEZE_OFF)): _num(35, 65, 1, tu),
            vol.Required(CONF_AWAY_LOW, default=g(CONF_AWAY_LOW)): _num(40, 70, 1, tu),
            vol.Required(CONF_AWAY_HIGH, default=g(CONF_AWAY_HIGH)): _num(70, 95, 1, tu),
            vol.Required(CONF_MIN_TEMP, default=g(CONF_MIN_TEMP)): _num(40, 70, 1, tu),
            vol.Required(CONF_MAX_TEMP, default=g(CONF_MAX_TEMP)): _num(70, 95, 1, tu),
            vol.Required(CONF_REMOTE_SYNC, default=g(CONF_REMOTE_SYNC)): selector.BooleanSelector(),
            vol.Optional(
                CONF_SECONDARY, description={"suggested_value": cur.get(CONF_SECONDARY) or []}
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["switch", "input_boolean", "climate"], multiple=True)
            ),
            vol.Required(CONF_SEC_START, default=g(CONF_SEC_START)): _num(1, 30, 0.5, tu),
            vol.Required(CONF_SEC_STOP, default=g(CONF_SEC_STOP)): _num(0, 29, 0.5, tu),
            vol.Required(CONF_BOOST_STOP, default=g(CONF_BOOST_STOP)): _num(0, 5, 0.5, tu),
            vol.Required(CONF_BOOST_HOURS, default=g(CONF_BOOST_HOURS)): _num(0.5, 12, 0.5, "h"),
            vol.Required(CONF_DRY, default=g(CONF_DRY)): selector.BooleanSelector(),
            vol.Required(CONF_DRY_MIN_COOL, default=g(CONF_DRY_MIN_COOL)): _num(1, 120, 1, "min"),
            vol.Required(CONF_DRY_MINUTES, default=g(CONF_DRY_MINUTES)): _num(1, 120, 1, "min"),
            vol.Required(CONF_DRY_SPEED, default=g(CONF_DRY_SPEED)): (
                selector.SelectSelector(selector.SelectSelectorConfig(
                    options=list(dict.fromkeys([*(shown or []), g(CONF_DRY_SPEED)])),
                    mode=selector.SelectSelectorMode.DROPDOWN,
                ))
                if shown else selector.TextSelector()
            ),
        }
    )


def _raw_speeds(hass: HomeAssistant, unit: str, fan_select: str | None) -> list[str]:
    if fan_select:
        s = hass.states.get(fan_select)
        return list(s.attributes.get("options") or []) if s else []
    s = hass.states.get(unit)
    return list(s.attributes.get("fan_modes") or []) if s else []


def _shown(raw: list[str], speed_map: str) -> list[str]:
    """Fan speeds the thermostat shows for this unit and mapping."""
    try:
        pairs = parse_speed_map(speed_map or "")
    except ValueError:
        return []
    if not pairs:
        return raw
    return [s for s, u in pairs if not raw or resolve(u, raw)]


def _check(
    hass: HomeAssistant, data: dict[str, Any], unit: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate the form; also store an empty speed map when the field was cleared."""
    errors: dict[str, str] = {}
    placeholders = {"speeds": "", "problem": ""}
    data[CONF_SPEED_MAP] = data.get(CONF_SPEED_MAP, "") or ""
    raw = _raw_speeds(hass, unit, data.get(CONF_FAN_SELECT))
    placeholders["speeds"] = ", ".join(raw) or "none found"
    try:
        pairs = parse_speed_map(data[CONF_SPEED_MAP])
    except ValueError as err:
        errors[CONF_SPEED_MAP] = "speed_map_format"
        placeholders["problem"] = str(err)
    else:
        missing = [u for _, u in pairs if raw and resolve(u, raw) is None]
        if missing:
            errors[CONF_SPEED_MAP] = "speed_map_unknown"
            placeholders["problem"] = ", ".join(missing)
    if data[CONF_FREEZE_OFF] <= data[CONF_FREEZE_ON]:
        errors[CONF_FREEZE_OFF] = "freeze_order"
    if data[CONF_AWAY_HIGH] <= data[CONF_AWAY_LOW]:
        errors[CONF_AWAY_HIGH] = "away_order"
    data[CONF_SECONDARY] = list(data.get(CONF_SECONDARY) or [])
    if CONF_SPEED_MAP not in errors and data.get(CONF_DRY_SPEED):
        shown = _shown(raw, data[CONF_SPEED_MAP])
        match = next((x for x in shown if x.lower() == data[CONF_DRY_SPEED].lower()), None)
        if match:
            data[CONF_DRY_SPEED] = match
        elif shown:
            errors[CONF_DRY_SPEED] = "dry_speed_unknown"
            placeholders["problem"] = ", ".join(shown)
    if data[CONF_SEC_STOP] >= data[CONF_SEC_START]:
        errors[CONF_SEC_STOP] = "secondary_order"
    if data[CONF_MAX_TEMP] <= data[CONF_MIN_TEMP]:
        errors[CONF_MAX_TEMP] = "range_order"
    return errors, placeholders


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
        ph = {"speeds": ", ".join(_raw_speeds(self.hass, self._data[CONF_UNIT], None)), "problem": ""}
        if user_input is not None:
            errors, ph = _check(self.hass, user_input, self._data[CONF_UNIT])
            if not errors:
                return self.async_create_entry(
                    title=self._data[CONF_NAME], data=self._data, options=user_input
                )
        shown = _shown(
            _raw_speeds(self.hass, self._data[CONF_UNIT], (user_input or {}).get(CONF_FAN_SELECT)),
            (user_input or {}).get(CONF_SPEED_MAP, DEFAULTS[CONF_SPEED_MAP]),
        )
        return self.async_show_form(
            step_id="tuning", data_schema=_tuning_schema(
                user_input or {}, shown, self.hass.config.units.temperature_unit
            ), errors=errors,
            description_placeholders=ph,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MiniSplitThermostatOptionsFlow()


class MiniSplitThermostatOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors: dict[str, str] = {}
        unit = self.config_entry.data[CONF_UNIT]
        cur = dict(self.config_entry.options)
        ph = {"speeds": ", ".join(_raw_speeds(self.hass, unit, cur.get(CONF_FAN_SELECT))), "problem": ""}
        if user_input is not None:
            errors, ph = _check(self.hass, user_input, unit)
            if not errors:
                return self.async_create_entry(data=user_input)
            cur = user_input
        shown = _shown(
            _raw_speeds(self.hass, unit, cur.get(CONF_FAN_SELECT)),
            cur.get(CONF_SPEED_MAP, DEFAULTS[CONF_SPEED_MAP]),
        )
        return self.async_show_form(
            step_id="init", data_schema=_tuning_schema(cur, shown, self.hass.config.units.temperature_unit), errors=errors,
            description_placeholders=ph,
        )
