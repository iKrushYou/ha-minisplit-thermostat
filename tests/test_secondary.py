"""Secondary heaters (baseboards) driven by the gap between heating target and room."""
from homeassistant.setup import async_setup_component

from .test_control import SENSOR, W, room, setup, svc  # noqa: F401

BB1, BB2 = "input_boolean.bb1", "input_boolean.bb2"


async def with_heaters(hass, entry, **opts):
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"bb1": None, "bb2": None}})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "secondary_heaters": [BB1, BB2], **opts})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


def on(hass, e):
    return hass.states.get(e).state == "on"


async def settle(hass, ent):
    ent._sec_changed -= 400            # past the 5-minute minimum
    await ent._control(user=False); await hass.async_block_till_done()


async def test_start_stop_hysteresis_multiple_heaters(hass, setup):
    unit, entry = setup
    ent = await with_heaters(hass, entry)
    await room(hass, 63)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")   # gap 7: not yet
    assert not on(hass, BB1) and not on(hass, BB2)
    await room(hass, 61.5)                                                  # gap 8.5
    assert on(hass, BB1) and on(hass, BB2)
    a = hass.states.get(W).attributes
    assert a["secondary_heat_active"] and a["secondary_heat_on"] == [BB1, BB2]
    await room(hass, 63.5)                                                  # gap 6.5: keep on
    await settle(hass, ent)
    assert on(hass, BB1)
    ent._sec_changed = __import__("time").monotonic()                      # just switched
    await room(hass, 64)                                                    # gap 6: off
    assert on(hass, BB1)                                                    # minimum on time
    await settle(hass, ent)
    assert not on(hass, BB1) and not on(hass, BB2)
    assert not hass.states.get(W).attributes["secondary_heat_active"]


async def test_mode_gating_and_heat_cool_low(hass, setup):
    unit, entry = setup
    ent = await with_heaters(hass, entry)
    await room(hass, 55)
    await svc(hass, "set_hvac_mode", hvac_mode="cool")
    await settle(hass, ent)
    assert not on(hass, BB1)
    await svc(hass, "set_temperature", target_temp_low=66, target_temp_high=74, hvac_mode="heat_cool")
    await settle(hass, ent)
    assert on(hass, BB1)                                                    # 66 - 55 = 11
    await svc(hass, "set_hvac_mode", hvac_mode="fan_only")                  # mode change: off at once
    assert not on(hass, BB1)
    await svc(hass, "set_preset_mode", preset_mode="away")                  # Away holds 50
    await settle(hass, ent)
    assert not on(hass, BB1)                                                # 50 - 55 < 0


async def test_safety_sensor_unavailable_and_80_cap(hass, setup):
    unit, entry = setup
    ent = await with_heaters(hass, entry)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    assert on(hass, BB1)
    hass.states.async_set(SENSOR, "unavailable"); await hass.async_block_till_done()
    assert not on(hass, BB1)                                                # no waiting
    # Turned on by hand: left alone, except at 80 or above.
    await room(hass, 75)
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": BB2}, blocking=True)
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    assert on(hass, BB2)
    await room(hass, 80.5)
    assert not on(hass, BB2)


async def test_unload_turns_off_own_heaters_only(hass, setup):
    unit, entry = setup
    ent = await with_heaters(hass, entry)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    assert on(hass, BB1) and on(hass, BB2)
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": BB2}, blocking=True)
    await ent._control(user=False); await hass.async_block_till_done()     # no longer ours
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": BB2}, blocking=True)  # now by hand
    await ent._control(user=False); await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id); await hass.async_block_till_done()
    assert not on(hass, BB1) and on(hass, BB2)


async def test_options_reject_stop_gap_not_below_start(hass, setup):
    unit, entry = setup
    r = await hass.config_entries.options.async_init(entry.entry_id)
    opts = {"heat_drive": 88, "cool_drive": 61, "band": 1, "min_cycle_minutes": 10, "freeze_on": 45,
            "freeze_off": 50, "away_low": 50, "away_high": 85, "min_temp": 45, "max_temp": 80,
            "remote_sync": True, "speed_map": "", "secondary_start_gap": 6, "secondary_stop_gap": 6}
    r = await hass.config_entries.options.async_configure(r["flow_id"], opts)
    assert r["errors"] == {"secondary_stop_gap": "secondary_order"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**opts, "secondary_stop_gap": 4, "secondary_heaters": []})
    assert r["type"] == "create_entry" and r["data"]["secondary_heaters"] == []
