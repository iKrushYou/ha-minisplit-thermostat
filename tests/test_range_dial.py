"""Heat/Cool reports only its range, so the dial shows two handles."""
from .test_control import W, room, setup, svc  # noqa: F401


def attrs(hass):
    return hass.states.get(W).attributes


async def test_range_only_in_heat_cool(hass, setup):
    unit, entry = setup
    await room(hass, 70)
    await svc(hass, "set_temperature", temperature=69, hvac_mode="heat")
    assert attrs(hass)["temperature"] == 69
    await svc(hass, "set_hvac_mode", hvac_mode="heat_cool")
    a = attrs(hass)
    assert a["temperature"] is None
    assert a["target_temp_low"] is not None and a["target_temp_high"] is not None
    # The dialog's two handles.
    await svc(hass, "set_temperature", target_temp_low=67, target_temp_high=73)
    a = attrs(hass)
    assert (a["temperature"], a["target_temp_low"], a["target_temp_high"]) == (None, 67, 73)
    # The Heat target survives a restart in Heat/Cool, and comes back with Heat.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    a = attrs(hass)
    assert (a["temperature"], a["target_temp_low"], a["target_temp_high"]) == (None, 67, 73)
    for mode in ("heat", "cool", "fan_only", "off"):
        await svc(hass, "set_hvac_mode", hvac_mode=mode)
        assert attrs(hass)["temperature"] == 69, mode
    await svc(hass, "set_hvac_mode", hvac_mode="heat")
    assert attrs(hass)["target_temp_low"] == 69            # HomeKit's heating threshold


async def test_away_shows_range_and_returns_to_heat_target(hass, setup):
    await room(hass, 70)
    await svc(hass, "set_temperature", temperature=69, hvac_mode="heat")
    await svc(hass, "set_preset_mode", preset_mode="away")
    a = attrs(hass)
    assert hass.states.get(W).state == "heat_cool"
    assert (a["temperature"], a["target_temp_low"], a["target_temp_high"]) == (None, 50, 85)
    await svc(hass, "set_preset_mode", preset_mode="none")
    assert hass.states.get(W).state == "heat" and attrs(hass)["temperature"] == 69
