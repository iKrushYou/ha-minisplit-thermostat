"""A heater thermostat (climate entity) as secondary heat."""
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import UnitOfTemperature

from .test_control import W, room, setup, svc  # noqa: F401
from .test_secondary import settle

HT = "climate.heater"


class FakeHeater(ClimateEntity):
    _attr_name = "heater"
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_hvac_mode = HVACMode.HEAT
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    _attr_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_min_temp, _attr_max_temp = 41, 95
    _attr_target_temperature = 45

    async def async_set_temperature(self, **kw):
        if "hvac_mode" in kw:
            self._attr_hvac_mode = HVACMode(kw["hvac_mode"])
        self._attr_target_temperature = kw["temperature"]
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode):
        self._attr_hvac_mode = hvac_mode
        self.async_write_ha_state()


async def with_heater(hass, entry):
    await hass.data["climate"].async_add_entities([FakeHeater()])
    await hass.async_block_till_done()
    hass.config_entries.async_update_entry(entry, options={**entry.options, "secondary_heaters": [HT]})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return next(e for e in hass.data["climate"].entities if e.entity_id == W)


def sp(hass):
    s = hass.states.get(HT)
    return s.state, s.attributes["temperature"]


async def test_heater_thermostat_on_follow_off(hass, setup):
    unit, entry = setup
    ent = await with_heater(hass, entry)
    idle = ent._idle_setpoint(hass.states.get(HT))
    assert sp(hass) == ("heat", idle)
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")       # gap 10
    state, t = sp(hass)
    assert state == "heat" and t > idle
    assert hass.states.get(W).attributes["secondary_heat_on"] == [HT]
    on_t = t
    await svc(hass, "set_temperature", temperature=69)                        # follows target
    await settle(hass, ent)
    assert sp(hass)[1] <= on_t
    await room(hass, 66)                                                      # gap 3: off
    await settle(hass, ent)
    assert sp(hass) == ("heat", idle)
    assert hass.states.get(W).attributes["secondary_heat_on"] == []


async def test_heater_thermostat_off_when_thermostat_off(hass, setup):
    unit, entry = setup
    ent = await with_heater(hass, entry)
    idle = ent._idle_setpoint(hass.states.get(HT))
    await room(hass, 60)
    await svc(hass, "set_temperature", temperature=70, hvac_mode="heat")
    assert sp(hass)[1] > idle
    ent._sec_changed -= 400
    await svc(hass, "set_hvac_mode", hvac_mode="off")
    assert sp(hass) == ("heat", idle)
