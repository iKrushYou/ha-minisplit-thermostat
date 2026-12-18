"""Room sensor offset."""
from .test_approach import attrs, unit_reads
from .test_control import W, room, setup, svc  # noqa: F401
from .test_debug import find


def ent_of(hass):
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


async def use(hass, entry, **opts):
    hass.config_entries.async_update_entry(entry, options={**entry.options, **opts})
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_default_changes_nothing(hass, setup):
    await room(hass, 67)
    a = attrs(hass)
    assert (a["current_temperature"], a["sensor_raw"], a["sensor_offset"]) == (67, 67, 0)


async def test_offset_drives_control_and_display(hass, setup):
    unit, entry = setup
    await use(hass, entry, sensor_offset=4.5)
    await room(hass, 66)                                   # really 70.5
    a = attrs(hass)
    assert a["sensor_raw"] == 66 and 70 <= a["current_temperature"] <= 71
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    assert unit.hvac_mode == "fan_only"                    # warm enough
    assert float(find(hass, "sensor", "room_raw").state) == 66
    assert float(find(hass, "sensor", "room_corrected").state) == 70.5
    assert float(find(hass, "sensor", "room_error").state) == -2.5
    await room(hass, 62)                                   # really 66.5
    assert unit.hvac_mode == "heat"


async def test_offset_reaches_secondary_and_freeze_guard(hass, setup):
    unit, entry = setup
    await use(hass, entry, sensor_offset=-3)
    await room(hass, 47)                                   # really 44: freeze guard
    assert ent_of(hass)._fresh_room() == 44
    assert attrs(hass)["freeze_guard"] and unit.hvac_mode == "heat"


async def test_learned_unit_offset_shifts_with_it(hass, setup):
    unit, entry = setup
    unit_reads(unit, 75)
    await room(hass, 65)
    ent = ent_of(hass)
    ent._bias["heat"] = 10.0
    ent.async_write_ha_state()
    await use(hass, entry, sensor_offset=4)                # reloads twice: shifted once
    assert attrs(hass)["unit_bias_heat"] == 6
