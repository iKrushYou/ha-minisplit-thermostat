"""Diagnostic entities mirror what the thermostat decided and learned."""
from homeassistant.helpers import entity_registry as er

from .test_approach import ent_of, tick, unit_reads
from .test_control import W, later, room, setup, svc  # noqa: F401

DEV = "master_bedroom"


def find(hass, platform, key):
    reg = er.async_get(hass)
    e = next(x for x in reg.entities.values()
             if x.platform == "minisplit_thermostat" and x.unique_id.endswith("_debug_" + key))
    assert e.entity_category == er.EntityCategory.DIAGNOSTIC
    return hass.states.get(e.entity_id)


async def test_debug_entities(hass, setup):
    unit, _ = setup
    unit_reads(unit, 70)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    later(hass, 6); await hass.async_block_till_done()
    assert float(find(hass, "sensor", "room_error").state) == 8
    assert float(find(hass, "sensor", "unit_setpoint").state) == 88
    assert float(find(hass, "sensor", "unit_bias_heat").state) == 10
    assert find(hass, "binary_sensor", "approach_active").state == "off"
    assert find(hass, "sensor", "approach_p").state == "unknown"
    dec = find(hass, "sensor", "last_decision")
    assert "heat" in dec.state and dec.attributes["tuning"]["approach_zone"] == 2.0
    await room(hass, 67)
    await tick(hass, ent_of(hass))
    assert find(hass, "binary_sensor", "approach_active").state == "on"
    assert float(find(hass, "sensor", "approach_p").state) == 2.0
    assert float(find(hass, "sensor", "approach_setpoint").state) > 70


async def test_away_binary_sensor(hass, setup):
    await room(hass, 66)
    await svc(hass, "set_temperature", temperature=68, hvac_mode="heat")
    assert find(hass, "binary_sensor", "away").state == "off"
    await svc(hass, "set_preset_mode", preset_mode="away")
    assert find(hass, "binary_sensor", "away").state == "on"
    await svc(hass, "set_preset_mode", preset_mode="none")
    assert find(hass, "binary_sensor", "away").state == "off"
