"""Constants for the Sunny Portal Battery integration."""

from __future__ import annotations

DOMAIN = "sunnyportal_battery"

# SMA ID (Keycloak) and Sunny Portal powered by ennexOS endpoints.
# The login flow mirrors the Sunny Portal web app (PKCE OAuth2). Approach based on
# MauroDruwel/SMA-ennexOS-cloud (MIT).
CLIENT_ID = "SPpbeOS"
AUTH_BASE = "https://login.sma.energy/auth/realms/SMA"
AUTH_URL = f"{AUTH_BASE}/protocol/openid-connect/auth"
TOKEN_URL = f"{AUTH_BASE}/protocol/openid-connect/token"
REDIRECT_URI = "https://ennexos.sunnyportal.com/dashboard/initialize"
API_BASE = "https://uiapi.sunnyportal.com/api/v1"
PORTAL_ORIGIN = "https://ennexos.sunnyportal.com"

CONF_PLANT_ID = "plant_id"
CONF_PLANT_NAME = "plant_name"
CONF_NIGHT_START = "night_start"
CONF_NIGHT_END = "night_end"
CONF_NIGHT_POWER = "night_power"
CONF_DAY_START = "day_start"
CONF_DAY_END = "day_end"

DEFAULT_NIGHT_START = "01:00"
DEFAULT_NIGHT_END = "07:00"
DEFAULT_NIGHT_POWER = 4000
DEFAULT_DAY_START = "11:00"
DEFAULT_DAY_END = "17:00"

# The kinds of one-time plan; one is set at a time. A stored plan without a kind (before 0.4.0) is a night.
KIND_NIGHT = "night"
KIND_DAY = "day"

DEFAULT_SCAN_INTERVAL_MIN = 15
MAX_TIMEFRAMES = 12

WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

STORAGE_VERSION = 1
