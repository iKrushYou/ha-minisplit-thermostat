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
CONF_SECONDARY = "secondary_heaters"
CONF_SEC_START = "secondary_start_gap"
CONF_SEC_STOP = "secondary_stop_gap"
CONF_DRY = "dry_cycle"
CONF_DRY_MIN_COOL = "dry_min_cool_minutes"
CONF_DRY_MINUTES = "dry_minutes"
CONF_DRY_SPEED = "dry_fan_speed"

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
    CONF_SEC_START: 8.0,
    CONF_SEC_STOP: 6.0,
    CONF_DRY: True,
    CONF_DRY_MIN_COOL: 10,
    CONF_DRY_MINUTES: 15,
    CONF_DRY_SPEED: "Low",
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

# Secondary heat (baseboards): never run them with the room at or above this.
SECONDARY_MAX_ROOM = 80.0
# Least time between turning secondary heaters on and off (safety offs don't wait).
SECONDARY_MIN_S = 300
# A room reading older than this counts as missing.
SENSOR_STALE_S = 3600
