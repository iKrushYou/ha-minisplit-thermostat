"""Climate entity for Mini-split Thermostat.

The wrapper owns the room target. It never hands that target to the unit: it reads the
room sensor and switches the unit between full heat (setpoint heat_drive), full cool
(setpoint cool_drive) and idle (fan only while the Fan keep switch is on, otherwise
off), with a hysteresis band and a minimum time between switches. Fan mode is the
unit's fan speed, taken from a fan-speed select entity if one is set, else from the
unit's own fan modes.

Optional secondary heaters (baseboard relays) are "Boost heat". They come on by
themselves when the gap to the heating target passes the start gap and go off when it
shrinks to the stop gap. Boost can also be turned on by hand (runs to near the target,
for a limited time). Turning it off by hand keeps it off until the room is back within
the stop gap or the thermostat stops heating; freeze protection still applies. The
wrapper only turns off heaters it turned on, except for its safety rules.

Dry mode (dehumidify), for units that have it, runs the unit's own dry mode until the
mode is changed; the room target isn't used.

Dry cycle: when a cooling or Dry run of at least the set time ends, the unit runs fan-only at
the dry speed for the set length, even if the thermostat was turned off, so the coil
dries. Heating or renewed cooling cancels it.
"""
from __future__ import annotations

import logging
import math
from functools import partial
import time
from datetime import timedelta
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    CONF_NAME,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AWAY_HIGH, CONF_AWAY_LOW, CONF_BAND, CONF_COOL_DRIVE, CONF_FREEZE_OFF,
    CONF_FREEZE_ON, CONF_HEAT_DRIVE, CONF_MAX_TEMP, CONF_MIN_CYCLE, CONF_MIN_TEMP,
    CONF_DRY, CONF_DRY_MIN_COOL, CONF_DRY_MINUTES, CONF_DRY_SPEED,
    CONF_APPROACH, CONF_APPROACH_ZONE, CONF_SENSOR_OFFSET, APPROACH_I_MAX, APPROACH_KI, APPROACH_KP,
    APPROACH_WRITE_S, BIAS_ALPHA, BIAS_SAMPLE_S, COAST_ALPHA, COAST_MAX, COAST_WATCH_S,
    CONF_BOOST_HOURS, CONF_BOOST_STOP, CONF_FAN_SELECT, CONF_REMOTE_SYNC, CONF_SEC_START, CONF_SEC_STOP, CONF_SECONDARY,
    CONF_SPEED_MAP, CONF_SENSOR, CONF_UNIT, DEFAULT_HIGH, DEFAULT_LOW,
    DEFAULT_TARGET, DEFAULTS, DOMAIN, LEGACY_FAN_MODES, OWN_CHANGE_WINDOW_S, PRESET_AWAY, PRESET_NONE,
    RECENT_MODE_CHANGE_S, SECONDARY_MAX_ROOM, SECONDARY_MIN_S, SENSOR_STALE_S, SETPOINT_DELAY_S,
    OWN_REPORT_S,
    TICK_INTERVAL_S,
)

from .speed import nearest_shown, parse_speed_map, resolve, speed_order

_LOGGER = logging.getLogger(__name__)

MODES = [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL, HVACMode.HEAT_COOL, HVACMode.FAN_ONLY]
# Dry (dehumidify) is offered only for units that have it (see hvac_modes).
ALL_MODES = [*MODES, HVACMode.DRY]
UNIT_DRIVABLE = {"off", "heat", "cool", "fan_only", "dry"}
# Unit modes (set with the remote) and the thermostat mode they become. Units call
# their own auto mode "auto" or "heat_cool".
UNIT_MODE_MAP = {
    "off": HVACMode.OFF, "heat": HVACMode.HEAT, "cool": HVACMode.COOL,
    "fan_only": HVACMode.FAN_ONLY, "auto": HVACMode.HEAT_COOL, "heat_cool": HVACMode.HEAT_COOL,
    "dry": HVACMode.DRY,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([MiniSplitThermostat(hass, entry)])


PUSH_RETRIES = 6
# Treat the dry cycle's commands as reported after this long, even without a match.
DRY_CONFIRM_S = 60


def _close(a: float | None, b: float) -> bool:
    """Setpoints match; units working in Celsius report Fahrenheit a little off."""
    return a is not None and abs(a - b) < 0.75


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None



COMPRESSOR_MODES = ("heat", "cool", "dry")  # min-cycle applies when leaving these
WET_MODES = ("cool", "dry")  # these wet the coil, so a dry cycle follows them

class MiniSplitThermostat(ClimateEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "minisplit"
    _attr_should_poll = False
    _attr_preset_modes = [PRESET_NONE, PRESET_AWAY]
    # The climate pop-up has no slot for an extra on/off, so Fan keep is also offered
    # as the swing mode (labelled "Fan keep" by the translations). It mirrors the
    # Fan keep switch.
    _attr_swing_modes = ["on", "off"]
    # Same for Boost heat, in the horizontal swing slot (only with secondary heaters).
    _attr_swing_horizontal_modes = ["on", "off"]
    _attr_target_temperature_step = 1.0
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._entry = entry
        self._unit: str = entry.data[CONF_UNIT]
        self._sensor: str = entry.data[CONF_SENSOR]
        opts = {**DEFAULTS, **entry.options}
        self._offset = float(opts[CONF_SENSOR_OFFSET])  # added to every room reading
        self._heat_drive = float(opts[CONF_HEAT_DRIVE])
        self._cool_drive = float(opts[CONF_COOL_DRIVE])
        self._band = float(opts[CONF_BAND])
        self._min_cycle_s = float(opts[CONF_MIN_CYCLE]) * 60
        self._freeze_on = float(opts[CONF_FREEZE_ON])
        self._freeze_off = float(opts[CONF_FREEZE_OFF])
        self._away_low = float(opts[CONF_AWAY_LOW])
        self._away_high = float(opts[CONF_AWAY_HIGH])
        self._remote_sync = bool(opts[CONF_REMOTE_SYNC])
        self._fan_select: str | None = opts.get(CONF_FAN_SELECT) or None
        try:
            self._speed_map = parse_speed_map(opts[CONF_SPEED_MAP])
        except ValueError as err:
            _LOGGER.error("Ignoring the fan speed mapping: %s", err)
            self._speed_map = []
        self._sec: list[str] = list(opts.get(CONF_SECONDARY) or [])
        if self._sec:
            self._attr_supported_features |= ClimateEntityFeature.SWING_HORIZONTAL_MODE
        self._sec_start = float(opts[CONF_SEC_START])
        self._sec_stop = float(opts[CONF_SEC_STOP])
        self._sec_owned: set[str] = set()  # heaters we turned on
        self._sec_changed = float("-inf")  # monotonic time we last switched them
        self._sec_decision = "not configured" if not self._sec else "idle"
        self._sec_ran = float("-inf")  # monotonic time they last ran (see _learning_paused)
        # Boost heat by hand: secondary heaters on now, whatever the gap.
        self._boost_s = float(opts[CONF_BOOST_HOURS]) * 3600
        self._boost_stop = float(opts[CONF_BOOST_STOP])
        self._boost_until: float | None = None  # wall time it ends by itself; None: off
        self._boost_start = False  # heaters still have to be turned on for it
        self._boost_ended = False  # it just ended: its heaters still have to go off
        self._boost_result: str | None = None
        self._boost_held = False  # turned off by hand: don't come on by itself
        self._dry = bool(opts[CONF_DRY])
        self._dry_min_cool_s = float(opts[CONF_DRY_MIN_COOL]) * 60
        self._dry_s = float(opts[CONF_DRY_MINUTES]) * 60
        self._dry_speed = str(opts[CONF_DRY_SPEED])
        self._approach = bool(opts[CONF_APPROACH])
        self._zone = float(opts[CONF_APPROACH_ZONE])
        # Learned: unit reading minus room, per mode; post-cutoff overshoot, per mode.
        self._bias: dict[str, float | None] = {"heat": None, "cool": None}
        self._bias_ts = 0.0
        self._coast: dict[str, float] = {"heat": 0.0, "cool": 0.0}
        self._last_overshoot: float | None = None
        self._coast_watch: dict[str, Any] | None = None
        self._integral = 0.0
        self._i_ts: float | None = None   # monotonic time of the last integral step
        self._approach_on: str | None = None  # mode being modulated now
        self._approach_sp: float | None = None
        self._approach_p: float | None = None
        self._approach_i: float | None = None
        self._last_sp_write = float("-inf")
        self._cool_since: float | None = None  # wall time the unit started cooling
        self._dry_until = 0.0  # wall time the dry cycle ends
        self._dry_was_active = False
        self._last_cool_min: float | None = None
        self._dry_started = 0.0
        # The unit has reported the dry cycle's mode and speed; after that, any other
        # change to the unit is someone using the remote, which cancels the cycle.
        self._dry_confirmed = False
        self._dry_result: str | None = None
        self._seen_fan_keep: bool | None = None
        self._shared = entry.runtime_data
        self._attr_min_temp = float(opts[CONF_MIN_TEMP])
        self._attr_max_temp = float(opts[CONF_MAX_TEMP])
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data[CONF_NAME],
            manufacturer="Mini-split Thermostat",
            model="Room-sensor wrapper",
        )
        self._attr_temperature_unit = hass.config.units.temperature_unit

        self._attr_hvac_mode = HVACMode.OFF
        self._target = DEFAULT_TARGET  # the Heat or Cool target as set
        self._attr_target_temperature = DEFAULT_TARGET  # as reported (see _publish)
        self._low = DEFAULT_LOW  # the Heat/Cool range as set
        self._high = DEFAULT_HIGH
        self._attr_target_temperature_low = DEFAULT_LOW  # as reported (see _publish)
        self._attr_target_temperature_high = DEFAULT_HIGH
        self._attr_fan_mode: str | None = None
        self._attr_preset_mode = PRESET_NONE
        self._pre_away: dict[str, Any] | None = None
        # Mode and target from just before the last mode change, and when it changed.
        # A scene sets the mode first and the preset right after; Away uses these so it
        # remembers what was set before the scene ran.
        self._mode_before: tuple[str, float] | None = None
        self._mode_changed_at = 0.0

        self._room_t: float | None = None
        self._freeze = False
        self._last_cmd = 0.0  # monotonic time of our last command to the unit
        self._last_switch = 0.0  # monotonic time the unit last changed mode
        self._decision = "starting"
        self._busy = False
        self._again = False
        self._push_unsub = None
        self._last_want: str | None = None  # unit mode we last asked for

    def _publish(self) -> None:
        """Reported low/high: the range in Heat/Cool, else following the single target.

        HomeKit (and Apple's Home app) shows the heating threshold in Heat and the
        cooling threshold in Cool, so those must be the target there.
        """
        t, mode = self._target, self._attr_hvac_mode
        low, high = self._low, self._high
        if mode == HVACMode.HEAT:
            low, high = t, max(high, t)
        elif mode == HVACMode.COOL:
            low, high = min(low, t), t
        self._attr_target_temperature_low = low
        self._attr_target_temperature_high = high
        # Home Assistant shows the two range handles only without a single target.
        self._attr_target_temperature = None if mode == HVACMode.HEAT_COOL else t

    @property
    def _boost_on(self) -> bool:
        """The Boost heat switch: on by hand, or the heaters running by themselves."""
        return self._boost_until is not None or bool(self._sec_owned)

    @callback
    def async_write_ha_state(self) -> None:
        self._publish()
        self._shared.set_boost(self._boost_on)
        super().async_write_ha_state()
        if self.hass is not None:
            self._shared.set_debug(self.debug_values())

    def _room_error(self) -> float | None:
        """Target minus room for what the thermostat is holding to (0 inside a range)."""
        t, m = self._room_t, self._attr_hvac_mode
        if t is None:
            return None
        if m in (HVACMode.HEAT, HVACMode.COOL):
            return round(self._target - t, 2)
        if m == HVACMode.HEAT_COOL:
            if t < self._low:
                return round(self._low - t, 2)
            if t > self._high:
                return round(self._high - t, 2)
            return 0.0
        return None

    def debug_values(self) -> dict[str, Any]:
        unit = self.hass.states.get(self._unit)
        ua = unit.attributes if unit else {}
        on = self._approach_on is not None
        return {
            "room_error": self._room_error(),
            "room_raw": self._raw_room(),
            "room_corrected": self._room_t,
            "unit_setpoint": _f(ua.get(ATTR_TEMPERATURE)),
            "unit_temperature": _f(ua.get("current_temperature")),
            "approach_setpoint": self._approach_sp if on else None,
            "approach_p": self._approach_p if on else None,
            "approach_i": self._approach_i if on else None,
            "unit_bias_heat": self._bias["heat"],
            "unit_bias_cool": self._bias["cool"],
            "learned_coast_heat": self._coast["heat"],
            "learned_coast_cool": self._coast["cool"],
            "last_overshoot": self._last_overshoot,
            "last_decision": self._decision,
            "approach_active": on,
            "secondary_heat_active": bool(self._sec_owned),
            "boost_heat": self._boost_on,
            "learning_paused": self._learning_paused(),
            "dry_cycle_active": self._dry_active(),
            "freeze_guard": self._freeze,
            "away": self._attr_preset_mode == PRESET_AWAY,
            "tuning": {
                "sensor_offset": self._offset,
                "soft_approach": self._approach, "approach_zone": self._zone,
                "kp": APPROACH_KP, "ki_per_hour": APPROACH_KI, "i_max": APPROACH_I_MAX,
                "band": self._band, "heat_drive": self._heat_drive, "cool_drive": self._cool_drive,
                "min_cycle_minutes": self._min_cycle_s / 60,
                "freeze_on": self._freeze_on, "freeze_off": self._freeze_off,
                "away_low": self._away_low, "away_high": self._away_high,
                "secondary_heaters": self._sec, "secondary_start_gap": self._sec_start,
                "secondary_stop_gap": self._sec_stop, "boost_stop_gap": self._boost_stop,
                "boost_hours": self._boost_s / 3600, "dry_cycle": self._dry,
                "dry_min_cool_minutes": self._dry_min_cool_s / 60,
                "dry_minutes": self._dry_s / 60, "dry_fan_speed": self._dry_speed,
            },
        }

    def _cancel_push(self) -> None:
        if self._push_unsub is not None:
            self._push_unsub()
            self._push_unsub = None

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_push()
        if owned := [e for e in self._sec_owned if self._is_on(e)]:
            _LOGGER.info("%s: unloading, secondary heat off: %s", self.entity_id, owned)
            await self._switch(owned, False)
        await super().async_will_remove_from_hass()

    # ---------------------------------------------------------------- lifecycle
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            if last.state in ALL_MODES:
                self._attr_hvac_mode = HVACMode(last.state)
            a = last.attributes
            for attr, name in (
                (ATTR_TEMPERATURE, "_target"),
                # The single target, also saved while in Heat/Cool.
                ("single_target", "_target"),
                (ATTR_TARGET_TEMP_LOW, "_low"),
                (ATTR_TARGET_TEMP_HIGH, "_high"),
                # 0.3.3+: the Heat/Cool range as set (the reported low/high follow
                # the single target in Heat and Cool).
                ("range_low", "_low"),
                ("range_high", "_high"),
            ):
                if (v := _f(a.get(attr))) is not None:
                    setattr(self, name, v)
            if a.get("fan_modes") == LEGACY_FAN_MODES and a.get("fan_mode") in LEGACY_FAN_MODES:
                # 0.1.x kept fan keep in the fan mode: hand it to the switch.
                self._shared.legacy_fan_keep = a["fan_mode"] == "on"
            elif isinstance(a.get("fan_mode"), str):
                modes = self.fan_modes
                if not modes:
                    # The unit or select isn't loaded yet (startup): keep it as saved.
                    self._attr_fan_mode = a["fan_mode"]
                else:
                    # Match case-insensitively (the speed source may have changed);
                    # no match leaves it to be taken from the unit.
                    self._attr_fan_mode = next(
                        (m for m in modes if m.lower() == a["fan_mode"].lower()), None
                    )
            if a.get("preset_mode") in self._attr_preset_modes:
                self._attr_preset_mode = a["preset_mode"]
            if isinstance(a.get("pre_away"), dict):
                self._pre_away = a["pre_away"]
            if (u := _f(a.get("dry_cycle_until_ts"))) is not None and u > dt_now_ts():
                self._dry_until = u
                self._dry_was_active = self._dry
            if (c := _f(a.get("cool_session_start_ts"))) is not None:
                self._cool_since = c
            self._last_cool_min = _f(a.get("last_cool_session_minutes"))
            if isinstance(a.get("dry_cycle_last_result"), str):
                self._dry_result = a["dry_cycle_last_result"]
            for m in ("heat", "cool"):
                if (b := _f(a.get(f"unit_bias_{m}"))) is not None:
                    # Learned against the room as corrected then; shift to today's offset.
                    was = _f(a.get("sensor_offset")) or 0.0
                    self._bias[m] = round(b + was - self._offset, 2)
                if (c := _f(a.get(f"learned_coast_{m}"))) is not None:
                    self._coast[m] = max(0.0, min(COAST_MAX, c))
            self._last_overshoot = _f(a.get("last_overshoot"))
            if isinstance(a.get("secondary_heat_on"), list):
                self._sec_owned = {e for e in a["secondary_heat_on"] if e in self._sec}
            if self._sec and (u := _f(a.get("boost_heat_until_ts"))) is not None:
                if u > dt_now_ts():
                    self._boost_until, self._boost_start = u, True
                else:
                    self._boost_ended = True
            self._boost_held = bool(self._sec) and a.get("boost_heat_held") is True
        else:
            # First start: take the unit's current mode so nothing changes abruptly.
            unit = self.hass.states.get(self._unit)
            if unit is not None and unit.state in UNIT_MODE_MAP:
                self._attr_hvac_mode = UNIT_MODE_MAP[unit.state]
            if unit is not None and (t := _f(unit.attributes.get(ATTR_TEMPERATURE))) is not None:
                if self._attr_min_temp <= t <= self._attr_max_temp:
                    self._target = t

        if self._attr_fan_mode is None:
            self._attr_fan_mode = self._unit_speed()

        self._room_t = self._read_sensor()
        unit = self.hass.states.get(self._unit)
        if self._dry_active():
            self._dry_confirmed = unit is not None and unit.state == "fan_only"
        if unit is None or unit.state not in WET_MODES:
            self._cool_since = None
        elif self._cool_since is None:
            self._cool_since = unit.last_changed.timestamp()
        if unit is not None and unit.state in COMPRESSOR_MODES:
            # Only a running compressor needs its minimum run; last_changed is the
            # conservative guess at when it started.
            self._last_switch = time.monotonic() - max(
                0.0, (dt_now_ts() - unit.last_changed.timestamp())
            )

        self.async_on_remove(
            async_track_state_change_event(self.hass, [self._sensor], self._on_sensor)
        )
        self.async_on_remove(
            async_track_state_change_event(self.hass, [self._unit], self._on_unit)
        )
        if self._fan_select:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._fan_select], self._on_speed
                )
            )
        self.async_on_remove(self._shared.listen(self._on_fan_keep))
        self._shared.request_boost = self.async_set_boost
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._on_tick, timedelta(seconds=TICK_INTERVAL_S)
            )
        )
        # Let other integrations finish starting before the first decision.
        self.async_on_remove(async_call_later(self.hass, 10, self._on_tick))

    # ---------------------------------------------------------------- properties
    def _raw_modes(self) -> list[str]:
        """The unit's own fan speeds, slowest to fastest."""
        if self._fan_select:
            s = self.hass.states.get(self._fan_select)
            modes = list(s.attributes.get("options") or []) if s else []
        else:
            s = self.hass.states.get(self._unit)
            modes = list(s.attributes.get("fan_modes") or []) if s else []
        return speed_order(modes)

    @property
    def fan_modes(self) -> list[str]:
        raw = self._raw_modes()
        if not self._speed_map:
            return raw
        if not raw:  # not loaded yet
            return [shown for shown, _ in self._speed_map]
        return [shown for shown, unit in self._speed_map if resolve(unit, raw)]

    def _to_raw(self, shown: str) -> str | None:
        raw = self._raw_modes()
        if not self._speed_map:
            return resolve(shown, raw) or shown
        unit = next((u for s, u in self._speed_map if s == shown), None)
        return resolve(unit, raw) if unit else None

    def _to_shown(self, raw: str | None) -> str | None:
        if raw is None or not self._speed_map:
            return raw
        return nearest_shown(raw, self._speed_map, self._raw_modes())

    def _unit_speed(self) -> str | None:
        """The unit's current speed, as shown (mapped)."""
        return self._to_shown(self._raw_speed())

    def _raw_speed(self) -> str | None:
        if self._fan_select:
            s = self.hass.states.get(self._fan_select)
            return s.state if s and s.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN) else None
        s = self.hass.states.get(self._unit)
        return s.attributes.get("fan_mode") if s else None

    @property
    def hvac_modes(self) -> list[HVACMode]:
        unit = self.hass.states.get(self._unit)
        has_dry = unit is not None and "dry" in (unit.attributes.get("hvac_modes") or [])
        # A restored Dry stays listed while the unit is still loading.
        return ALL_MODES if has_dry or self._attr_hvac_mode == HVACMode.DRY else MODES

    @property
    def swing_mode(self) -> str:
        return "on" if self._shared.fan_keep else "off"

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        if swing_mode not in self._attr_swing_modes:
            raise ValueError(f"Unsupported fan keep value {swing_mode}")
        self._shared.set_fan_keep(swing_mode == "on")

    @property
    def swing_horizontal_mode(self) -> str:
        return "on" if self._boost_on else "off"

    async def async_set_swing_horizontal_mode(self, swing_horizontal_mode: str) -> None:
        # Choosing the current value again (a scene does) must not restart the 3 hours.
        if swing_horizontal_mode != self.swing_horizontal_mode:
            await self.async_set_boost(swing_horizontal_mode == "on")

    @property
    def current_temperature(self) -> float | None:
        return self._room_t

    @property
    def available(self) -> bool:
        return self.hass.states.get(self._unit) is not None

    @property
    def hvac_action(self) -> HVACAction | None:
        unit = self.hass.states.get(self._unit)
        if unit is None or unit.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        if self._attr_hvac_mode == HVACMode.OFF and unit.state == "off":
            return HVACAction.OFF
        if unit.state == "fan_only" and self._attr_hvac_mode != HVACMode.FAN_ONLY:
            # Fan keep or the dry cycle: idle as a thermostat (HomeKit shows a
            # running fan as "Cooling").
            return HVACAction.IDLE
        return {
            "heat": HVACAction.HEATING,
            "cool": HVACAction.COOLING,
            "fan_only": HVACAction.FAN,
            "dry": HVACAction.DRYING,
        }.get(unit.state, HVACAction.IDLE)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        unit = self.hass.states.get(self._unit)
        return {
            "unit_entity": self._unit,
            "sensor_entity": self._sensor,
            "sensor_offset": self._offset,
            "sensor_raw": self._raw_room(),
            "unit_mode": unit.state if unit else None,
            "single_target": self._target,
            "range_low": self._low,
            "range_high": self._high,
            "unit_setpoint": unit.attributes.get(ATTR_TEMPERATURE) if unit else None,
            "freeze_guard": self._freeze,
            "fan_keep": self._shared.fan_keep,
            "unit_fan_speed": self._raw_speed(),
            "last_decision": self._decision,
            "dry_cycle_active": self._dry_active(),
            "dry_cycle_until": (
                dt_util.as_local(dt_util.utc_from_timestamp(self._dry_until)).isoformat()
                if self._dry_active() else None
            ),
            "dry_cycle_until_ts": self._dry_until if self._dry_active() else None,
            "cool_session_start_ts": self._cool_since,
            "last_cool_session_minutes": self._last_cool_min,
            "dry_cycle_last_result": self._dry_result,
            "soft_approach": self._approach,
            "approach_active": self._approach_on is not None,
            "approach_setpoint": self._approach_sp if self._approach_on else None,
            "unit_bias_heat": self._bias["heat"],
            "unit_bias_cool": self._bias["cool"],
            "learned_coast_heat": self._coast["heat"],
            "learned_coast_cool": self._coast["cool"],
            "last_overshoot": self._last_overshoot,
            "secondary_heaters": self._sec,
            "secondary_heat_active": bool(self._sec_owned),
            "secondary_heat_on": sorted(self._sec_owned),
            "secondary_heat_decision": self._sec_decision,
            "boost_heat": self._boost_on,
            "boost_heat_source": (
                "manual" if self._boost_until is not None
                else "auto" if self._sec_owned else None
            ),
            "boost_heat_held": self._boost_held,
            "boost_heat_until": (
                dt_util.as_local(dt_util.utc_from_timestamp(self._boost_until)).isoformat()
                if self._boost_until else None
            ),
            "boost_heat_until_ts": self._boost_until,
            "boost_heat_last_result": self._boost_result,
            "learning_paused": self._learning_paused(),
            "pre_away": self._pre_away,
            "pre_away_mode": (self._pre_away or {}).get("hvac_mode"),
            "pre_away_target": (self._pre_away or {}).get("target"),
            "pre_away_low": (self._pre_away or {}).get("low"),
            "pre_away_high": (self._pre_away or {}).get("high"),
        }

    # ---------------------------------------------------------------- user commands
    def _change_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == self._attr_hvac_mode:
            return
        self._mode_before = (str(self._attr_hvac_mode), self._target)
        self._mode_changed_at = time.monotonic()
        self._attr_hvac_mode = hvac_mode
        if self._attr_preset_mode == PRESET_AWAY:
            # Picking a mode while Away leaves Away; the saved state is dropped.
            self._attr_preset_mode = PRESET_NONE
            self._pre_away = None

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self.hvac_modes:
            raise ValueError(f"Unsupported mode {hvac_mode}")
        self._cancel_dry(f"thermostat mode set to {hvac_mode}")
        self._change_mode(HVACMode(hvac_mode))
        self.async_write_ha_state()
        await self._control(user=True)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        self._cancel_dry("thermostat target changed")
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            self._change_mode(HVACMode(mode))
        lo, hi = self._attr_min_temp, self._attr_max_temp
        clamp = lambda v: max(lo, min(hi, float(v)))  # noqa: E731
        mode = self._attr_hvac_mode
        if (t := kwargs.get(ATTR_TEMPERATURE)) is not None:
            self._target = clamp(t)
        elif mode == HVACMode.HEAT and (t := kwargs.get(ATTR_TARGET_TEMP_LOW)) is not None:
            # HomeKit sets Heat through the heating threshold.
            self._target = clamp(t)
        elif mode == HVACMode.COOL and (t := kwargs.get(ATTR_TARGET_TEMP_HIGH)) is not None:
            self._target = clamp(t)
        if mode not in (HVACMode.HEAT, HVACMode.COOL):
            # In Heat and Cool the reported low/high follow the target; don't let
            # them overwrite the Heat/Cool range.
            if (t := kwargs.get(ATTR_TARGET_TEMP_LOW)) is not None:
                self._low = clamp(t)
            if (t := kwargs.get(ATTR_TARGET_TEMP_HIGH)) is not None:
                self._high = clamp(t)
        if self._low > self._high:
            self._low, self._high = (
                self._high,
                self._low,
            )
        self.async_write_ha_state()
        await self._control(user=True)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if fan_mode not in self.fan_modes:
            raise ValueError(f"Unsupported fan mode {fan_mode}")
        self._cancel_dry(f"thermostat fan speed set to {fan_mode}")
        self._attr_fan_mode = fan_mode
        self.async_write_ha_state()
        unit = self.hass.states.get(self._unit)
        if unit is not None and unit.state not in ("off", STATE_UNAVAILABLE, STATE_UNKNOWN):
            await self._push_speed()

    async def _push_speed(self) -> None:
        """Set the unit's fan speed to the chosen fan mode, if it differs."""
        shown = self._attr_fan_mode
        unit = self.hass.states.get(self._unit)
        if self._dry_active() and unit is not None and unit.state == "fan_only":
            shown = self._dry_shown() or shown
        if shown is None:
            return
        want = self._to_raw(shown)
        if want is None or want == self._raw_speed():
            return
        if self._fan_select:
            await self._call("select", "select_option", {ATTR_ENTITY_ID: self._fan_select, "option": want})
        else:
            await self._call("climate", "set_fan_mode", {ATTR_ENTITY_ID: self._unit, "fan_mode": want})

    @callback
    def _on_fan_keep(self) -> None:
        # The first report is the switch restoring itself at startup, not a change.
        if self._seen_fan_keep is not None and self._seen_fan_keep != self._shared.fan_keep:
            self._cancel_dry("Fan keep changed")
        self._seen_fan_keep = self._shared.fan_keep
        self.async_write_ha_state()
        self.hass.async_create_task(self._control(user=True))

    @callback
    def _on_speed(self, event: Event[EventStateChangedData]) -> None:
        old: State | None = event.data["old_state"]
        new: State | None = event.data["new_state"]
        external = (
            old is not None and new is not None and new.state != old.state
            and self._dry_override(f"fan speed {new.state}")
        )
        if (
            self._remote_sync
            and old is not None
            and new is not None
            and new.state != old.state
            and old.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            and (external or time.monotonic() - self._last_cmd >= OWN_CHANGE_WINDOW_S)
            and (shown := self._to_shown(new.state)) is not None
        ):
            # Speed changed with the remote or the unit's app: follow it (the nearest
            # shown speed when that unit speed isn't mapped).
            self._attr_fan_mode = shown
        self.async_write_ha_state()
        if external:
            self.hass.async_create_task(self._control(user=True))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == self._attr_preset_mode:
            return
        self._cancel_dry(f"preset set to {preset_mode}")
        if preset_mode == PRESET_AWAY:
            mode, target = str(self._attr_hvac_mode), self._target
            if (
                self._mode_before is not None
                and self._attr_hvac_mode == HVACMode.HEAT_COOL
                and time.monotonic() - self._mode_changed_at < RECENT_MODE_CHANGE_S
            ):
                mode, target = self._mode_before
            self._pre_away = {
                "hvac_mode": mode,
                "target": target,
                "low": self._low,
                "high": self._high,
            }
            self._attr_hvac_mode = HVACMode.HEAT_COOL
            self._low = self._away_low
            self._high = self._away_high
        elif preset_mode == PRESET_NONE:
            if self._pre_away:
                self._attr_hvac_mode = HVACMode(self._pre_away["hvac_mode"])
                if (t := _f(self._pre_away.get("target"))) is not None:
                    self._target = t
                self._low = float(self._pre_away["low"])
                self._high = float(self._pre_away["high"])
            self._pre_away = None
        else:
            raise ValueError(f"Unsupported preset {preset_mode}")
        self._attr_preset_mode = preset_mode
        self.async_write_ha_state()
        await self._control(user=True)

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT_COOL)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    # ---------------------------------------------------------------- events
    def _read_sensor(self) -> float | None:
        raw = self._raw_room()
        return None if raw is None else round(raw + self._offset, 2)

    def _raw_room(self) -> float | None:
        """The sensor's own reading, before the offset."""
        s = self.hass.states.get(self._sensor)
        return _f(s.state) if s is not None else None

    @callback
    def _on_sensor(self, event: Event[EventStateChangedData]) -> None:
        self._room_t = self._read_sensor()
        self.async_write_ha_state()
        self.hass.async_create_task(self._control(user=False))

    async def _on_tick(self, _now: Any = None) -> None:
        self._room_t = self._read_sensor()
        await self._control(user=False)

    @callback
    def _on_unit(self, event: Event[EventStateChangedData]) -> None:
        old: State | None = event.data["old_state"]
        new: State | None = event.data["new_state"]
        gone = (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if new is not None and old is not None and new.state != old.state:
            if old.state not in gone and new.state not in gone:
                # A real mode change (not the unit dropping off and coming back).
                self._last_switch = time.monotonic()
            if new.state in WET_MODES:
                if old.state not in WET_MODES:  # cool <-> dry is one session
                    self._cool_since = dt_now_ts()
            elif old.state in WET_MODES and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                self._end_cool()
        external = False
        if (
            old is not None and new is not None
            and STATE_UNAVAILABLE not in (old.state, new.state)
            and STATE_UNKNOWN not in (old.state, new.state)
        ):
            changes = []
            if new.state != old.state:
                changes.append(f"mode {new.state}")
            if not self._fan_select and new.attributes.get("fan_mode") != old.attributes.get("fan_mode"):
                changes.append(f"fan {new.attributes.get('fan_mode')}")
            nt0 = _f(new.attributes.get(ATTR_TEMPERATURE))
            if nt0 != _f(old.attributes.get(ATTR_TEMPERATURE)):
                changes.append(f"setpoint {nt0}")
            if changes and self._dry_override(" / ".join(changes)):
                external = True
                if self._remote_sync and not self._fan_select and any(c.startswith("fan ") for c in changes):
                    if (shown := self._to_shown(new.attributes.get("fan_mode"))) is not None:
                        self._attr_fan_mode = shown
        self.async_write_ha_state()
        if (
            not self._remote_sync
            or old is None
            or new is None
            or old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            or (time.monotonic() - self._last_cmd < OWN_CHANGE_WINDOW_S and not external)
        ):
            if external:
                self.hass.async_create_task(self._control(user=True))
            return
        # A change we didn't make: someone used the remote or the unit's own app.
        if new.state != old.state and new.state in UNIT_MODE_MAP:
            mode = UNIT_MODE_MAP[new.state]
            _LOGGER.info("%s: unit mode changed outside HA to %s", self.entity_id, new.state)
            self._attr_hvac_mode = mode
            if self._attr_preset_mode == PRESET_AWAY:
                self._attr_preset_mode = PRESET_NONE
                self._pre_away = None
            self._decision = f"remote set mode {mode}"
            self.async_write_ha_state()
            self.hass.async_create_task(self._control(user=True))
            return
        nt = _f(new.attributes.get(ATTR_TEMPERATURE))
        ot = _f(old.attributes.get(ATTR_TEMPERATURE))
        if (
            nt is not None
            and nt != ot
            and new.state in ("heat", "cool")
            and self._attr_hvac_mode in (HVACMode.HEAT, HVACMode.COOL)
        ):
            nt = max(self._attr_min_temp, min(self._attr_max_temp, nt))
            _LOGGER.info("%s: unit setpoint changed outside HA to %s", self.entity_id, nt)
            self._target = nt
            self._decision = f"remote set target {nt}"
            self.async_write_ha_state()
            self.hass.async_create_task(self._control(user=True))
        elif external:
            self.hass.async_create_task(self._control(user=True))

    # ---------------------------------------------------------------- control
    # ---------------------------------------------------------------- dry cycle
    def _dry_active(self) -> bool:
        return self._dry and dt_now_ts() < self._dry_until

    def _dry_shown(self) -> str | None:
        """The dry cycle's fan speed as shown, if the unit has it."""
        dry = next((m for m in self.fan_modes if m.lower() == self._dry_speed.lower()), None)
        return dry if dry and self._to_raw(dry) else None

    def _cancel_dry(self, why: str) -> bool:
        """Stop a running dry cycle; it won't resume after a restart."""
        if not self._dry_active():
            return False
        self._dry_until = 0.0
        self._dry_confirmed = False
        self._dry_result = f"cancelled: {why}"
        _LOGGER.info("%s: dry cycle %s", self.entity_id, self._dry_result)
        return True

    def _dry_override(self, what: str) -> bool:
        """A unit change during a dry cycle. True if it was someone else's (cycle cancelled).

        Changes before the unit has reported the cycle's own mode and speed are the unit
        catching up with our commands (slow units report late or in steps).
        """
        if not self._dry_active():
            return False
        if not self._dry_confirmed:
            unit = self.hass.states.get(self._unit)
            want = self._to_raw(self._dry_shown()) if self._dry_shown() else None
            if (
                unit is not None and unit.state == "fan_only"
                and (want is None or self._raw_speed() == want)
            ) or dt_now_ts() - self._dry_started > DRY_CONFIRM_S:
                self._dry_confirmed = True
            return False
        return self._cancel_dry(f"unit changed by remote ({what})")

    def _cool_long_enough(self) -> bool:
        return (
            self._dry
            and self._cool_since is not None
            and dt_now_ts() - self._cool_since >= self._dry_min_cool_s
        )

    def _end_cool(self) -> None:
        """The unit stopped cooling: start a dry cycle if it cooled long enough."""
        if self._cool_since is None:
            return
        self._last_cool_min = round((dt_now_ts() - self._cool_since) / 60, 1)
        if self._cool_long_enough():
            self._dry_until = dt_now_ts() + self._dry_s
            self._dry_started = dt_now_ts()
            self._dry_confirmed = False
            self._dry_result = "running"
            _LOGGER.info("%s: cooled %s min, dry cycle for %s min", self.entity_id,
                         self._last_cool_min, int(self._dry_s / 60))
        self._cool_since = None

    def _want(self, umode: str) -> str:
        """What the unit should be doing now, dry cycle included."""
        want = self._want_base(umode)
        if want in COMPRESSOR_MODES:
            if want != umode or umode not in WET_MODES:
                # Heating, cooling again or dehumidifying: no dry cycle.
                self._cancel_dry(
                    {"heat": "heating", "cool": "cooling again", "dry": "dehumidifying"}[want]
                )
            return want
        if want in ("off", "fan_only") and (
            self._dry_active() or (umode in WET_MODES and self._cool_long_enough())
        ):
            return "fan_only"
        return want

    def _drying_now(self, umode: str, want: str) -> bool:
        return want == "fan_only" and (
            self._dry_active() or (umode in WET_MODES and self._cool_long_enough())
        )

    def _want_base(self, umode: str) -> str:
        """What the unit should be doing now, before the dry cycle."""
        mode, t, band = self._attr_hvac_mode, self._room_t, self._band
        idle = "fan_only" if self._shared.fan_keep else "off"
        if t is None:
            return "off" if mode == HVACMode.OFF else umode
        self._freeze = mode != HVACMode.HEAT and (
            t < self._freeze_on or (umode == "heat" and t < self._freeze_off)
        )
        if self._freeze:
            return "heat"
        if mode == HVACMode.OFF:
            return "off"
        if mode == HVACMode.FAN_ONLY:
            return "fan_only"
        if mode == HVACMode.DRY:
            return "dry"  # runs until the mode is changed, whatever the room target
        if mode == HVACMode.HEAT:
            target = self._target
            if umode == "heat":
                return idle if t >= target - self._eff_coast("heat") else "heat"
            return "heat" if t <= target - band or self._boost_wants(t) else idle
        if mode == HVACMode.COOL:
            target = self._target
            if umode == "cool":
                return idle if t <= target + self._eff_coast("cool") else "cool"
            return "cool" if t >= target + band else idle
        # heat_cool
        low, high = self._low, self._high
        if umode == "heat":
            return idle if t >= low - self._eff_coast("heat") else "heat"
        if umode == "cool":
            return idle if t <= high + self._eff_coast("cool") else "cool"
        if t <= low - band or self._boost_wants(t):
            return "heat"
        if t >= high + band:
            return "cool"
        return idle

    async def _control(self, user: bool) -> None:
        if self._busy:
            self._again = True
            return
        self._busy = True
        try:
            while True:
                self._again = False
                await self._control_once(user)
                await self._secondary()
                self.async_write_ha_state()
                if not self._again:
                    break
                user = True
        finally:
            self._busy = False

    async def _control_once(self, user: bool) -> None:
        unit = self.hass.states.get(self._unit)
        if unit is None or unit.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self._decision = "unit unavailable"
            self.async_write_ha_state()
            return
        if self._attr_fan_mode is None and (speed := self._unit_speed()) is not None:
            self._attr_fan_mode = speed
        umode = unit.state
        self._learn(unit)
        want = self._want(umode)
        if want not in UNIT_DRIVABLE:
            want = umode
        drying = self._drying_now(umode, want)
        if self._dry_was_active and not self._dry_active():
            if self._dry_result == "running":
                self._dry_result = "completed"
            if umode == "fan_only" == want:
                # Dry cycle over and the fan keeps running: back to the chosen speed.
                await self._push_speed()
        self._dry_was_active = self._dry_active()
        if want not in ("heat", "cool") or drying:
            self._approach_on = None
        drive = self._drive(unit, want)
        unit_sp = _f(unit.attributes.get(ATTR_TEMPERATURE))

        if want != umode:
            since = time.monotonic() - self._last_switch
            if (
                not user
                and not self._freeze
                and not drying
                and umode in COMPRESSOR_MODES  # starting from fan_only/off never waits
                and since < self._min_cycle_s
            ):
                self._decision = (
                    f"waiting {int(self._min_cycle_s - since)}s before {umode} -> {want}"
                )
                self.async_write_ha_state()
                return
            if not await self._call(
                "climate", "set_hvac_mode", {ATTR_ENTITY_ID: self._unit, ATTR_HVAC_MODE: want}
            ):
                return
            self._last_want = want
            if umode in ("heat", "cool") and want in ("fan_only", "off") and not self._freeze \
                    and self._room_t is not None and self._approach:
                self._coast_watch = {"mode": umode, "t0": self._room_t, "peak": self._room_t,
                                     "start": time.monotonic()}
            if want != "off":
                self._cancel_push()
                self._push_unsub = async_call_later(
                    self.hass, SETPOINT_DELAY_S, self._push_drive
                )
            self._decision = (
                f"[{self._attr_hvac_mode}{', freeze guard' if self._freeze else ''}"
                f"{', dry cycle' if drying else ''}] "
                f"room {self._room_t}: unit {umode} -> {want}"
            )
            _LOGGER.info("%s: %s", self.entity_id, self._decision)
        elif want in ("heat", "cool") and not _close(unit_sp, drive):
            wait = APPROACH_WRITE_S - (time.monotonic() - self._last_sp_write)
            if self._approach_on and wait > 0:
                self._decision = (
                    f"[{self._attr_hvac_mode}, soft approach] room {self._room_t}: "
                    f"unit setpoint {unit_sp} -> {drive} in {int(wait)}s"
                )
                self.async_write_ha_state()
                return
            self._last_sp_write = time.monotonic()
            if not await self._call(
                "climate", "set_temperature", {ATTR_ENTITY_ID: self._unit, ATTR_TEMPERATURE: drive}
            ):
                return
            self._decision = f"unit setpoint {unit_sp} -> {drive}"
        else:
            self._decision = (
                f"[{self._attr_hvac_mode}{', dry cycle' if drying else ''}] "
                f"room {self._room_t}: unit stays {umode}"
            )
        self.async_write_ha_state()

    # ---------------------------------------------------------------- secondary heat
    def _idle_setpoint(self, s: State) -> float:
        """Setpoint a heater thermostat is parked at when not needed (frost guard)."""
        f = self.hass.config.units.temperature_unit == UnitOfTemperature.FAHRENHEIT
        lo = _f(s.attributes.get("min_temp"))
        return max(45.0 if f else 7.0, lo if lo is not None else -1000.0)

    def _is_on(self, entity_id: str) -> bool:
        s = self.hass.states.get(entity_id)
        if s is None:
            return False
        if entity_id.startswith("climate."):
            # A heater thermostat counts as on when heating above its parked setpoint.
            t = _f(s.attributes.get(ATTR_TEMPERATURE))
            return s.state == "heat" and t is not None and t > self._idle_setpoint(s) + 0.5
        return s.state == "on"

    async def _set_heater(self, entity_id: str, on: bool, target: float | None) -> None:
        """Heater thermostat: on = Heat at the target, off = Heat at the frost-guard setpoint."""
        s = self.hass.states.get(entity_id)
        if s is None:
            raise HomeAssistantError(f"{entity_id} not found")
        idle = self._idle_setpoint(s)
        want = idle
        if on and target is not None:
            hi = _f(s.attributes.get("max_temp"))
            want = max(idle + 1, min(hi if hi is not None else target, target))
        if s.state == "heat" and _f(s.attributes.get(ATTR_TEMPERATURE)) == want:
            return
        await self.hass.services.async_call(
            "climate", "set_temperature",
            {ATTR_ENTITY_ID: entity_id, ATTR_HVAC_MODE: "heat", ATTR_TEMPERATURE: want},
            blocking=True,
        )

    def _fresh_room(self) -> float | None:
        """Room temperature, or None if the sensor is missing or hasn't reported lately."""
        s = self.hass.states.get(self._sensor)
        if s is None or (t := _f(s.state)) is None:
            return None
        seen = getattr(s, "last_reported", None) or s.last_updated
        if dt_now_ts() - seen.timestamp() > SENSOR_STALE_S:
            return None
        return round(t + self._offset, 2)

    def _heat_target(self, t: float) -> float | None:
        """The temperature being heated to now, or None when not heating."""
        mode = self._attr_hvac_mode
        if mode != HVACMode.HEAT and (self._freeze or t < self._freeze_on):
            return self._freeze_off
        if mode == HVACMode.HEAT:
            return self._target
        if mode == HVACMode.HEAT_COOL:  # includes Away
            return self._low
        return None

    async def _switch(self, entities: list[str], on: bool, target: float | None = None) -> bool:
        try:
            for e in entities:
                if e.startswith("climate."):
                    await self._set_heater(e, on, target)
            for domain in sorted({e.split(".")[0] for e in entities} - {"climate"}):
                await self.hass.services.async_call(
                    domain, "turn_on" if on else "turn_off",
                    {ATTR_ENTITY_ID: [e for e in entities if e.startswith(domain + ".")]},
                    blocking=True,
                )
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("%s: secondary heat %s %s failed: %s",
                            self.entity_id, "on" if on else "off", entities, err)
            self._sec_decision = f"switching {entities} failed: {err}"
            return False
        return True

    # Boost heat by hand: the user wants every heater on now, however small the gap.
    def _boost_target(self) -> float:
        return self._target if self._attr_hvac_mode == HVACMode.HEAT else self._low

    def _boost_wants(self, t: float) -> bool:
        """Boost is on and the room still needs heat (the mini-split then heats too)."""
        return self._boost_until is not None and self._boost_target() - t > self._boost_stop

    def _boost_block(self, t: float | None) -> str | None:
        """Why Boost can't run (any more), or None."""
        mode = self._attr_hvac_mode
        if mode not in (HVACMode.HEAT, HVACMode.HEAT_COOL):
            return "the thermostat isn't set to Heat or Heat/Cool"
        if self._attr_preset_mode == PRESET_AWAY:
            return "the thermostat is on Away"
        if t is None:
            return None  # no reading: the heaters go off, Boost waits for it
        if t >= SECONDARY_MAX_ROOM:
            return f"the room is at {t}"
        target = self._boost_target()
        if round(target - t, 2) <= self._boost_stop:
            return f"the room ({t}) has reached the heating target ({target})"
        return None

    def _end_boost(self, why: str) -> None:
        self._boost_until, self._boost_start, self._boost_ended = None, False, True
        self._boost_result = why
        _LOGGER.info("%s: boost heat ended: %s", self.entity_id, why)

    async def async_set_boost(self, on: bool) -> None:
        if on:
            if self._boost_on and not self._boost_held:
                return  # already running: a scene mustn't turn an automatic run into a timed one
            t = self._fresh_room()
            why = "there's no recent room reading" if t is None else self._boost_block(t)
            if why:
                raise ServiceValidationError(f"Boost heat can't start: {why}.")
            self._boost_until = dt_now_ts() + self._boost_s
            self._boost_start, self._boost_ended, self._boost_result = True, False, "running"
            self._boost_held = False
        elif self._boost_on:
            # Turning off an idle switch does nothing, so a scene can't hold it off.
            if self._boost_until is not None:
                self._end_boost("turned off")
            self._boost_held = True
        self.async_write_ha_state()
        await self._control(user=True)

    def _learning_paused(self) -> bool:
        """Heaters other than the unit distort what it would learn, also just after."""
        return bool(self._sec_owned) or time.monotonic() - self._sec_ran < COAST_WATCH_S

    def _turned_off(self, entity_id: str) -> bool:
        s = self.hass.states.get(entity_id)
        if s is None or s.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return False  # can't tell: still ours, so it's turned off when it's back
        return not self._is_on(entity_id)

    async def _secondary(self) -> None:
        if not self._sec:
            return
        if self._sec_owned:
            self._sec_ran = time.monotonic()
        # A heater someone turned off by hand is no longer ours. A heater thermostat may
        # take a moment to report what we just set.
        if time.monotonic() - self._sec_changed > OWN_REPORT_S or not any(
            e.startswith("climate.") for e in self._sec_owned
        ):
            self._sec_owned = {e for e in self._sec_owned if not self._turned_off(e)}
        t = self._fresh_room()
        if self._boost_until is not None:
            if why := self._boost_block(t):
                self._end_boost(why)
            elif dt_now_ts() >= self._boost_until:
                self._end_boost("time limit reached")
            elif not self._boost_start and not self._sec_owned:
                self._end_boost("the heaters were turned off by hand")
            elif t is not None:
                await self._run_boost(t)
                return
            else:
                self._boost_start = True  # heaters off below, on again with a reading
        if self._boost_held:
            target = self._heat_target(t) if t is not None else None
            # Freeze protection overrides the hold (and then runs up to its off point).
            freezing = t is not None and (
                t < self._freeze_on or (bool(self._sec_owned) and t < self._freeze_off)
            )
            if t is not None and (target is None or round(target - t, 2) <= self._sec_stop):
                self._boost_held = False  # caught up, or not heating: automatic again
            elif not freezing:
                self._boost_ended = False
                if self._sec_owned:
                    off = sorted(self._sec_owned)
                    if not await self._switch(off, False):
                        return  # tried again on the next run
                    self._sec_owned.clear()
                    self._sec_changed = time.monotonic()
                    _LOGGER.info("%s: secondary heat off %s: boost turned off", self.entity_id, off)
                self._sec_decision = (
                    f"off: boost turned off; automatic again within {self._sec_stop} of target"
                )
                return
        if self._boost_ended:
            gap = None if t is None or (h := self._heat_target(t)) is None else h - t
            if self._sec_owned and not (gap is not None and gap > self._sec_start):
                off = sorted(self._sec_owned)
                if not await self._switch(off, False):
                    return  # tried again on the next run
                self._sec_owned.clear()
                self._sec_changed = time.monotonic()
                self._sec_decision = f"off {off}: boost ended, {self._boost_result}"
                _LOGGER.info("%s: secondary heat %s", self.entity_id, self._sec_decision)
                self._boost_ended = False
                return
            self._boost_ended = False
        on_now = [e for e in self._sec if self._is_on(e)]
        since = time.monotonic() - self._sec_changed
        target = self._heat_target(t) if t is not None else None
        turn_on: list[str] = []
        turn_off: list[str] = []
        if t is not None and t >= SECONDARY_MAX_ROOM:
            # Safety: off, even ones turned on by hand.
            turn_off, why = on_now, f"room {t} at or above {SECONDARY_MAX_ROOM}"
        elif t is None:
            turn_off, why = sorted(self._sec_owned), "no recent room reading"
        elif target is None:
            turn_off, why = sorted(self._sec_owned), f"not heating ({self._attr_hvac_mode})"
        else:
            gap = round(target - t, 2)
            if self._sec_owned and gap <= self._sec_stop:
                turn_off, why = sorted(self._sec_owned), f"gap {gap} <= {self._sec_stop}"
                if since < SECONDARY_MIN_S:
                    self._sec_decision = f"{why}; waiting {int(SECONDARY_MIN_S - since)}s to turn off"
                    return
            elif not self._sec_owned and gap > self._sec_start:
                turn_on, why = [e for e in self._sec if e not in on_now], f"gap {gap} > {self._sec_start}"
                if since < SECONDARY_MIN_S:
                    self._sec_decision = f"{why}; waiting {int(SECONDARY_MIN_S - since)}s to turn on"
                    return
                if not turn_on:
                    self._sec_decision = f"{why}; all already on by hand"
                    return
            else:
                self._sec_decision = (
                    f"{'on' if self._sec_owned else 'off'}: room {t}, target {target}, gap {gap}"
                )
                # Heater thermostats we run follow a changed target.
                if heaters := [e for e in self._sec_owned if e.startswith("climate.")]:
                    await self._switch(heaters, True, target)
                return
        if turn_off:
            if await self._switch(turn_off, False):
                self._sec_owned -= set(turn_off)
                self._sec_changed = time.monotonic()
                self._sec_decision = f"off {turn_off}: {why}"
                _LOGGER.info("%s: secondary heat %s", self.entity_id, self._sec_decision)
            self.async_write_ha_state()
        elif turn_on:
            if await self._switch(turn_on, True, target):
                self._sec_owned |= set(turn_on)
                self._sec_changed = time.monotonic()
                self._sec_decision = f"on {turn_on}: {why}"
                _LOGGER.info("%s: secondary heat %s", self.entity_id, self._sec_decision)
            self.async_write_ha_state()
        else:
            self._sec_decision = f"off: {why}"

    async def _run_boost(self, t: float) -> None:
        target = self._boost_target()
        if self._boost_start:
            # All of them, also ones turned on by hand: Boost turns them off at its end.
            if not await self._switch(self._sec, True, target):
                return  # tried again on the next run
            self._sec_owned = set(self._sec)
            self._sec_changed = self._sec_ran = time.monotonic()
            self._boost_start = False
            _LOGGER.info("%s: boost heat on: %s", self.entity_id, self._sec)
        elif heaters := [e for e in self._sec_owned if e.startswith("climate.")]:
            await self._switch(heaters, True, target)  # follow a changed target
        left = max(0, int((self._boost_until - dt_now_ts()) / 60))
        self._sec_decision = f"boost: room {t}, target {target}, {left} min left"

    # ---------------------------------------------------------------- soft approach
    def _mode_target(self, mode: str) -> float | None:
        """Room temperature being heated or cooled to, or None (e.g. freeze guard)."""
        if self._freeze:
            return None
        hm = self._attr_hvac_mode
        if mode == "heat":
            return self._target if hm == HVACMode.HEAT else (
                self._low if hm == HVACMode.HEAT_COOL else None)
        if mode == "cool":
            return self._target if hm == HVACMode.COOL else (
                self._high if hm == HVACMode.HEAT_COOL else None)
        return None

    def _eff_coast(self, mode: str) -> float:
        """Stop this early; kept under the band so the restart point stays below."""
        if not self._approach:
            return 0.0
        return max(0.0, min(self._coast[mode], self._band - 0.25))

    def _learn(self, unit: State) -> None:
        """Update the unit-vs-room bias and finish a post-cutoff overshoot watch."""
        t, now = self._room_t, time.monotonic()
        paused = self._learning_paused()
        if paused:
            self._coast_watch = None
        uc = _f(unit.attributes.get("current_temperature"))
        if t is not None and uc is not None and now - self._bias_ts >= BIAS_SAMPLE_S:
            sample = uc - t
            for m in ("heat", "cool"):
                b = self._bias[m]
                if b is None:
                    self._bias[m] = round(sample, 2)  # seed from any reading
                elif unit.state == m and not paused:
                    self._bias[m] = round(b + BIAS_ALPHA * (sample - b), 2)
            self._bias_ts = now
        w = self._coast_watch
        if w is None:
            return
        if t is not None:
            w["peak"] = max(w["peak"], t) if w["mode"] == "heat" else min(w["peak"], t)
        if unit.state == w["mode"] or now - w["start"] >= COAST_WATCH_S:
            over = (w["peak"] - w["t0"]) if w["mode"] == "heat" else (w["t0"] - w["peak"])
            over = max(0.0, min(COAST_MAX, over))
            m = w["mode"]
            self._coast[m] = round(self._coast[m] + COAST_ALPHA * (over - self._coast[m]), 2)
            self._last_overshoot = round(over, 2)
            self._coast_watch = None
            _LOGGER.info("%s: %s overshoot %.2f, learned coast %.2f",
                         self.entity_id, m, over, self._coast[m])

    def _soft_setpoint(self, mode: str) -> float | None:
        """Modulated unit setpoint inside the approach zone, else None (full drive)."""
        target, t = self._mode_target(mode), self._room_t
        bias = self._bias.get(mode)
        if not self._approach or target is None or t is None or bias is None:
            self._approach_on = None
            return None
        err = (target - t) if mode == "heat" else (t - target)  # > 0: still needed
        if err > self._zone:
            self._approach_on = None
            return None
        now = time.monotonic()
        if self._approach_on != mode:  # entering the zone: fresh integral
            self._integral, self._i_ts = 0.0, now
        self._approach_on = mode
        dt_h = (now - (self._i_ts or now)) / 3600
        self._i_ts = now
        lim = APPROACH_I_MAX / APPROACH_KI
        self._integral = max(-lim, min(lim, self._integral + err * dt_h))
        self._approach_p = round(APPROACH_KP * err, 2)
        self._approach_i = round(APPROACH_KI * self._integral, 2)
        push = APPROACH_KP * err + APPROACH_KI * self._integral
        sp = target + bias + push if mode == "heat" else target + bias - push
        self._approach_sp = round(sp, 1)
        return sp

    def _drive(self, unit: State, mode: str) -> float:
        """Max heat or max cool setpoint, kept inside what the unit accepts."""
        drive = self._heat_drive if mode == "heat" else self._cool_drive
        lo, hi = _f(unit.attributes.get("min_temp")), _f(unit.attributes.get("max_temp"))
        if (soft := self._soft_setpoint(mode)) is not None:
            # Never past max heat / max cool.
            drive = min(soft, drive) if mode == "heat" else max(soft, drive)
            drive = float(round(drive))
        # Whole degrees inside the limits: HA may round a half degree out of range.
        if hi is not None:
            drive = min(drive, float(math.floor(hi)))
        if lo is not None:
            drive = max(drive, float(math.ceil(lo)))
        return drive

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> bool:
        """Command the unit; a refusal is logged and shown, not raised."""
        self._last_cmd = time.monotonic()
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("%s: %s.%s %s failed: %s", self.entity_id, domain, service, data, err)
            self._decision = f"{domain}.{service} failed: {err}"
            self.async_write_ha_state()
            return False
        return True

    async def _push_drive(self, _now: Any = None, tries: int = 0) -> None:
        self._push_unsub = None
        unit = self.hass.states.get(self._unit)
        if unit is None or unit.state != self._last_want:
            # Some units take several seconds to report the new mode; try again.
            if tries < PUSH_RETRIES:
                self._push_unsub = async_call_later(
                    self.hass, SETPOINT_DELAY_S,
                    partial(self._push_drive, tries=tries + 1),
                )
            return
        # The unit's own presets (eco, sleep, boost...) would change how it runs.
        preset = unit.attributes.get("preset_mode")
        if preset not in (None, "none") and "none" in (unit.attributes.get("preset_modes") or []):
            await self._call(
                "climate", "set_preset_mode", {ATTR_ENTITY_ID: self._unit, "preset_mode": "none"}
            )
        if unit.state == "dry":
            return  # units pick their own fan speed and setpoint in Dry
        await self._push_speed()
        unit = self.hass.states.get(self._unit) or unit
        if unit.state not in ("heat", "cool"):
            return
        drive = self._drive(unit, unit.state)
        if not _close(_f(unit.attributes.get(ATTR_TEMPERATURE)), drive):
            self._last_sp_write = time.monotonic()
            await self._call(
                "climate", "set_temperature", {ATTR_ENTITY_ID: self._unit, ATTR_TEMPERATURE: drive}
            )


def dt_now_ts() -> float:
    return time.time()
