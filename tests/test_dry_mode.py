"""Dry (dehumidify) mode: offered when the unit has it, followed, and coil-dried after."""
import pytest
from homeassistant.exceptions import ServiceValidationError

from .test_control import KEEP, W, later, room, setup, svc  # noqa: F401
from .test_dry import ent_of, tick


async def dry_for(hass, unit, minutes):
    await svc(hass, "set_hvac_mode", hvac_mode="dry")
    later(hass, 6); await hass.async_block_till_done()
    assert unit.hvac_mode == "dry"
    ent = ent_of(hass)
    ent._cool_since -= minutes * 60
    ent._last_switch -= 3600
    return ent


async def test_dry_runs_until_changed_whatever_the_target(hass, setup):
    unit, _ = setup
    await svc(hass, "set_temperature", temperature=72, hvac_mode="cool")
    unit.calls.clear()
    ent = await dry_for(hass, unit, 30)
    for t in (78, 70, 60):
        await room(hass, t); await tick(hass, ent)
        assert unit.hvac_mode == "dry"
    st = hass.states.get(W)
    assert st.state == "dry" and st.attributes["hvac_action"] == "drying"
    assert unit.calls == [("mode", "dry")]                # no speed or setpoint pushed
    assert st.attributes["temperature"] == 72             # target kept


async def test_dry_not_offered_without_unit_support(hass, setup):
    unit, _ = setup
    assert "dry" in hass.states.get(W).attributes["hvac_modes"]
    unit._attr_hvac_modes = ["off", "heat", "cool", "fan_only"]
    unit.async_write_ha_state(); await hass.async_block_till_done()
    assert "dry" not in hass.states.get(W).attributes["hvac_modes"]
    with pytest.raises(ServiceValidationError):
        await svc(hass, "set_hvac_mode", hvac_mode="dry")


async def test_remote_dry_is_followed(hass, setup):
    unit, _ = setup
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    ent = ent_of(hass)
    ent._last_cmd -= 3600                                 # not our own change
    unit.remote(mode="dry"); await hass.async_block_till_done()
    ent._last_switch -= 3600                              # past the compressor minimum
    await tick(hass, ent)
    assert hass.states.get(W).state == "dry" and unit.hvac_mode == "dry"


async def test_coil_dry_cycle_after_dry_then_off(hass, setup):
    unit, _ = setup
    await hass.services.async_call("switch", "turn_off", {"entity_id": KEEP}, blocking=True)
    ent = await dry_for(hass, unit, 30)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    later(hass, 12); await hass.async_block_till_done()
    assert unit.hvac_mode == "fan_only" and unit.fan_mode == "low"
    assert hass.states.get(W).attributes["dry_cycle_active"]
    ent._dry_until -= 16 * 60
    await tick(hass, ent)
    assert unit.hvac_mode == "off"


async def test_short_dry_has_no_coil_dry_cycle(hass, setup):
    unit, _ = setup
    await hass.services.async_call("switch", "turn_off", {"entity_id": KEEP}, blocking=True)
    await dry_for(hass, unit, 2)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    assert unit.hvac_mode == "off"


async def test_cool_to_dry_is_one_session(hass, setup):
    unit, _ = setup
    await room(hass, 78)
    await svc(hass, "set_temperature", temperature=72, hvac_mode="cool")
    ent = ent_of(hass)
    ent._cool_since -= 30 * 60
    since = ent._cool_since
    await svc(hass, "set_hvac_mode", hvac_mode="dry")
    assert unit.hvac_mode == "dry" and ent._cool_since == since
    assert not hass.states.get(W).attributes["dry_cycle_active"]


async def test_freeze_guard_overrides_dry(hass, setup):
    unit, _ = setup
    ent = await dry_for(hass, unit, 30)
    await room(hass, 44); await tick(hass, ent)
    assert unit.hvac_mode == "heat" and hass.states.get(W).state == "dry"


async def test_dry_survives_reload(hass, setup):
    unit, entry = setup
    await dry_for(hass, unit, 5)
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    await tick(hass, ent_of(hass))
    assert hass.states.get(W).state == "dry" and unit.hvac_mode == "dry"
