"""Dry cycle: fan-only at the dry speed after a long enough cooling run."""
from .test_control import W, later, room, setup, svc  # noqa: F401


def ent_of(hass):
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


async def cool_for(hass, unit, minutes):
    """Start cooling (room 78, target 72), then pretend it has run `minutes`."""
    await room(hass, 78)
    await svc(hass, "set_temperature", temperature=72, hvac_mode="cool")
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "cool"
    ent = ent_of(hass)
    ent._cool_since -= minutes * 60
    ent._last_switch -= 3600          # past the compressor minimum
    return ent


async def tick(hass, ent):
    await ent._control(user=False); await hass.async_block_till_done()


async def test_dry_after_long_cool_then_speed_restored(hass, setup):
    unit, _ = setup
    await svc(hass, "set_fan_mode", fan_mode="High")
    ent = await cool_for(hass, unit, 12)
    await room(hass, 71.5)                              # target reached
    later(hass, 12); await hass.async_block_till_done()
    a = hass.states.get(W).attributes
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"
    assert a["dry_cycle_active"] and a["dry_cycle_until"] and a["last_cool_session_minutes"] >= 12
    ent._dry_until -= 16 * 60                           # cycle over
    await tick(hass, ent)
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "high"   # Fan keep on: user speed
    assert not hass.states.get(W).attributes["dry_cycle_active"]


async def test_no_dry_after_short_cool(hass, setup):
    unit, _ = setup
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.master_bedroom_fan_keep"}, blocking=True)
    await hass.async_block_till_done()
    ent = await cool_for(hass, unit, 4)
    await room(hass, 71.5)
    assert unit.hvac_mode == "off"
    assert not hass.states.get(W).attributes["dry_cycle_active"]


async def test_dry_runs_after_off_then_unit_off(hass, setup):
    unit, _ = setup
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.master_bedroom_fan_keep"}, blocking=True)
    await hass.async_block_till_done()
    ent = await cool_for(hass, unit, 30)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    later(hass, 12); await hass.async_block_till_done()
    assert hass.states.get(W).state == "off"
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"
    ent._dry_until -= 16 * 60
    ent._last_switch -= 3600
    await tick(hass, ent)
    assert unit.hvac_mode == "off"


async def test_heat_cancels_dry(hass, setup):
    unit, _ = setup
    ent = await cool_for(hass, unit, 30)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    assert ent._dry_active()
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    assert unit.hvac_mode == "heat" and not ent._dry_active()


async def test_cooling_again_cancels_dry(hass, setup):
    unit, _ = setup
    ent = await cool_for(hass, unit, 30)
    await room(hass, 71.5)
    assert unit.hvac_mode == "fan_only" and ent._dry_active()
    ent._last_switch -= 3600
    await room(hass, 74)                                 # needs cooling again
    assert unit.hvac_mode == "cool" and not ent._dry_active()


async def test_restart_mid_cycle_resumes(hass, setup):
    unit, entry = setup
    ent = await cool_for(hass, unit, 30)
    await room(hass, 71.5)
    until = ent._dry_until
    assert ent._dry_active()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    ent = ent_of(hass)
    assert ent._dry_until == until and ent._dry_active()
    await tick(hass, ent)
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"


async def dry_running(hass, unit):
    ent = await cool_for(hass, unit, 30)
    await room(hass, 71.5)
    later(hass, 12); await hass.async_block_till_done()
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low" and ent._dry_active()
    assert ent._dry_confirmed
    return ent


async def test_remote_mode_change_in_first_90s_cancels(hass, setup):
    unit, _ = setup
    ent = await dry_running(hass, unit)
    unit.remote(mode="cool")                          # well inside 90 s of our commands
    await hass.async_block_till_done()
    a = hass.states.get(W).attributes
    assert not a["dry_cycle_active"] and a["dry_cycle_until"] is None
    assert a["dry_cycle_last_result"].startswith("cancelled: unit changed by remote (mode cool")
    assert hass.states.get(W).state == "cool"          # remote mode copied; room 71.5 < 72: idle
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"   # Fan keep on, user's speed (Low)


async def test_remote_off_cancels_and_thermostat_off(hass, setup):
    unit, _ = setup
    ent = await dry_running(hass, unit)
    unit.remote(mode="off")
    await hass.async_block_till_done()
    assert hass.states.get(W).state == "off" and unit.hvac_mode == "off"
    assert not ent._dry_active()


async def test_remote_fan_speed_cancels_and_is_kept(hass, setup):
    unit, _ = setup
    ent = await dry_running(hass, unit)
    unit._attr_fan_mode = "high"; unit.async_write_ha_state()
    await hass.async_block_till_done()
    assert not ent._dry_active()
    assert hass.states.get(W).attributes["fan_mode"] == "High" and unit.fan_mode == "high"
    assert unit.hvac_mode == "fan_only"


async def test_remote_setpoint_cancels(hass, setup):
    unit, _ = setup
    ent = await dry_running(hass, unit)
    unit.remote(temp=75)
    await hass.async_block_till_done()
    assert not ent._dry_active()
    assert "setpoint 75" in hass.states.get(W).attributes["dry_cycle_last_result"]


async def test_slow_unit_reporting_late_is_not_a_cancel(hass, setup):
    unit, _ = setup
    real_mode, real_fan = unit.async_set_hvac_mode, unit.async_set_fan_mode
    from homeassistant.helpers.event import async_call_later

    async def slow_mode(hvac_mode):
        unit.calls.append(("mode", hvac_mode))
        async def report(_now):
            unit._attr_fan_mode = "auto"; unit.async_write_ha_state()   # an in-between report
            await real_mode(hvac_mode)
        async_call_later(hass, 8, report)

    async def slow_fan(fan_mode):
        unit.calls.append(("fan", fan_mode))
        async def report(_now):
            await real_fan(fan_mode)
        async_call_later(hass, 4, report)
    ent = await cool_for(hass, unit, 30)
    unit.async_set_hvac_mode, unit.async_set_fan_mode = slow_mode, slow_fan
    await room(hass, 71.5)
    for s in (5, 9, 14, 20, 26):
        later(hass, s); await hass.async_block_till_done()
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"
    assert ent._dry_active() and ent._dry_confirmed


async def test_thermostat_change_cancels_and_applies(hass, setup):
    unit, _ = setup
    ent = await dry_running(hass, unit)
    await svc(hass, "set_fan_mode", fan_mode="Medium")
    assert not ent._dry_active() and unit.fan_mode == "medium"
    assert hass.states.get(W).attributes["dry_cycle_last_result"].startswith("cancelled: thermostat fan speed")


async def test_restart_after_cancel_does_not_resume(hass, setup):
    unit, entry = setup
    ent = await dry_running(hass, unit)
    unit.remote(temp=75); await hass.async_block_till_done()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    ent = ent_of(hass)
    assert not ent._dry_active()
    assert hass.states.get(W).attributes["dry_cycle_last_result"].startswith("cancelled")
