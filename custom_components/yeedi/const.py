"""Constants for the Yeedi integration."""

from deebot_client.events import LifeSpan

DOMAIN = "yeedi"
MANUFACTURER = "yeedi"

CONF_ACCOUNT_CREDENTIALS = "account_credentials"

# Self-hosted server (Bumper); same names as the Home Assistant Ecovacs integration.
CONF_OVERRIDE_REST_URL = "override_rest_url"
CONF_OVERRIDE_MQTT_URL = "override_mqtt_url"
CONF_VERIFY_MQTT_CERTIFICATE = "verify_mqtt_certificate"
SELF_HOSTED_KEYS = (CONF_OVERRIDE_REST_URL, CONF_OVERRIDE_MQTT_URL, CONF_VERIFY_MQTT_CERTIFICATE)
# Bumper accepts any account (a password of six characters or more): used when left empty.
LOCAL_USERNAME = "bumper@local.lan"
LOCAL_PASSWORD = "bumper"

# Only the components a robot reports get entities (``life_span.types`` of its sheet).
SUPPORTED_LIFESPANS = (
    LifeSpan.BRUSH,
    LifeSpan.FILTER,
    LifeSpan.SIDE_BRUSH,
    LifeSpan.DUST_BAG,
    LifeSpan.ROUND_MOP,
    # Station parts (M12 Pro+, M16 Infinity...).
    LifeSpan.CLEANING_SOLUTION,
    LifeSpan.MOP_WASHING_TRAY,
    LifeSpan.STRAINER,
    LifeSpan.UNIT_CARE,
)

# A consumable at this percentage or less gets a notice in Settings > Repairs.
CONSUMABLE_LOW_PERCENT = 5

# A job the robot keeps paused on its dock is carried on by "Start" for this long;
# after that, "Start" is a new full cleaning (the old job is stopped first).
RESUME_PAUSED_HOURS = 6

# Options
# Robots found to keep a single map (they do not answer getMultiMapState): their ids.
CONF_SINGLE_MAP = "single_map"
CONF_STATION = "station"  # the robot has an auto-empty station (optional on some models)
# Robot error codes (deebot-client ERROR_CODES) grouped into what the user has to do.
PROBLEM_CODES: dict[int, str] = {
    0: "none",
    100: "none",
    101: "low_battery",
    102: "lifted",
    103: "wheel",
    104: "cliff_sensor",
    105: "stuck",
    106: "side_brush_worn",
    107: "filter_worn",
    108: "side_brush_tangled",
    109: "main_brush_tangled",
    110: "no_dustbin",
    111: "bumper",
    112: "laser_sensor",
    113: "main_brush_worn",
    114: "dustbin_full",
    115: "battery_fault",
    116: "front_sensor",
    117: "gyroscope",
    118: "filter_blocked",
    119: "fan",
    120: "water_tank",
    121: "mop_plate",
    125: "water_tank",
    126: "no_water_tank",
    128: "mop_plate",
    129: "mop_plate",
    203: "wheel",
    204: "wheel",
    209: "laser_sensor",
    301: "clean_water_empty",
    302: "dirty_water_full",
    303: "no_clean_water_tank",
    304: "no_dirty_water_tank",
    305: "dirty_water_full",
    306: "no_sink_filter",
    307: "station_fault",
    308: "communication",
    310: "lid_open",
    311: "dust_bag_full",
    312: "dust_bag_full",
    314: "no_water_module",
    315: "no_water_module",
    317: "station_fault",
    318: "dirty_water_full",
    319: "detergent_low",
    322: "clean_water_empty",
    323: "dirty_water_full",
    1007: "mop_plugged",
    1021: "none",
    1024: "low_battery",
    1027: "dock_not_found",
    1052: "replace_mop",
    1053: "none",
    1061: "none",
    1062: "none",
    1068: "position_lost",
    1071: "none",
    1088: "position_lost",
    1094: "none",
    2036: "obstacle",
}
PROBLEM_OPTIONS: list[str] = [
    "none",
    "low_battery",
    "lifted",
    "wheel",
    "cliff_sensor",
    "stuck",
    "side_brush_worn",
    "main_brush_worn",
    "filter_worn",
    "side_brush_tangled",
    "main_brush_tangled",
    "no_dustbin",
    "bumper",
    "laser_sensor",
    "dustbin_full",
    "battery_fault",
    "front_sensor",
    "gyroscope",
    "filter_blocked",
    "fan",
    "water_tank",
    "no_water_tank",
    "mop_plate",
    "clean_water_empty",
    "dirty_water_full",
    "no_clean_water_tank",
    "no_dirty_water_tank",
    "no_sink_filter",
    "station_fault",
    "communication",
    "lid_open",
    "dust_bag_full",
    "no_water_module",
    "detergent_low",
    "mop_plugged",
    "replace_mop",
    "dock_not_found",
    "position_lost",
    "obstacle",
    "other",
]
