"""Drive the wrapper against a fake mini-split (a template-free stand-in climate)."""
from datetime import timedelta

import pytest
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry, MockPlatform, async_fire_time_changed, mock_platform,
)

from custom_components.minisplit_thermostat.const import DOMAIN

UNIT = "climate.fake_unit"
SENSOR = "sensor.room"
W = "climate.master_bedroom"
KEEP = "switch.master_bedroom_fan_keep"


class FakeUnit(ClimateEntity):
    _attr_name = "fake unit"
    _attr_unique_id = "fake_unit"
    _attr_hvac_modes = ["off", "heat", "cool", "fan_only", "auto", "dry"]
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.FAN_MODE | ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
    _attr_fan_modes = ["auto", "low", "medium", "high", "top"]
    _attr_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_min_temp, _attr_max_temp = 39, 88

    def __init__(self):
        self._attr_hvac_mode = HVACMode.FAN_ONLY
        self._attr_target_temperature = 70
        self._attr_fan_mode = "low"
        self.calls = []

    async def async_set_fan_mode(self, fan_mode):
        self.calls.append(("fan", fan_mode)); self._attr_fan_mode = fan_mode; self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode):
        self.calls.append(("mode", hvac_mode)); self._attr_hvac_mode = hvac_mode; self.async_write_ha_state()

    async def async_set_temperature(self, **kw):
        self.calls.append(("temp", kw[ATTR_TEMPERATURE])); self._attr_target_temperature = kw[ATTR_TEMPERATURE]; self.async_write_ha_state()

    # simulate the remote: change state without going through HA services
    def remote(self, mode=None, temp=None):
        if mode: self._attr_hvac_mode = mode
        if temp: self._attr_target_temperature = temp
        self.async_write_ha_state()


@pytest.fixture
async def setup(hass: HomeAssistant):
    hass.config.units = US_CUSTOMARY_SYSTEM
    unit = FakeUnit()

    async def plat(hass, config, add, discovery_info=None):
        add([unit])
    mock_platform(hass, "fakeunit.climate", MockPlatform(async_setup_platform=plat))
    assert await async_setup_component(hass, "climate", {"climate": {"platform": "fakeunit"}})
    hass.states.async_set(SENSOR, "70", {"unit_of_measurement": "°F", "device_class": "temperature"})
    await hass.async_block_till_done()
    entry = MockConfigEntry(domain=DOMAIN, data={"name": "Master Bedroom", "unit_entity": UNIT, "sensor_entity": SENSOR},
                            options={"min_cycle_minutes": 10, "band": 1}, unique_id=UNIT)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return unit, entry


async def svc(hass, s, **d):
    await hass.services.async_call("climate", s, {"entity_id": W, **d}, blocking=True)
    await hass.async_block_till_done()


async def room(hass, t):
    hass.states.async_set(SENSOR, str(t), {"unit_of_measurement": "°F", "device_class": "temperature"})
    await hass.async_block_till_done()


def later(hass, s):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=s))


async def test_setup_takes_unit_mode(hass, setup):
    unit, _ = setup
    st = hass.states.get(W)
    assert st.state == "fan_only"
    assert st.attributes["current_temperature"] == 70
    assert st.attributes["fan_modes"] == ["Auto", "Low", "Medium", "High"]   # default mapping
    assert st.attributes["fan_mode"] == "Low"
    assert hass.states.get(KEEP).state == "on"
    assert st.attributes["preset_modes"] == ["none", "away"]


async def test_heat_cycle_and_fan_keep(hass, setup):
    unit, _ = setup
    await svc(hass, "set_temperature", temperature=72, hvac_mode="heat")
    assert unit.hvac_mode == "heat"           # 70 <= 72-1 -> heat at once (user action)
    later(hass, 6); await hass.async_block_till_done()
    assert unit.target_temperature == 88       # max heat drive
    assert hass.states.get(W).attributes["hvac_action"] == "heating"
    await room(hass, 72)
    # sensor event, but unit just switched: min cycle holds it
    assert unit.hvac_mode == "heat"
    unit._attr_hvac_mode  # noqa
    # pretend 11 minutes passed
    hass.data  # noqa
    from custom_components.minisplit_thermostat import climate as c
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    ent._last_switch -= 700
    await room(hass, 72.2)
    assert unit.hvac_mode == "fan_only"        # reached target -> fan keep
    # fan keep off -> unit off when idle (user action applies at once)
    await hass.services.async_call("switch", "turn_off", {"entity_id": KEEP}, blocking=True)
    await hass.async_block_till_done()
    assert unit.hvac_mode == "off"
    # band: 71.5 is not <= 71, stays off
    ent._last_switch -= 700
    await room(hass, 71.5)
    assert unit.hvac_mode == "off"
    await room(hass, 70.9)
    assert unit.hvac_mode == "heat"


async def test_cool_and_heat_cool(hass, setup):
    unit, _ = setup
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await room(hass, 78)
    await svc(hass, "set_temperature", target_temp_low=66, target_temp_high=74, hvac_mode="heat_cool")
    assert unit.hvac_mode == "cool"
    later(hass, 6); await hass.async_block_till_done()
    assert unit.target_temperature == 61
    ent._last_switch -= 700
    await room(hass, 74)
    assert unit.hvac_mode == "fan_only"
    ent._last_switch -= 700
    await room(hass, 66)       # between low-band and low: idle
    assert unit.hvac_mode == "fan_only"
    await room(hass, 64.9)
    assert unit.hvac_mode == "heat"


async def test_off_and_freeze_guard(hass, setup):
    unit, _ = setup
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    assert unit.hvac_mode == "off"
    await room(hass, 44)        # freeze guard ignores min cycle
    assert unit.hvac_mode == "heat"
    assert hass.states.get(W).attributes["freeze_guard"] is True
    assert hass.states.get(W).state == "off"
    await room(hass, 48)
    assert unit.hvac_mode == "heat"
    ent._last_switch -= 700
    await room(hass, 50)
    assert unit.hvac_mode == "off"


async def test_away_preset(hass, setup):
    unit, _ = setup
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    await svc(hass, "set_preset_mode", preset_mode="away")
    st = hass.states.get(W)
    assert st.state == "heat_cool"
    assert (st.attributes["target_temp_low"], st.attributes["target_temp_high"]) == (50, 85)
    await svc(hass, "set_preset_mode", preset_mode="none")
    st = hass.states.get(W)
    assert st.state == "heat" and st.attributes["preset_mode"] == "none"


async def test_remote_sync(hass, setup):
    unit, _ = setup
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await room(hass, 70)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    assert unit.hvac_mode == "fan_only"   # 70 > 68: idle
    ent._last_cmd -= 200                   # our last command was long ago
    unit.remote(mode="cool", temp=65)
    await hass.async_block_till_done()
    assert hass.states.get(W).state == "cool"
    # in cool mode, room 70 >= 68+1 -> cool, drive 61 after delay
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "cool" and unit.target_temperature == 61
    ent._last_cmd -= 200
    unit.remote(temp=64)
    await hass.async_block_till_done()
    assert hass.states.get(W).attributes["temperature"] == 64


async def test_options_flow_and_config_flow(hass, setup):
    _, entry = setup
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] == "form"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "heat_drive": 86, "cool_drive": 62, "band": 1, "min_cycle_minutes": 5, "freeze_on": 45, "freeze_off": 44,
        "away_low": 50, "away_high": 85, "min_temp": 45, "max_temp": 80, "remote_sync": True})
    assert r["errors"] == {"freeze_off": "freeze_order"}
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"name": "x", "unit_entity": UNIT, "sensor_entity": SENSOR})
    assert r["type"] == "abort" and r["reason"] == "already_configured"


async def test_away_scene_sequence_restores_previous(hass, setup):
    """A scene sets heat_cool and then Away; Home must bring back Heat 70."""
    unit, entry = setup
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    await svc(hass, "set_hvac_mode", hvac_mode="heat_cool")   # scene step 1
    await svc(hass, "set_preset_mode", preset_mode="away")    # scene step 2
    a = hass.states.get(W).attributes
    assert (a["pre_away_mode"], a["pre_away_target"], a["pre_away_low"], a["pre_away_high"]) == ("heat", 70, 66, 74)
    # restart while Away: the saved state survives
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    st = hass.states.get(W)
    assert st.attributes["preset_mode"] == "away" and st.attributes["pre_away_mode"] == "heat"
    await svc(hass, "set_preset_mode", preset_mode="none")
    st = hass.states.get(W)
    assert st.state == "heat" and st.attributes["temperature"] == 70
    assert st.attributes["pre_away_mode"] is None


async def test_mode_change_while_away_leaves_away(hass, setup):
    unit, _ = setup
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    await svc(hass, "set_preset_mode", preset_mode="away")
    await svc(hass, "set_hvac_mode", hvac_mode="heat_cool")   # same mode: stays Away
    assert hass.states.get(W).attributes["preset_mode"] == "away"
    await svc(hass, "set_hvac_mode", hvac_mode="cool")
    a = hass.states.get(W).attributes
    assert a["preset_mode"] == "none" and a["pre_away"] is None



async def test_fan_speed_from_unit_fan_modes(hass, setup):
    unit, _ = setup
    await svc(hass, "set_fan_mode", fan_mode="High")       # unit is in fan_only: applies now
    assert unit.fan_mode == "high"
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    await svc(hass, "set_fan_mode", fan_mode="Medium")      # unit off: remembered only
    assert unit.fan_mode == "high"
    await room(hass, 66)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "heat" and unit.fan_mode == "medium"


SEL = "select.ac_fan_speed"
RAW = ["Auto", "High", "Low", "Medium", "Mid-High", "Mid-Low", "Mute", "Strong"]  # as the select lists them


async def _use_select(hass, entry, **extra):
    calls = []

    async def select_option(call):
        calls.append(call.data["option"])
        hass.states.async_set(SEL, call.data["option"], {"options": RAW})
    hass.services.async_register("select", "select_option", select_option)
    hass.states.async_set(SEL, "Low", {"options": RAW})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "fan_speed_select": SEL, **extra})
    await hass.async_block_till_done()                      # update listener reloads
    return calls


async def _remote(hass, speed):
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    ent._last_cmd -= 200
    hass.states.async_set(SEL, speed, {"options": RAW})
    await hass.async_block_till_done()
    return hass.states.get(W).attributes["fan_mode"]


async def test_select_with_default_mapping_and_reverse(hass, setup):
    unit, entry = setup
    calls = await _use_select(hass, entry)
    st = hass.states.get(W)
    assert st.attributes["fan_modes"] == ["Auto", "Low", "Medium", "High"] and st.attributes["fan_mode"] == "Low"
    await svc(hass, "set_fan_mode", fan_mode="High")
    assert calls == ["High"]
    # remote picks unit speeds that aren't shown: nearest shown speed, ties to the slower
    assert await _remote(hass, "Strong") == "High"
    assert await _remote(hass, "Mid-High") == "Medium"
    assert await _remote(hass, "Mid-Low") == "Low"
    assert await _remote(hass, "Mute") == "Low"
    assert await _remote(hass, "Auto") == "Auto"


async def test_select_with_custom_mapping(hass, setup):
    unit, entry = setup
    calls = await _use_select(hass, entry, speed_map="Quiet=Mute\nLow=Low\nMedium=Mid-High\nMax=Strong")
    st = hass.states.get(W)
    assert st.attributes["fan_modes"] == ["Quiet", "Low", "Medium", "Max"]
    await svc(hass, "set_fan_mode", fan_mode="Max")
    await svc(hass, "set_fan_mode", fan_mode="Medium")
    assert calls == ["Strong", "Mid-High"]
    assert await _remote(hass, "High") == "Medium"       # between Mid-High and Strong: tie goes to the slower
    assert hass.states.get(W).attributes["unit_fan_speed"] == "High"


async def test_select_without_mapping_shows_all_speeds(hass, setup):
    unit, entry = setup
    calls = await _use_select(hass, entry, speed_map="")
    st = hass.states.get(W)
    assert st.attributes["fan_modes"] == ["Auto", "Mute", "Low", "Mid-Low", "Medium", "Mid-High", "High", "Strong"]
    await svc(hass, "set_fan_mode", fan_mode="Mid-High")
    assert calls == ["Mid-High"]
    assert await _remote(hass, "Strong") == "Strong"


async def test_options_validate_speed_map(hass, setup):
    unit, entry = setup
    base = {"heat_drive": 88, "cool_drive": 61, "band": 1, "min_cycle_minutes": 10, "freeze_on": 45, "freeze_off": 50,
            "away_low": 50, "away_high": 85, "min_temp": 45, "max_temp": 80, "remote_sync": True}
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**base, "speed_map": "Low=Low\nHigh=Strong"})
    assert r["errors"] == {"speed_map": "speed_map_unknown"}     # the unit has no "Strong"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**base, "speed_map": "Low Low"})
    assert r["errors"] == {"speed_map": "speed_map_format"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**base, "speed_map": "Low=low\nMax=top"})
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()
    assert hass.states.get(W).attributes["fan_modes"] == ["Low", "Max"]


async def test_legacy_fan_keep_migrates_to_switch(hass):
    from pytest_homeassistant_custom_component.common import mock_restore_cache
    from homeassistant.core import State
    mock_restore_cache(hass, [State(W, "heat", {"temperature": 70, "fan_mode": "auto", "fan_modes": ["on", "auto"]})])
    hass.config.units = US_CUSTOMARY_SYSTEM
    unit = FakeUnit()

    async def plat(hass, config, add, discovery_info=None):
        add([unit])
    mock_platform(hass, "fakeunit.climate", MockPlatform(async_setup_platform=plat))
    assert await async_setup_component(hass, "climate", {"climate": {"platform": "fakeunit"}})
    hass.states.async_set(SENSOR, "75", {"unit_of_measurement": "°F", "device_class": "temperature"})
    entry = MockConfigEntry(domain=DOMAIN, data={"name": "Master Bedroom", "unit_entity": UNIT, "sensor_entity": SENSOR},
                            options={"band": 1}, unique_id=UNIT)
    entry.add_to_hass(hass)
    # entity ids must match the restore cache
    from homeassistant.helpers import entity_registry as er
    er.async_get(hass).async_get_or_create("climate", DOMAIN, entry.entry_id, suggested_object_id="master_bedroom", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    st = hass.states.get(W)
    assert st.state == "heat" and st.attributes["fan_mode"] == "Low"
    assert hass.states.get(KEEP).state == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=15)); await hass.async_block_till_done()
    assert unit.hvac_mode == "off"      # room 75 > 70, fan keep off -> unit off when idle



async def test_fan_speed_adopted_when_unit_loads_late(hass, setup):
    unit, _ = setup
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    ent._attr_fan_mode = None           # as after a start where the unit wasn't loaded yet
    later(hass, 61); await hass.async_block_till_done()
    assert hass.states.get(W).attributes["fan_mode"] == "Low"


async def test_fan_keep_as_swing_mode(hass, setup):
    unit, _ = setup
    st = hass.states.get(W)
    assert st.attributes["swing_modes"] == ["on", "off"] and st.attributes["swing_mode"] == "on"
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")   # room 70: idle
    await svc(hass, "set_swing_mode", swing_mode="off")
    assert hass.states.get(KEEP).state == "off" and unit.hvac_mode == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": KEEP}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(W).attributes["swing_mode"] == "on" and unit.hvac_mode == "fan_only"


async def test_midea_style_unit_limits_presets_and_heat_cool(hass, setup):
    """ESPHome/Midea units: setpoints 62.5-86, own presets, auto mode named heat_cool."""
    unit, _ = setup
    unit._attr_min_temp, unit._attr_max_temp = 62.5, 86
    unit._attr_precision = unit._attr_target_temperature_step = 0.5
    unit._attr_hvac_modes = ["off", "heat_cool", "cool", "heat", "fan_only", "dry"]
    unit._attr_preset_modes = ["none", "boost", "eco", "sleep", "freeze protection"]
    unit._attr_preset_mode = "eco"
    unit._attr_supported_features |= ClimateEntityFeature.PRESET_MODE

    async def set_preset(preset_mode):
        unit.calls.append(("preset", preset_mode)); unit._attr_preset_mode = preset_mode; unit.async_write_ha_state()
    unit.async_set_preset_mode = set_preset
    unit.async_write_ha_state(); await hass.async_block_till_done()
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await room(hass, 66)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "heat" and unit.target_temperature == 86      # 88 clamped
    assert unit.preset_mode == "none"
    await room(hass, 78)
    await svc(hass, "set_temperature", temperature=72, hvac_mode="cool")
    later(hass, 12); await hass.async_block_till_done()
    assert unit.hvac_mode == "cool" and unit.target_temperature == 63      # 61 clamped to the whole degree above 62.5
    ent._last_cmd -= 200
    unit.remote(mode="heat_cool")
    await hass.async_block_till_done()
    assert hass.states.get(W).state == "heat_cool"


async def test_unit_refusing_a_command_does_not_raise(hass, setup):
    unit, _ = setup

    async def refuse(**kw):
        from homeassistant.exceptions import HomeAssistantError
        raise HomeAssistantError("not supported")
    unit.async_set_temperature = refuse
    await room(hass, 66)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "heat"
    assert "failed" in hass.states.get(W).attributes["last_decision"]



async def test_drive_pushed_when_unit_reports_mode_late(hass, setup):
    unit, _ = setup
    real = unit.async_set_hvac_mode

    async def slow(hvac_mode):            # the unit reports the new mode ~12 s later
        unit.calls.append(("mode", hvac_mode))
        async def report(_now):
            await real(hvac_mode)
        from homeassistant.helpers.event import async_call_later
        async_call_later(hass, 12, report)
    unit.async_set_hvac_mode = slow
    await room(hass, 66)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    for s in (6, 12, 18, 24):
        later(hass, s); await hass.async_block_till_done()
    assert unit.hvac_mode == "heat" and unit.target_temperature == 88
