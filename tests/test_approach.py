"""Soft approach: modulated setpoint near the target, learned bias and coast."""
import time

from .test_control import W, later, room, setup, svc  # noqa: F401


def ent_of(hass):
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


def attrs(hass):
    return hass.states.get(W).attributes


def unit_reads(unit, t):
    unit._attr_current_temperature = t
    unit.async_write_ha_state()


async def tick(hass, ent, dt=0.0):
    ent._bias_ts -= 120
    ent._last_sp_write -= 1000
    if ent._i_ts is not None:
        ent._i_ts -= dt
    await ent._control(user=False); await hass.async_block_till_done()


async def test_far_is_full_drive_near_is_modulated(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)                                   # bias seeds at 10
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "heat" and unit.target_temperature == 88
    assert not attrs(hass)["approach_active"]
    assert attrs(hass)["unit_bias_heat"] == 10
    await room(hass, 67)                                   # inside 2F zone, error 1
    await tick(hass, ent)
    a = attrs(hass)
    assert a["approach_active"]
    # 68 + bias + 2*1 = about 80, within a degree (bias moves a little while heating)
    assert 78 <= unit.target_temperature <= 82
    assert unit.hvac_mode == "heat"


async def test_integral_raises_setpoint_when_stuck(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    unit_reads(unit, 77)
    await room(hass, 67)
    await tick(hass, ent)
    first = unit.target_temperature
    await tick(hass, ent, dt=3600)                         # an hour stuck 1F short
    assert unit.target_temperature >= first + 1


async def test_bias_learns_while_running(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    b0 = attrs(hass)["unit_bias_heat"]
    unit_reads(unit, 80)                                   # heating: unit reads 20 above
    for _ in range(5):
        await tick(hass, ent)
    b = attrs(hass)["unit_bias_heat"]
    assert b0 < b < 20
    assert attrs(hass)["unit_bias_cool"] == b0              # not cooling: unchanged


async def test_coast_learned_and_used(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    ent._last_switch -= 3600
    await room(hass, 68)                                   # cutoff
    assert unit.hvac_mode == "fan_only"
    await room(hass, 68.8)                                 # coasts 0.8 past
    ent._coast_watch["start"] -= 1000
    await tick(hass, ent)
    a = attrs(hass)
    assert a["last_overshoot"] == 0.8 and a["learned_coast_heat"] == 0.24
    # next run stops 0.24 early
    await room(hass, 66.5)
    await tick(hass, ent)
    assert unit.hvac_mode == "heat"
    ent._last_switch -= 3600
    await room(hass, 67.8)
    await tick(hass, ent)
    assert unit.hvac_mode == "fan_only"


async def test_setpoint_writes_rate_limited_and_not_remote(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    await room(hass, 66.5)
    await tick(hass, ent)
    sp1 = unit.target_temperature
    writes = len([c for c in unit.calls if c[0] == "temp"])
    await room(hass, 67.5)                                 # wants a lower setpoint...
    await ent._control(user=False); await hass.async_block_till_done()
    assert unit.target_temperature == sp1                  # ...but not within 2 minutes
    assert "soft approach" in attrs(hass)["last_decision"]
    assert len([c for c in unit.calls if c[0] == "temp"]) == writes
    await tick(hass, ent)
    assert unit.target_temperature < sp1
    a = attrs(hass)
    assert hass.states.get(W).state == "heat"
    assert attrs(hass)["temperature"] == 68                # own writes never become the target


async def test_off_restores_full_behaviour_and_persists(hass, setup):
    unit, entry = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    ent = ent_of(hass)
    ent._coast["heat"] = 0.5
    ent.async_write_ha_state()
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert attrs(hass)["learned_coast_heat"] == 0.5 and attrs(hass)["unit_bias_heat"] == 10
    hass.config_entries.async_update_entry(entry, options={**entry.options, "soft_approach": False})
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    await room(hass, 67)
    await tick(hass, ent_of(hass))
    assert unit.target_temperature == 88 and not attrs(hass)["approach_active"]
