# Mini-split Thermostat

A Home Assistant integration that wraps a mini-split (any `climate` entity) and drives it from a separate room temperature sensor, instead of trusting the unit's own thermometer.

The unit never gets your room target. The wrapper runs it at **full heat** or **full cool** until the room sensor reaches the target, then drops it to **idle**. Idle means fan only, or off if you choose.

## Features

- **Modes:** Off, Heat, Cool, Heat/Cool (low and high), Fan only, and Dry on units that have it.
- **Dry (dehumidify):** runs the unit's own dry mode until you change the mode; the room target isn't used, and the unit picks its own fan speed. The freeze guard still applies. Dry set on the remote or the unit's app is followed, and the dry cycle runs after it as after cooling.
- **Bang-bang control with hysteresis:**
  - It turns on once the room is `band` degrees past the target.
  - It goes idle as soon as the room reaches the target.
  - It waits a minimum time between switches.
- **Fan mode = fan speed:** the unit's fan speeds, from a fan-speed `select` entity if you set one (e.g. a Tuya 8-speed select), otherwise from the unit's own fan modes.
  - The list shown is set under Configure, one `Shown=Unit speed` per line (default `Auto=Auto`, `Low=Low`, `Medium=Medium`, `High=High`; e.g. `High=Strong`). Leave it empty to show all of the unit's speeds.
  - A unit speed that isn't in the list (set with the remote) shows as the nearest listed speed, slowest to fastest, with ties going to the slower one.
  - The speed is applied whenever the unit runs, and a speed changed with the remote is followed.
- **Fan keep:** `switch.<name>_fan_keep`, also shown in the thermostat pop-up as "Fan keep" (the swing mode slot). On runs the unit's fan while idle, off turns the unit off while idle.
- **Away preset:** holds the room between two limits (default 50–85 °F). Switching back to `none` restores your previous mode, target and range (saved in the `pre_away_*` attributes, kept across restarts). It also works from a scene that sets `heat_cool` and then `away`.
- **Freeze guard:** in every mode except Heat (Off included), it heats when the room drops below 45 °F and stops at 50 °F.
- **Secondary heat (optional):** pick one or more switches (e.g. baseboard heater relays). They turn on when the room is more than the start gap (default 8°) below the heating target (Heat target, Heat/Cool low, Away low or freeze guard), and off when the gap shrinks to the stop gap (default 6°), at least 5 minutes apart. They turn off at once when the mode stops heating or the room sensor has no recent reading, and always (even ones turned on by hand) with the room at 80 °F or above. Heaters turned on by hand are otherwise left alone. A heater **thermostat** (a climate entity, e.g. a line-voltage baseboard thermostat) can be picked too: "on" sets it to Heat at the heating target (its own sensor then acts as a safety cap, and it follows target changes), "off" parks it in Heat at 45 °F (or its minimum) as a frost guard. Attributes `secondary_heat_active`, `secondary_heat_on` and `secondary_heat_decision` show what it is doing.
- **Room sensor offset:** for a sensor that reads high or low, degrees (default 0) added to
  its reading everywhere: control, display, secondary heat and freeze guard. A positive offset
  also lowers the raw reading at which the freeze guard starts. The raw reading stays visible
  as `sensor_raw`.
- **Soft approach (on by default):** far from the target the unit runs at max heat or max cool as before. Within the approach zone (default 2°) the unit's setpoint is eased instead: the room error drives a PI controller (2 unit degrees per room degree, plus 2 per degree-hour, capped at 3), translated into the unit's own frame by a learned bias (the unit's reading minus the room, learned per mode while it runs). Modulated setpoints change at most every 2 minutes. After each cutoff it watches how far the room coasts past (for 15 minutes) and learns to stop that much early (capped under the band). Attributes `approach_active`, `approach_setpoint`, `unit_bias_heat/cool`, `learned_coast_heat/cool` and `last_overshoot` show it; learning survives restarts. Turn it off per room in the settings.
- **Boost heat:** with secondary heaters set, `switch.<name>_boost_heat` (also in the thermostat pop-up as "Boost heat", the horizontal swing slot) is the switch for them.
  - It **turns on by itself** when the secondary heat rule above starts them, and off when that rule stops them.
  - **Turn it on by hand** to run all of them right away, whatever the gap, and start the unit too. That run ends when the room is within 0.5° of the heating target (settable), after 3 hours (settable), or when the thermostat leaves Heat or Heat/Cool or goes to Away. If the room is still more than the start gap below target, the heaters stay on.
  - **Turn it off** to stop them at once and heat with the mini-split alone. They stay off until the room is back within the stop gap of the target, the thermostat stops heating, or you turn Boost on again. Freeze protection still applies.
  - The 80 °F and missing-reading limits still apply, and it survives a restart. Attributes `boost_heat`, `boost_heat_source` (`auto`/`manual`), `boost_heat_held`, `boost_heat_until` and `boost_heat_last_result` show it. While the heaters run, and for 15 minutes after, the learned offset and coast are left alone (`learning_paused`); the soft approach keeps working from the room error.
- **Diagnostic entities:** each thermostat device has diagnostic sensors (room error, unit setpoint, unit reading, soft-approach setpoint and P/I terms, learned offsets and coast, last overshoot, last decision with the current tuning as an attribute) and binary sensors (soft approach, secondary heat, dry cycle, freeze guard, Away: on while the Away preset is set, handy for dashboard visibility conditions), for charts and debugging.
- **Dry cycle after cooling (on by default):** when the unit has cooled for at least 10 minutes (settable) and the cooling run ends, it runs fan-only at Low (settable) for 15 minutes (settable) to dry the coil and help prevent mold, even if the thermostat was turned Off. Heating, or the room needing cooling again, cancels it; after it the unit returns to normal (the chosen fan speed with Fan keep on, otherwise off). It survives a restart. Changing anything on the unit during the cycle (remote or the unit's app: mode, fan speed or setpoint), or changing the thermostat (mode, target, fan speed, Fan keep or preset), cancels it at once, and that change is then applied normally; a cancelled cycle does not resume after a restart. Attributes `dry_cycle_active`, `dry_cycle_until`, `dry_cycle_last_result` and `last_cool_session_minutes` show it.
- **Remote sync:** a mode or setpoint change made with the unit's IR remote or app becomes the wrapper's new mode or target.
- **Restart-safe:** targets, mode, fan mode and preset are restored after a restart.
- **Thermostat card:** `custom:minisplit-thermostat-card` (also loaded on every dashboard, and listed in the card picker as "Mini-split thermostat"). One card per thermostat, laid out like a tile: icon, name and "mode · preset · room temperature" (tap for the pop-up), a −/+ target row (a low/high pair in Heat/Cool), a row of mode buttons and a fan speed dropdown. Heat/Cool is drawn half blue / half orange (cool and heat colors) on both the icon and the active mode button, instead of Home Assistant's yellow. The −/+ row hides itself while the Away preset is on, so one card replaces a Home/Away pair of tiles.

  ```yaml
  type: custom:minisplit-thermostat-card
  entity: climate.living_room_thermostat   # required
  name: Air conditioner                    # optional
  hvac_modes: [off, heat, cool, heat_cool, dry, fan_only]  # optional: which buttons, in order
  show_target: true                        # optional
  show_target_when_away: false             # optional
  show_fan: true                           # optional
  hold_action:                             # optional, navigate only
    action: navigate
    navigation_path: /custom-thermostat/thermostats
  ```
- **Room chart card:** the plugin also serves a dashboard card, `custom:room-chart-card` (loaded on every dashboard, no resource to add). It charts two sensors (e.g. temperature and humidity) with the latest values as big readouts top left and right. Hover, or drag a finger, anywhere over the chart: a vertical line snaps to the nearest point in time, highlights the dot on both lines, and the readouts show those values with the time. Config is a subset of mini-graph-card's (`entities` with `color`, `hours_to_show`, `points_per_hour`, `line_width`, `height`, `decimals`, `show.points/fill/extrema`), so a mini-graph-card can be switched by changing its type. Tap the temperature or humidity readout to open that sensor's history popup (a mouse click on the chart opens the first sensor's).
- **Diagnostics:** the `last_decision`, `unit_mode`, `unit_setpoint` and `freeze_guard` attributes show what it is doing.

## Install (HACS)

1. In HACS → ⋮ → Custom repositories, add `https://github.com/iKrushYou/ha-minisplit-thermostat` as an **Integration**.
2. Download **Mini-split Thermostat** and restart Home Assistant.
3. Go to Settings → Devices & services → Add integration → **Mini-split Thermostat**.
4. Pick the raw mini-split climate entity and the room temperature sensor.

Every number above can be changed later from the integration's **Configure** button.

## Tests

```bash
pip install pytest-homeassistant-custom-component
pytest tests
```
