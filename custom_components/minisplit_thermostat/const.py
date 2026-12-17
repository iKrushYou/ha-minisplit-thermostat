"""Constants for Mini-split Thermostat."""

DOMAIN = "minisplit_thermostat"

CONF_UNIT = "unit_entity"
CONF_SENSOR = "sensor_entity"
CONF_HEAT_DRIVE = "heat_drive"
CONF_COOL_DRIVE = "cool_drive"
CONF_BAND = "band"
CONF_MIN_CYCLE = "min_cycle_minutes"
CONF_FREEZE_ON = "freeze_on"
CONF_FREEZE_OFF = "freeze_off"
CONF_AWAY_LOW = "away_low"
CONF_AWAY_HIGH = "away_high"
CONF_MIN_TEMP = "min_temp"
CONF_MAX_TEMP = "max_temp"
CONF_REMOTE_SYNC = "remote_sync"
CONF_FAN_SELECT = "fan_speed_select"
CONF_SPEED_MAP = "speed_map"

DEFAULTS = {
    CONF_HEAT_DRIVE: 88.0,
    CONF_COOL_DRIVE: 61.0,
    CONF_BAND: 1.0,
    CONF_MIN_CYCLE: 10,
    CONF_FREEZE_ON: 45.0,
    CONF_FREEZE_OFF: 50.0,
    CONF_AWAY_LOW: 50.0,
    CONF_AWAY_HIGH: 85.0,
    CONF_MIN_TEMP: 45.0,
    CONF_MAX_TEMP: 80.0,
    CONF_REMOTE_SYNC: True,
    # Shown fan speed = unit fan speed, one per line. Empty shows the unit's own list.
    CONF_SPEED_MAP: "Auto=Auto\nLow=Low\nMedium=Medium\nHigh=High",
}

DEFAULT_TARGET = 68.0
DEFAULT_LOW = 66.0
DEFAULT_HIGH = 74.0

# Fan modes of 0.1.0/0.1.1 ("on" = fan keep, "auto" = off when idle). Kept only to
# migrate a restored state to the Fan keep switch.
LEGACY_FAN_MODES = ["on", "auto"]

PRESET_NONE = "none"
PRESET_AWAY = "away"

# How long after we command the unit we treat its changes as our own (not the remote).
OWN_CHANGE_WINDOW_S = 90
# Delay between setting the unit's mode and its setpoint (some units drop a setpoint
# sent right after a mode change).
SETPOINT_DELAY_S = 5
TICK_INTERVAL_S = 60
# Away within this many seconds of a switch to heat_cool (what an Away scene does
# first) saves the mode from before that switch.
RECENT_MODE_CHANGE_S = 5
