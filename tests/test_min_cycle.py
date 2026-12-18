"""The minimum cycle only protects a running compressor."""
from .test_control import W, room, setup, svc  # noqa: F401


def ent_of(hass):
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


async def control(hass):
    await ent_of(hass)._control(user=False); await hass.async_block_till_done()


async def test_fan_only_to_heat_never_waits(hass, setup):
    unit, _ = setup
    await room(hass, 70)
    await svc(hass, "set_temperature", target_temp_low=66, target_temp_high=74, hvac_mode="heat_cool")
    assert unit.hvac_mode == "fan_only"
    ent_of(hass)._last_switch = __import__("time").monotonic()   # the unit just changed mode
    await room(hass, 64)                                      # below the range
    await control(hass)
    assert unit.hvac_mode == "heat"


async def test_unavailable_blip_and_reload_dont_arm_the_gate(hass, setup):
    unit, entry = setup
    await room(hass, 70)
    await svc(hass, "set_temperature", target_temp_low=66, target_temp_high=74, hvac_mode="heat_cool")
    ent = ent_of(hass)
    ent._last_switch -= 3600
    hass.states.async_set(unit.entity_id, "unavailable", {}); await hass.async_block_till_done()
    unit.async_write_ha_state(); await hass.async_block_till_done()     # back as fan_only
    assert ent._last_switch < __import__("time").monotonic() - 3000
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    await room(hass, 64)
    await control(hass)
    assert unit.hvac_mode == "heat"


async def test_leaving_heat_still_waits(hass, setup):
    unit, _ = setup
    await room(hass, 60)
    await svc(hass, "set_temperature", target_temp_low=66, target_temp_high=74, hvac_mode="heat_cool")
    assert unit.hvac_mode == "heat"
    await room(hass, 76)                                      # above the range: wants cool
    await control(hass)
    assert unit.hvac_mode == "heat"
    assert "waiting" in hass.states.get(W).attributes["last_decision"]
