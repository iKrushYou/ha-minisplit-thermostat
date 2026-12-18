"""What HomeKit-style clients see: thresholds follow the target in Heat/Cool, fan is idle."""
from .test_control import W, room, setup, svc  # noqa: F401


def attrs(hass):
    return hass.states.get(W).attributes


async def test_thresholds_follow_target_and_range_kept(hass, setup):
    unit, entry = setup
    await svc(hass, "set_temperature", target_temp_low=64, target_temp_high=76, hvac_mode="heat_cool")
    assert (attrs(hass)["target_temp_low"], attrs(hass)["target_temp_high"]) == (64, 76)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    a = attrs(hass)
    assert (a["temperature"], a["target_temp_low"], a["target_temp_high"]) == (68, 68, 76)
    # HomeKit's dial in Heat writes the heating threshold (with the cooling one).
    await svc(hass, "set_temperature", target_temp_low=70, target_temp_high=76)
    a = attrs(hass)
    assert (a["temperature"], a["target_temp_low"], a["range_low"]) == (70, 70, 64)
    await svc(hass, "set_temperature", temperature=73, hvac_mode="cool")
    a = attrs(hass)
    assert (a["target_temp_low"], a["target_temp_high"]) == (64, 73)
    await svc(hass, "set_hvac_mode", hvac_mode="heat_cool")
    assert (attrs(hass)["target_temp_low"], attrs(hass)["target_temp_high"]) == (64, 76)
    await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    await svc(hass, "set_hvac_mode", hvac_mode="heat")
    await svc(hass, "set_hvac_mode", hvac_mode="heat_cool")
    assert (attrs(hass)["target_temp_low"], attrs(hass)["target_temp_high"]) == (64, 76)


async def test_fan_keep_running_is_idle_not_fan(hass, setup):
    unit, _ = setup
    await room(hass, 72)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    assert unit.hvac_mode == "fan_only"                   # Fan keep on
    assert attrs(hass)["hvac_action"] == "idle"
    await svc(hass, "set_hvac_mode", hvac_mode="fan_only")
    assert attrs(hass)["hvac_action"] == "fan"
