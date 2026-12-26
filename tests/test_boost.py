"""Boost heat: secondary heaters on now, whatever the gap."""
import time

import pytest
from homeassistant.exceptions import ServiceValidationError

from .test_control import SENSOR, UNIT, W, room, setup, svc  # noqa: F401
from .test_secondary import BB1, BB2, on, settle, with_heaters
from .test_secondary_climate import HT, sp, with_heater

B = "switch.master_bedroom_boost_heat"


async def press(hass, what="turn_on"):
    await hass.services.async_call("switch", what, {"entity_id": B}, blocking=True)
    await hass.async_block_till_done()


def attrs(hass):
    return hass.states.get(W).attributes


async def heating(hass, entry, t=68, **opts):
    ent = await with_heaters(hass, entry, **opts)
    await room(hass, t)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    return ent


async def test_no_switch_without_heaters(hass, setup):
    assert hass.states.get(B) is None


async def test_runs_at_a_small_gap_and_stops_near_target(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry)
    assert not on(hass, BB1)
    await press(hass)
    assert on(hass, B) and on(hass, BB1) and on(hass, BB2)
    assert attrs(hass)["boost_heat"] and attrs(hass)["learning_paused"]
    await settle(hass, ent)
    await room(hass, 69)                                   # gap 1: keeps running
    assert on(hass, BB1) and on(hass, B)
    await room(hass, 69.5)                                 # within 0.5
    assert not on(hass, BB1) and not on(hass, BB2) and not on(hass, B)
    assert "reached" in attrs(hass)["boost_heat_last_result"]
    await room(hass, 68)                                   # doesn't come back by itself
    await settle(hass, ent)
    assert not on(hass, BB1) and not on(hass, B)


async def test_starts_the_unit_inside_the_band(hass, setup):
    unit, entry = setup
    await heating(hass, entry, 69.2)                       # gap 0.8 < band 1: unit idle
    assert hass.states.get(UNIT).state != "heat"
    await press(hass)
    assert hass.states.get(UNIT).state == "heat" and on(hass, BB1)


async def test_heat_cool_uses_low(hass, setup):
    unit, entry = setup
    await with_heaters(hass, entry)
    await room(hass, 67)
    await svc(hass, "set_temperature", target_temp_low=70, target_temp_high=76, hvac_mode="heat_cool")
    await press(hass)
    assert on(hass, BB1)
    await room(hass, 70)
    assert not on(hass, BB1) and not on(hass, B)


async def test_off_by_hand_and_heater_turned_on_by_hand(hass, setup):
    unit, entry = setup
    await heating(hass, entry)
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": BB1}, blocking=True)
    await press(hass)
    await press(hass, "turn_off")                          # at once, all of them
    assert not on(hass, BB1) and not on(hass, BB2) and not on(hass, B)


async def test_heaters_turned_off_by_hand_stay_off(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry)
    await press(hass)
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": BB1}, blocking=True)
    await ent._control(user=False)
    assert not on(hass, BB1) and on(hass, BB2) and on(hass, B)
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": BB2}, blocking=True)
    await ent._control(user=False); await hass.async_block_till_done()
    assert not on(hass, B) and not on(hass, BB2)


async def test_time_limit(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry)
    await press(hass)
    assert abs(ent._boost_until - time.time() - 3 * 3600) < 5
    ent._boost_until = time.time() - 1
    await ent._control(user=False); await hass.async_block_till_done()
    assert not on(hass, BB1) and not on(hass, B)
    assert attrs(hass)["boost_heat_last_result"] == "time limit reached"


async def test_comes_on_by_itself_and_goes_off(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry, 60)                   # gap 10
    assert on(hass, B) and on(hass, BB1)
    assert attrs(hass)["boost_heat_source"] == "auto"
    assert attrs(hass)["swing_horizontal_mode"] == "on"
    await press(hass)                                      # already on: stays automatic
    assert attrs(hass)["boost_heat_until_ts"] is None
    await room(hass, 64)                                   # gap 6
    await settle(hass, ent)
    assert not on(hass, B) and not on(hass, BB1)


async def test_turned_off_stays_off_until_caught_up(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry, 60)
    await press(hass, "turn_off")                          # at once, no 5 minute wait
    assert not on(hass, B) and not on(hass, BB1) and not on(hass, BB2)
    assert hass.states.get(UNIT).state == "heat"
    await settle(hass, ent)
    await svc(hass, "set_temperature", temperature=72)
    await settle(hass, ent)
    assert not on(hass, B) and attrs(hass)["boost_heat_held"]
    await room(hass, 66)                                   # gap 6: caught up
    assert not attrs(hass)["boost_heat_held"] and not on(hass, B)
    await settle(hass, ent)
    await room(hass, 60)
    assert on(hass, B) and on(hass, BB1)


@pytest.mark.parametrize("change", [
    ("set_hvac_mode", {"hvac_mode": "off"}), ("set_preset_mode", {"preset_mode": "away"}),
])
async def test_hold_clears_when_heating_stops(hass, setup, change):
    unit, entry = setup
    await heating(hass, entry, 60)
    await press(hass, "turn_off")
    await svc(hass, change[0], **change[1])
    assert not attrs(hass)["boost_heat_held"]


async def test_turning_on_again_clears_the_hold(hass, setup):
    unit, entry = setup
    await heating(hass, entry, 60)
    await popup(hass, "off")
    assert not on(hass, B) and not on(hass, BB1)
    await popup(hass, "on")
    assert on(hass, B) and on(hass, BB1) and not attrs(hass)["boost_heat_held"]
    assert attrs(hass)["boost_heat_source"] == "manual"


async def test_off_when_idle_does_not_hold(hass, setup):
    unit, entry = setup
    await heating(hass, entry, 68)
    await press(hass, "turn_off")
    await room(hass, 60)
    assert on(hass, B) and on(hass, BB1)


async def test_hold_survives_reload_and_yields_to_freeze(hass, setup):
    unit, entry = setup
    await heating(hass, entry, 60)
    await press(hass, "turn_off")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await ent._on_tick(); await hass.async_block_till_done()
    assert not on(hass, B) and not on(hass, BB1)
    await room(hass, 40)                                   # freezing: heaters run anyway
    await settle(hass, ent)
    assert on(hass, BB1) and on(hass, B)
    await room(hass, 47)                                   # still below the freeze off point
    assert on(hass, BB1)
    await room(hass, 51)
    assert not on(hass, BB1) and not on(hass, B)


@pytest.mark.parametrize("change", [
    ("set_hvac_mode", {"hvac_mode": "off"}), ("set_hvac_mode", {"hvac_mode": "cool"}),
    ("set_hvac_mode", {"hvac_mode": "fan_only"}), ("set_preset_mode", {"preset_mode": "away"}),
    ("set_temperature", {"temperature": 66}),
])
async def test_thermostat_changes_end_it(hass, setup, change):
    unit, entry = setup
    await heating(hass, entry)
    await press(hass)
    assert on(hass, BB1)
    await svc(hass, change[0], **change[1])
    assert not on(hass, BB1) and not on(hass, B)


async def test_refused_when_it_cant_run(hass, setup):
    unit, entry = setup
    await heating(hass, entry, 70)
    with pytest.raises(ServiceValidationError, match="reached"):
        await press(hass)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    with pytest.raises(ServiceValidationError, match="Heat"):
        await press(hass)
    assert not on(hass, B) and not on(hass, BB1)


async def test_hot_room_and_missing_reading(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry)
    await press(hass)
    hass.states.async_set(SENSOR, "unavailable"); await hass.async_block_till_done()
    await ent._control(user=False)
    assert not on(hass, BB1) and on(hass, B)               # heaters off, boost waits
    await room(hass, 68)
    assert on(hass, BB1)
    await room(hass, 81)
    assert not on(hass, BB1) and not on(hass, B)


async def test_survives_reload(hass, setup):
    unit, entry = setup
    await heating(hass, entry)
    await press(hass)
    until = attrs(hass)["boost_heat_until_ts"]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    ent = next(e for e in hass.data["climate"].entities if e.entity_id == W)
    await ent._on_tick(); await hass.async_block_till_done()
    assert on(hass, B) and on(hass, BB1) and attrs(hass)["boost_heat_until_ts"] == until


async def test_learning_paused_during_and_after(hass, setup):
    unit, entry = setup
    ent = await heating(hass, entry)
    s = hass.states.get(UNIT)
    hass.states.async_set(UNIT, "heat", {**s.attributes, "current_temperature": 80})
    await press(hass)
    ent._bias["heat"], ent._bias_ts = 5.0, 0.0
    ent._coast_watch = {"mode": "heat", "t0": 69, "peak": 71, "start": time.monotonic() - 2000}
    coast = ent._coast["heat"]
    ent._learn(hass.states.get(UNIT))
    assert ent._bias["heat"] == 5.0 and ent._coast["heat"] == coast and ent._coast_watch is None
    await press(hass, "turn_off")
    assert ent._learning_paused()                          # residual heat
    ent._sec_ran -= 1000
    assert not ent._learning_paused()


async def test_heater_thermostat(hass, setup):
    unit, entry = setup
    ent = await with_heater(hass, entry)
    idle = ent._idle_setpoint(hass.states.get(HT))
    await room(hass, 67)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    assert sp(hass) == ("heat", idle)
    await press(hass)
    assert sp(hass)[1] > idle
    await svc(hass, "set_temperature", temperature=72)     # follows the target
    assert sp(hass)[1] > idle and on(hass, B)
    s = hass.states.get(HT)                                # drops off the network, then back
    hass.states.async_set(HT, "unavailable"); ent._sec_changed -= 400
    await ent._control(user=False)
    assert ent._sec_owned == {HT} and on(hass, B)
    hass.states.async_set(HT, s.state, s.attributes)
    await press(hass, "turn_off")
    assert sp(hass) == ("heat", idle) and not on(hass, B)


async def popup(hass, value):
    await svc(hass, "set_swing_horizontal_mode", swing_horizontal_mode=value)
    await hass.async_block_till_done()


async def test_popup_control_follows_the_switch(hass, setup):
    unit, entry = setup
    await heating(hass, entry)
    assert attrs(hass)["swing_horizontal_modes"] == ["on", "off"]
    assert attrs(hass)["swing_horizontal_mode"] == "off"
    await popup(hass, "on")
    assert on(hass, B) and on(hass, BB1) and attrs(hass)["swing_horizontal_mode"] == "on"
    until = attrs(hass)["boost_heat_until_ts"]
    await popup(hass, "on")                                # again: doesn't extend the time
    assert attrs(hass)["boost_heat_until_ts"] == until
    await press(hass, "turn_off")
    assert attrs(hass)["swing_horizontal_mode"] == "off" and not on(hass, BB1)
    await press(hass)
    assert attrs(hass)["swing_horizontal_mode"] == "on"
    await popup(hass, "off")
    assert not on(hass, B) and not on(hass, BB1)


async def test_popup_control_refuses_like_the_switch(hass, setup):
    unit, entry = setup
    await heating(hass, entry, t=70)
    with pytest.raises(ServiceValidationError, match="can't start"):
        await popup(hass, "on")
    assert attrs(hass)["swing_horizontal_mode"] == "off" and not on(hass, B)


async def test_no_popup_control_without_heaters(hass, setup):
    assert "swing_horizontal_mode" not in attrs(hass)
    assert "swing_horizontal_modes" not in attrs(hass)
