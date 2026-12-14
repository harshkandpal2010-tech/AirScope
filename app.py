import html
import math
import altair as alt
import pandas as pd
import pydeck as pdk
import requests
import streamlit as st

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 15

QUICK_CITIES = [
    ("🇮🇳 New Delhi", "New Delhi"),
    ("🇬🇧 London", "London"),
    ("🇯🇵 Tokyo", "Tokyo"),
    ("🇺🇸 New York", "New York"),
    ("🇨🇭 Zurich", "Zurich"),
    ("🇸🇬 Singapore", "Singapore"),
]

st.set_page_config(page_title="AirScope | Live AQI", page_icon="🌿", layout="wide")


# ═══════════════════════════════════════════════════════════
#  API Clients
# ═══════════════════════════════════════════════════════════
@st.cache_data(ttl=3600, show_spinner=False)
def find_city(name):
    """Look up top matching city coordinates via Open-Meteo Geocoding API."""
    response = requests.get(
        GEOCODING_URL,
        params={"name": name, "count": 1, "language": "en", "format": "json"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return (response.json().get("results") or [None])[0]


@st.cache_data(ttl=600, show_spinner=False)
def get_air_quality(latitude, longitude):
    """Fetch current pollutants, US/EU AQI, UV index, and 48h hourly forecast."""
    response = requests.get(
        AIR_QUALITY_URL,
        params={
            "latitude": latitude,
            "longitude": longitude,
            "current": (
                "us_aqi,european_aqi,pm2_5,pm10,carbon_monoxide,"
                "nitrogen_dioxide,sulphur_dioxide,ozone,uv_index"
            ),
            "hourly": "us_aqi,european_aqi,pm2_5,pm10",
            "forecast_days": 2,
            "timezone": "auto",
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


@st.cache_data(ttl=600, show_spinner=False)
def get_weather(latitude, longitude):
    """Fetch companion weather metrics (AccuWeather/IQAir context). Fails softly."""
    try:
        response = requests.get(
            WEATHER_URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": (
                    "temperature_2m,relative_humidity_2m,apparent_temperature,"
                    "wind_speed_10m,wind_direction_10m,surface_pressure,weather_code"
                ),
                "timezone": "auto",
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None


@st.cache_data(ttl=600, show_spinner=False)
def get_area_estimates(latitude, longitude, radius_km):
    """Sample the model grid around a center point; these are not physical stations."""
    directions = [
        ("Center", 0, 0),
        ("North", 0, 1),
        ("Northeast", 1, 1),
        ("East", 1, 0),
        ("Southeast", 1, -1),
        ("South", 0, -1),
        ("Southwest", -1, -1),
        ("West", -1, 0),
        ("Northwest", -1, 1),
    ]
    latitudes, longitudes = [], []
    for _, east, north in directions:
        scale = 1 / math.sqrt(2) if east and north else 1
        latitudes.append(latitude + north * radius_km * scale / 111.0)
        longitude_scale = max(0.15, math.cos(math.radians(latitude)))
        longitudes.append(longitude + east * radius_km * scale / (111.0 * longitude_scale))

    response = requests.get(
        AIR_QUALITY_URL,
        params={
            "latitude": ",".join(f"{v:.5f}" for v in latitudes),
            "longitude": ",".join(f"{v:.5f}" for v in longitudes),
            "current": "us_aqi,european_aqi,pm2_5,pm10,carbon_monoxide,nitrogen_dioxide",
            "timezone": "auto",
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict):
        payload = [payload]
    return [
        {
            "area": d[0],
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            **(item.get("current") or {}),
        }
        for d, item in zip(directions, payload)
    ]


# ═══════════════════════════════════════════════════════════
#  Domain Helpers & Reference Tables
# ═══════════════════════════════════════════════════════════
US_TIERS = [
    (50, "Good", "0–50", "#10b981", "🟢", "Air quality is satisfactory and poses little or no risk."),
    (100, "Moderate", "51–100", "#f59e0b", "🟡", "Acceptable quality; sensitive individuals should limit prolonged exertion."),
    (150, "Unhealthy for Sensitive Groups", "101–150", "#f97316", "🟠", "Sensitive groups may experience health effects; general public unlikely."),
    (200, "Unhealthy", "151–200", "#ef4444", "🔴", "Everyone may begin to experience health effects; reduce outdoor exertion."),
    (300, "Very Unhealthy", "201–300", "#a855f7", "🟣", "Health alert: risk of serious health effects for everyone."),
    (float("inf"), "Hazardous", "301+", "#dc2626", "🟤", "Emergency health warning: everyone should avoid outdoor exposure."),
]

EU_TIERS = [
    (20, "Good", "0–20", "#10b981", "🟢", "Clean European AQI band — ideal for all outdoor activities."),
    (40, "Fair", "21–40", "#84cc16", "🟢", "Fair air quality with minimal health impact."),
    (60, "Moderate", "41–60", "#f59e0b", "🟡", "Moderate pollution; sensitive individuals should stay alert."),
    (80, "Poor", "61–80", "#f97316", "🟠", "Poor air quality; consider reducing intense outdoor activity."),
    (100, "Very Poor", "81–100", "#ef4444", "🔴", "Very poor air quality; avoid strenuous outdoor exertion."),
    (float("inf"), "Extremely Poor", "101+", "#a855f7", "🟣", "Extremely poor air quality; stay indoors where possible."),
]

POLLUTANT_INFO = {
    "pm2_5": {
        "symbol": "PM2.5",
        "name": "Fine Particles",
        "icon": "🔬",
        "desc": "Inhalable particles ≤2.5 µm",
        "who_limit": 15.0,
        "max_scale": 150.0,
    },
    "pm10": {
        "symbol": "PM10",
        "name": "Coarse Dust",
        "icon": "💨",
        "desc": "Particulate matter ≤10 µm",
        "who_limit": 45.0,
        "max_scale": 300.0,
    },
    "ozone": {
        "symbol": "O₃",
        "name": "Ozone",
        "icon": "☀️",
        "desc": "Ground-level photochemical gas",
        "who_limit": 100.0,
        "max_scale": 240.0,
    },
    "nitrogen_dioxide": {
        "symbol": "NO₂",
        "name": "Nitrogen Dioxide",
        "icon": "🚗",
        "desc": "Traffic & combustion emission",
        "who_limit": 25.0,
        "max_scale": 200.0,
    },
    "sulphur_dioxide": {
        "symbol": "SO₂",
        "name": "Sulphur Dioxide",
        "icon": "🏭",
        "desc": "Industrial & fuel emission",
        "who_limit": 40.0,
        "max_scale": 250.0,
    },
    "carbon_monoxide": {
        "symbol": "CO",
        "name": "Carbon Monoxide",
        "icon": "🔥",
        "desc": "Incomplete combustion gas",
        "who_limit": 4000.0,
        "max_scale": 15000.0,
    },
}

WMO_CODES = {
    0: ("☀️", "Clear Sky"),
    1: ("🌤️", "Mainly Clear"),
    2: ("⛅", "Partly Cloudy"),
    3: ("☁️", "Overcast"),
    45: ("🌫️", "Foggy"),
    48: ("🌫️", "Rime Fog"),
    51: ("🌦️", "Light Drizzle"),
    53: ("🌦️", "Drizzle"),
    55: ("🌧️", "Dense Drizzle"),
    61: ("🌧️", "Light Rain"),
    63: ("🌧️", "Moderate Rain"),
    65: ("🌧️", "Heavy Rain"),
    71: ("🌨️", "Light Snow"),
    73: ("🌨️", "Snow"),
    75: ("❄️", "Heavy Snow"),
    80: ("🌦️", "Rain Showers"),
    81: ("🌧️", "Heavy Showers"),
    95: ("⛈️", "Thunderstorm"),
}


def get_aqi_status(value, scale="US AQI"):
    """Return (label, color, emoji, advice) for a US EPA or EU EAQI value."""
    if value is None:
        return "Unavailable", "#64748b", "⚪", "AQI reading is unavailable."
    tiers = EU_TIERS if scale == "EU AQI" else US_TIERS
    for ceiling, label, _, color, emoji, advice in tiers:
        if value <= ceiling:
            return label, color, emoji, advice
    return tiers[-1][1], tiers[-1][3], tiers[-1][4], tiers[-1][5]


def get_dominant_pollutant(current):
    """Identify which pollutant has the highest ratio against WHO guidelines."""
    best_symbol, best_ratio, best_val = None, -1.0, None
    for key, info in POLLUTANT_INFO.items():
        raw = current.get(key)
        try:
            fval = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            fval = None
        if fval is None:
            continue
        ratio = fval / info["who_limit"]
        if ratio > best_ratio:
            best_ratio = ratio
            best_symbol = info["symbol"]
            best_val = fval
    return best_symbol, best_val, best_ratio


def get_health_recommendations(us_aqi):
    """Generate IQAir / AQI.in style 4-card actionable lifestyle guidance."""
    if us_aqi is None:
        return [
            ("😷", "Mask Protection", "Check Locally", "#64748b", "Live reading unavailable."),
            ("🏃", "Outdoor Activity", "Use Caution", "#64748b", "Check local conditions first."),
            ("🪟", "Ventilation", "Standard", "#64748b", "Monitor indoor comfort."),
            ("🌬️", "Air Purifier", "Auto Mode", "#64748b", "Keep filters maintained."),
        ]
    if us_aqi <= 50:
        return [
            ("😷", "Mask Protection", "Not Needed", "#10b981", "Clean air — breathe comfortably outdoors without a mask."),
            ("🏃", "Outdoor Exercise", "Ideal", "#10b981", "Great conditions for running, cycling, and outdoor sports."),
            ("🪟", "Open Windows", "Recommended", "#10b981", "Open windows to circulate fresh natural air indoors."),
            ("🌬️", "Air Purifier", "Optional", "#10b981", "Natural air quality is clean; keep purifier on eco/standby."),
        ]
    if us_aqi <= 100:
        return [
            ("😷", "Mask Protection", "Sensitive Only", "#f59e0b", "Sensitive groups may wear a mask near busy traffic corridors."),
            ("🏃", "Outdoor Exercise", "Acceptable", "#f59e0b", "Fine for most; sensitive individuals should pace intense workouts."),
            ("🪟", "Open Windows", "Moderate", "#f59e0b", "Ventilate briefly during cooler morning or low-traffic hours."),
            ("🌬️", "Air Purifier", "Low / Auto", "#f59e0b", "Run indoor purifier on low if sensitive to dust or pollen."),
        ]
    if us_aqi <= 150:
        return [
            ("😷", "Mask Protection", "Recommended", "#f97316", "Wear an N95/KN95 mask outdoors if you have asthma or allergies."),
            ("🏃", "Outdoor Exercise", "Limit Duration", "#f97316", "Shorten intense outdoor workouts and take frequent breaks."),
            ("🪟", "Open Windows", "Keep Closed", "#f97316", "Keep windows closed during peak traffic and afternoon haze."),
            ("🌬️", "Air Purifier", "Medium Mode", "#f97316", "Run HEPA air purifier indoors to keep PM2.5 low."),
        ]
    return [
        ("😷", "Mask Protection", "N95 Required", "#ef4444", "Wear a tight-fitting N95/FFP2 respirator whenever outside."),
        ("🏃", "Outdoor Exercise", "Avoid Outdoors", "#ef4444", "Move all workouts indoors until air quality improves."),
        ("🪟", "Open Windows", "Seal Shut", "#ef4444", "Keep windows & doors sealed to block outdoor particulate intrusion."),
        ("🌬️", "Air Purifier", "High / Turbo", "#ef4444", "Run HEPA filtration continuously in living and sleeping rooms."),
    ]


def decode_weather_code(code):
    """Map WMO weather interpretation code to (icon, short label)."""
    if code is None:
        return "🌡️", "Live Weather"
    try:
        return WMO_CODES.get(int(code), ("🌤️", "Fair"))
    except (TypeError, ValueError):
        return "🌤️", "Fair"


def wind_compass(degrees):
    """Convert bearing degrees into compass label and directional arrow."""
    if degrees is None:
        return "—", 0
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    idx = int((float(degrees) + 22.5) // 45) % 8
    return dirs[idx], int(round(float(degrees)))


def uv_category(uv):
    """Return (label, color) for UV index."""
    if uv is None:
        return "—", "#7aab8e"
    if uv < 3:
        return "Low", "#10b981"
    if uv < 6:
        return "Moderate", "#f59e0b"
    if uv < 8:
        return "High", "#f97316"
    if uv < 11:
        return "Very High", "#ef4444"
    return "Extreme", "#a855f7"


def hex_to_rgb(hex_color):
    """Convert '#rrggbb' to [r, g, b]."""
    h = hex_color.lstrip("#")
    return [int(h[i : i + 2], 16) for i in (0, 2, 4)]


def safe_float(val):
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def raw_html(html_str):
    """Render HTML cleanly without Markdown converting indented lines into code blocks."""
    clean = "".join(line.strip() for line in html_str.splitlines() if line.strip())
    st.markdown(clean, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════
#  CSS + Animated Flying Birds
# ═══════════════════════════════════════════════════════════
GLOBAL_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800;900&display=swap');

:root {
  color-scheme: dark;
  --glass-bg: rgba(6, 42, 27, 0.30);
  --glass-bg-hover: rgba(10, 56, 36, 0.38);
  --glass-blur: blur(30px) saturate(1.7) brightness(1.06);
  --glass-border: rgba(110, 230, 160, 0.15);
  --glass-shadow: 0 20px 55px rgba(0,0,0,0.50),
                  inset 0 1px 0 rgba(200,255,225,0.12),
                  inset 0 -1px 0 rgba(0, 70, 35, 0.10);
  --teal: #10b981;
  --teal-light: #34d399;
  --text-primary: #e6fff2;
  --text-muted: #8abf9e;
  --text-faint: #55856a;
}

/* ── Transparent App over Deep Emerald Atmospheric Sky ── */
html, body {
  background:
    radial-gradient(ellipse 70% 50% at 18% 8%,  rgba(8,95,65,0.52) 0%, transparent 60%),
    radial-gradient(ellipse 60% 45% at 84% 25%, rgba(14,74,112,0.42) 0%, transparent 55%),
    radial-gradient(ellipse 55% 60% at 50% 92%, rgba(5,68,45,0.40) 0%, transparent 60%),
    linear-gradient(170deg, #020b08 0%, #031210 35%, #05110e 65%, #020907 100%) !important;
  background-attachment: fixed !important;
}
.stApp {
  background: transparent !important;
  font-family: 'Inter', sans-serif;
  color: var(--text-primary);
}
[data-testid="stHeader"] { background: transparent !important; }
[data-testid="stMain"] { position: relative; z-index: 1; }
.block-container { max-width: 1120px; padding-top: 1.1rem; padding-bottom: 3rem; }
.stMarkdown, [data-testid="stMarkdownContainer"] { color: var(--text-muted); }
h1, h2, h3 { color: var(--text-primary) !important; }
[data-testid="stCaptionContainer"] { color: var(--text-faint); font-size: 12px; }

/* ── Flying Birds Background ── */
.birds-bg { position: fixed; inset: 0; pointer-events: none; z-index: 0; overflow: hidden; }
.bird { position: absolute; display: flex; align-items: flex-end; gap: 0; }
.wing {
  border-top-left-radius: 100% 100%; border-top-right-radius: 100% 100%;
  border-top: 2px solid currentColor; border-left: 1px solid transparent; border-right: 1px solid transparent;
  background: transparent;
}
.wl { transform-origin: right bottom; animation: wflap ease-in-out infinite alternate; }
.wr { transform-origin: left bottom; animation: wflap ease-in-out infinite alternate-reverse; }
@keyframes wflap { from { transform: rotate(8deg); } to { transform: rotate(-28deg); } }
.sz-xs .wing { width: 9px; height: 4px; }
.sz-s .wing { width: 13px; height: 6px; }
.sz-m .wing { width: 20px; height: 9px; }
.sz-l .wing { width: 28px; height: 12px; }
.sp-xs .wing { animation-duration: 0.75s; }
.sp-s .wing { animation-duration: 0.60s; }
.sp-m .wing { animation-duration: 0.46s; }
.sp-l .wing { animation-duration: 0.36s; }
@keyframes fly-ltr { from { left: -200px; } to { left: calc(100vw + 200px); } }
@keyframes fly-rtl { from { left: calc(100vw + 200px); } to { left: -200px; } }
@keyframes drift-a { 0%,100% { margin-top: 0; } 50% { margin-top: -18px; } }
@keyframes drift-b { 0%,100% { margin-top: 0; } 50% { margin-top: -12px; } }
@keyframes drift-c { 0%,100% { margin-top: -8px; } 50% { margin-top: 10px; } }
.b1  { top:  7%; color: rgba(140,230,170,0.55); animation: fly-ltr 22s linear infinite     , drift-a 4.0s ease-in-out infinite; }
.b2  { top: 16%; color: rgba(130,210,160,0.38); animation: fly-ltr 32s linear infinite -11s, drift-b 5.5s ease-in-out infinite 1.2s; }
.b3  { top: 26%; color: rgba(150,235,175,0.65); animation: fly-ltr 18s linear infinite  -5s, drift-a 3.2s ease-in-out infinite 0.4s; }
.b4  { top: 11%; color: rgba(120,200,150,0.30); animation: fly-rtl 29s linear infinite  -3s, drift-c 4.8s ease-in-out infinite 2.0s; }
.b5  { top: 38%; color: rgba(140,220,165,0.42); animation: fly-ltr 37s linear infinite -18s, drift-b 6.0s ease-in-out infinite 3.1s; }
.b6  { top:  4%; color: rgba(115,205,145,0.22); animation: fly-ltr 44s linear infinite -22s, drift-a 7.2s ease-in-out infinite 0.0s; }
.b7  { top: 46%; color: rgba(145,225,170,0.48); animation: fly-rtl 20s linear infinite  -7s, drift-c 3.0s ease-in-out infinite 1.5s; }
.b8  { top: 20%; color: rgba(155,235,180,0.60); animation: fly-ltr 16s linear infinite -13s, drift-a 3.8s ease-in-out infinite 0.9s; }
.b9  { top: 55%; color: rgba(120,210,150,0.28); animation: fly-rtl 35s linear infinite -26s, drift-b 5.0s ease-in-out infinite 2.4s; }
.b10 { top: 32%; color: rgba(130,215,155,0.35); animation: fly-ltr 26s linear infinite  -9s, drift-c 4.2s ease-in-out infinite 1.0s; }

/* ── Glass Bottle Top Header ── */
.hero-header {
  position: relative; display: flex; align-items: center; gap: 16px;
  padding: 18px 26px; margin-bottom: 18px; border-radius: 24px;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); overflow: hidden;
}
.hero-header::before {
  content: ''; position: absolute; top: 0; left: 10%; width: 42%; height: 1px;
  background: linear-gradient(90deg, transparent, rgba(200,255,220,0.38), transparent); pointer-events: none;
}
.hero-header::after {
  content: ''; position: absolute; top: 10%; left: 4%; width: 4px; height: 70%;
  background: linear-gradient(180deg, rgba(220,255,235,0.12), transparent); border-radius: 3px; pointer-events: none;
}
.hero-orb {
  flex: 0 0 50px; width: 50px; height: 50px; border-radius: 16px;
  background: linear-gradient(145deg, #10b981, #047857);
  display: flex; align-items: center; justify-content: center; font-size: 26px;
  box-shadow: 0 8px 28px rgba(16,185,129,0.45); animation: orb-pulse 3s ease-in-out infinite;
}
@keyframes orb-pulse {
  0%,100% { box-shadow: 0 8px 28px rgba(16,185,129,0.40); }
  50% { box-shadow: 0 8px 38px rgba(16,185,129,0.72); }
}
.hero-title { font-size: 24px; font-weight: 800; color: #e6fff2; letter-spacing: -0.5px; line-height: 1.15; }
.hero-sub { font-size: 12.5px; color: var(--text-muted); margin-top: 2px; }
.hero-badges { margin-left: auto; display: flex; align-items: center; gap: 10px; }
.hero-pill {
  padding: 5px 12px; border-radius: 999px; font-size: 11px; font-weight: 600;
  background: rgba(16,185,129,0.10); border: 1px solid rgba(52,211,153,0.22); color: #a7f3d0;
}
.hero-live {
  display: flex; align-items: center; gap: 7px; padding: 5px 12px; border-radius: 999px;
  background: rgba(16,185,129,0.14); border: 1px solid rgba(52,211,153,0.30);
  font-size: 11px; font-weight: 700; color: var(--teal-light); letter-spacing: 0.6px;
}
.live-dot {
  width: 7px; height: 7px; border-radius: 50%; background: var(--teal-light);
  animation: dot-blink 1.6s ease-in-out infinite;
}
@keyframes dot-blink { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.25; transform: scale(0.6); } }

/* ── Forms, Inputs, Quick Buttons & Controls ── */
[data-testid="stForm"] {
  background: rgba(5,38,24,0.30) !important;
  border: 1px solid var(--glass-border) !important;
  border-radius: 20px !important;
  padding: 12px 16px !important;
  backdrop-filter: var(--glass-blur) !important;
  -webkit-backdrop-filter: var(--glass-blur) !important;
  box-shadow: var(--glass-shadow) !important;
}
input[type="text"] {
  background: rgba(4,22,14,0.68) !important;
  color: var(--text-primary) !important;
  border: 1px solid rgba(60,180,110,0.24) !important;
  border-radius: 12px !important;
  min-height: 42px !important;
}
input[type="text"]:focus {
  border-color: rgba(52,211,153,0.60) !important;
  box-shadow: 0 0 0 3px rgba(16,185,129,0.16) !important;
}
button[kind="primaryFormSubmit"], button[kind="primary"] {
  background: linear-gradient(135deg, #10b981, #047857) !important;
  color: #ffffff !important; border: 0 !important; border-radius: 12px !important;
  font-weight: 700 !important; min-height: 42px !important;
  box-shadow: 0 4px 18px rgba(16,185,129,0.36) !important;
}
button[kind="secondary"] {
  background: rgba(8, 46, 30, 0.36) !important;
  color: #b7ebd0 !important;
  border: 1px solid rgba(110, 230, 160, 0.16) !important;
  border-radius: 999px !important;
  font-size: 12.5px !important;
  font-weight: 600 !important;
  backdrop-filter: blur(18px) !important;
  transition: all 0.2s ease !important;
}
button[kind="secondary"]:hover {
  background: rgba(16, 185, 129, 0.20) !important;
  border-color: rgba(52, 211, 153, 0.45) !important;
  color: #ffffff !important;
  transform: translateY(-1px);
}
[data-testid="stSegmentedControl"] > div {
  background: rgba(6, 40, 26, 0.45) !important;
  border: 1px solid var(--glass-border) !important;
  border-radius: 14px !important;
  padding: 3px !important;
  backdrop-filter: blur(18px) !important;
}

/* ── Location & Weather Context Strip ── */
.loc-strip {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
  padding: 14px 20px; margin: 14px 0 18px; border-radius: 18px;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
}
.loc-left { display: flex; align-items: center; gap: 12px; }
.loc-pin { font-size: 22px; }
.loc-name { font-size: 18px; font-weight: 800; color: var(--text-primary); line-height: 1.25; }
.loc-meta { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
.loc-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ctx-badge {
  display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 999px;
  background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.10);
  font-size: 12px; font-weight: 600; color: #d8f8e8;
}

/* ── Hero AQI Glass Bottle Bento Card ── */
.aqi-panel {
  display: flex; align-items: center; justify-content: space-between; gap: 28px;
  padding: 28px 32px; margin: 0 0 16px; border-radius: 28px;
  position: relative; overflow: hidden;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
  animation: panel-in 0.55s ease-out both;
}
.aqi-panel::before {
  content: ''; position: absolute; top: -85px; right: -55px; width: 280px; height: 280px;
  border-radius: 50%; background: var(--gauge-color, #10b981); opacity: 0.11;
  filter: blur(55px); pointer-events: none;
}
.aqi-panel::after {
  content: ''; position: absolute; top: 0; left: 12%; width: 42%; height: 1px;
  background: linear-gradient(90deg, transparent, rgba(200,255,220,0.34), transparent); pointer-events: none;
}
.aqi-bottle-shine {
  position: absolute; top: 10%; left: 3%; width: 4px; height: 68%; border-radius: 2px;
  background: linear-gradient(180deg, rgba(220,255,235,0.10), transparent); pointer-events: none;
}
@keyframes panel-in { from { opacity: 0; transform: translateY(14px); } }

.aqi-copy { flex: 1 1 auto; min-width: 260px; }
.eyebrow-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.eyebrow { color: var(--text-faint); font-size: 10.5px; font-weight: 800; letter-spacing: 1.8px; text-transform: uppercase; }
.dom-pill {
  font-size: 11px; font-weight: 700; padding: 3px 10px; border-radius: 999px;
  background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); color: #e2fff0;
}
.aqi-status { color: var(--text-primary); font-size: 30px; font-weight: 900; margin: 10px 0 6px; letter-spacing: -0.6px; }
.aqi-copy p { color: var(--text-muted); font-size: 14px; max-width: 460px; line-height: 1.55; margin: 0 0 14px; }

/* ── AQI.in Insight Pills (Cigarette Equivalent + Companion Scale) ── */
.insight-pills { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0 6px; }
.insight-chip {
  display: inline-flex; align-items: center; gap: 8px; padding: 8px 13px; border-radius: 14px;
  background: rgba(4, 24, 16, 0.55); border: 1px solid rgba(110, 230, 160, 0.14);
  font-size: 12.5px; color: #d4f5e4;
}
.insight-chip strong { color: #ffffff; font-weight: 800; }
.insight-sub { font-size: 10.5px; color: var(--text-muted); display: block; line-height: 1.2; }

/* ── Sleek Speedometer Arc Gauge ── */
.sleek-gauge-wrap {
  flex: 0 0 246px; display: flex; flex-direction: column; align-items: center; justify-content: center;
  position: relative; transition: transform 0.35s cubic-bezier(0.34, 1.56, 0.64, 1); cursor: pointer;
}
.sleek-gauge-wrap:hover { transform: translateY(-4px) scale(1.04); }
.sleek-gauge-svg { overflow: visible; filter: drop-shadow(0 12px 28px rgba(0,0,0,0.6)); }
.gauge-bg-track { transition: opacity 0.3s ease; }
.sleek-gauge-wrap:hover .gauge-bg-track { opacity: 0.52 !important; }
.svg-aqi-num {
  font-family: 'Inter', sans-serif; font-size: 46px; font-weight: 900; fill: #ffffff;
  letter-spacing: -1.5px; filter: drop-shadow(0 2px 10px rgba(0,0,0,0.5));
}
.svg-aqi-sub { font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 700; fill: #8abf9e; letter-spacing: 1.5px; }
.bead-pulse { transform-origin: center; animation: bead-ripple 2s cubic-bezier(0.25, 1, 0.5, 1) infinite; }
@keyframes bead-ripple { 0% { r: 7px; opacity: 0.9; } 100% { r: 18px; opacity: 0; } }

/* ── Interactive 6-Tier Spectrum Bar ── */
.tier-spectrum-container { margin-top: 14px; max-width: 470px; }
.tier-bar {
  display: flex; gap: 4px; height: 8px; border-radius: 999px; overflow: hidden;
  background: rgba(255,255,255,0.06); padding: 1px;
}
.tier-bar-seg { flex: 1; height: 100%; border-radius: 999px; opacity: 0.38; transition: all 0.25s ease; cursor: pointer; }
.tier-bar-seg:hover { opacity: 0.85; }
.tier-bar-seg.active { opacity: 1; box-shadow: 0 0 12px currentColor; transform: scaleY(1.35); }
.tier-cards-row { display: grid; grid-template-columns: repeat(6, 1fr); gap: 5px; margin-top: 8px; }
.tier-chip {
  padding: 5px 2px; text-align: center; border-radius: 9px;
  background: rgba(255,255,255,0.025); border: 1px solid rgba(255,255,255,0.06);
  transition: all 0.22s ease; cursor: pointer;
}
.tier-chip:hover { background: rgba(255,255,255,0.08); border-color: rgba(255,255,255,0.22); transform: translateY(-2px); }
.tier-chip.active {
  background: rgba(255,255,255,0.07); border-color: currentColor;
  box-shadow: 0 0 14px currentColor, inset 0 0 8px rgba(255,255,255,0.05); transform: translateY(-2px);
}
.tier-chip-title { font-size: 9px; font-weight: 800; line-height: 1.1; display: flex; align-items: center; justify-content: center; gap: 3px; }
.active-dot { width: 5px; height: 5px; border-radius: 50%; background: currentColor; display: inline-block; }
.tier-chip-range { font-size: 8px; color: #7aab8e; margin-top: 2px; font-weight: 500; }

/* ── Companion Weather Metrics Strip (AccuWeather / IQAir) ── */
.weather-strip { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-bottom: 26px; }
.wx-card {
  padding: 14px 15px; border-radius: 18px; position: relative; overflow: hidden;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: 0 12px 32px rgba(0,0,0,0.35), inset 0 1px 0 rgba(200,255,225,0.10);
  transition: transform 0.2s ease, background 0.2s ease;
}
.wx-card:hover { transform: translateY(-2px); background: var(--glass-bg-hover); }
.wx-label { font-size: 10.5px; font-weight: 700; color: var(--text-faint); text-transform: uppercase; letter-spacing: 1px; }
.wx-val { font-size: 20px; font-weight: 800; color: var(--text-primary); margin: 5px 0 2px; line-height: 1.15; }
.wx-sub { font-size: 11px; color: var(--text-muted); }

/* ── Health & Lifestyle Guidance Row (IQAir / AQI.in) ── */
.health-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 28px; }
.health-card {
  padding: 16px 16px 15px; border-radius: 20px; position: relative; overflow: hidden;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
  transition: transform 0.2s ease;
}
.health-card:hover { transform: translateY(-3px); }
.health-top { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.health-icon {
  width: 38px; height: 38px; border-radius: 12px; display: flex; align-items: center; justify-content: center;
  font-size: 20px; background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10);
}
.health-pill { font-size: 10.5px; font-weight: 800; padding: 3px 10px; border-radius: 999px; letter-spacing: 0.3px; }
.health-title { font-size: 13.5px; font-weight: 800; color: var(--text-primary); margin-bottom: 4px; }
.health-desc { font-size: 12px; color: var(--text-muted); line-height: 1.45; }

/* ── 6-Card Pollutant Breakdown Grid ── */
.pollutant-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 20px; }
.poll-card {
  padding: 18px 18px 15px; border-radius: 20px; position: relative; overflow: hidden;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
  transition: transform 0.2s ease, box-shadow 0.2s ease; animation: card-in 0.45s ease-out both;
}
.poll-card::before {
  content: ''; position: absolute; top: 0; left: 10%; width: 50%; height: 1px;
  background: linear-gradient(90deg, transparent, rgba(180,255,210,0.25), transparent);
}
.poll-card::after {
  content: ''; position: absolute; top: 8%; left: 4%; width: 3px; height: 55%; border-radius: 2px;
  background: linear-gradient(180deg, rgba(200,255,225,0.10), transparent);
}
@keyframes card-in { from { opacity: 0; transform: translateY(10px); } }
.poll-card:hover { transform: translateY(-3px); background: var(--glass-bg-hover); }
.poll-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px; }
.poll-id { display: flex; align-items: center; gap: 9px; }
.poll-icon { font-size: 20px; }
.poll-symbol { font-size: 14px; font-weight: 800; color: var(--text-primary); line-height: 1.1; }
.poll-name { font-size: 11px; color: var(--text-muted); }
.who-badge { font-size: 10.5px; font-weight: 700; padding: 3px 9px; border-radius: 999px; white-space: nowrap; }
.poll-val-row { display: flex; align-items: baseline; gap: 6px; margin-bottom: 4px; }
.poll-value { font-size: 25px; font-weight: 900; color: #ffffff; line-height: 1.1; }
.poll-unit { font-size: 12px; color: var(--text-muted); font-weight: 600; }
.poll-desc { font-size: 11px; color: var(--text-faint); margin-bottom: 10px; }
.poll-bar-bg { height: 6px; border-radius: 999px; background: rgba(255,255,255,0.07); overflow: hidden; }
.poll-bar-fill { height: 100%; border-radius: 999px; transition: width 0.8s ease-out; }

/* ── Forecast Summary Pills ── */
.forecast-summary { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 14px; }
.fc-stat {
  padding: 12px 16px; border-radius: 16px;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: 0 10px 28px rgba(0,0,0,0.35);
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
}
.fc-label { font-size: 11px; color: var(--text-muted); font-weight: 600; }
.fc-time { font-size: 12px; color: var(--text-primary); font-weight: 700; margin-top: 2px; }
.fc-val { font-size: 20px; font-weight: 900; }

/* ── Section Headers ── */
.section-header { display: flex; align-items: center; gap: 11px; margin: 26px 0 14px; }
.section-icon {
  width: 34px; height: 34px; border-radius: 11px; flex: 0 0 34px;
  background: rgba(16,185,129,0.12); border: 1px solid rgba(52,211,153,0.22);
  display: flex; align-items: center; justify-content: center; font-size: 16px;
}
.section-title { font-size: 16.5px; font-weight: 800; color: var(--text-primary); letter-spacing: -0.2px; }
.section-sub { font-size: 12px; color: var(--text-muted); margin-top: 1px; }

/* ── Sample Card & Welcome Legend ── */
.sample-card {
  padding: 16px 20px; border-radius: 18px; margin: 12px 0; position: relative; overflow: hidden;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
}
.sample-card-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.sample-card-name { font-size: 15px; font-weight: 800; color: var(--text-primary); }
.sample-card-aqi { font-size: 22px; font-weight: 900; }
.sample-card-advice { font-size: 13px; color: var(--text-muted); }

.welcome-glass {
  padding: 36px 28px; border-radius: 26px; margin-top: 18px; text-align: center;
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
}
.legend-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; margin-top: 24px; }
.legend-card {
  padding: 12px 8px; border-radius: 14px; text-align: center;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08);
}
.legend-range { font-size: 13px; font-weight: 900; margin-bottom: 4px; }
.legend-label { font-size: 11px; font-weight: 700; color: var(--text-primary); }

/* ── Streamlit Tabs, Metrics, Charts, Tables ── */
[data-testid="stTabs"] [role="tablist"] {
  background: rgba(6, 40, 26, 0.35); border-radius: 14px; padding: 4px; gap: 4px;
  border: 1px solid var(--glass-border); width: fit-content;
}
[data-testid="stTabs"] button[role="tab"] {
  border-radius: 10px !important; color: var(--text-muted) !important; font-weight: 600 !important;
}
[data-testid="stTabs"] button[aria-selected="true"] {
  background: rgba(16, 185, 129, 0.22) !important; color: #ffffff !important;
}
[data-testid="stVegaLiteChart"], [data-testid="stDeckGlJsonChart"] {
  background: var(--glass-bg); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border); border-radius: 22px; padding: 14px 16px;
  box-shadow: var(--glass-shadow); overflow: hidden;
}
[data-testid="stAlert"] {
  border-radius: 16px !important; border: 1px solid rgba(16,185,129,0.20) !important;
  background: rgba(16,185,129,0.08) !important; backdrop-filter: blur(18px) !important;
}
[data-testid="stDataFrame"] { border-radius: 16px !important; border: 1px solid var(--glass-border) !important; overflow: hidden; }
[data-testid="stSlider"] [role="slider"] { background: var(--teal) !important; }

/* ── Responsive Breakpoints ── */
@media (max-width: 900px) {
  .weather-strip { grid-template-columns: repeat(3, 1fr); }
  .health-grid { grid-template-columns: repeat(2, 1fr); }
  .pollutant-grid { grid-template-columns: repeat(2, 1fr); }
  .legend-grid { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 640px) {
  .block-container { padding: 0.9rem 0.85rem 2rem; }
  .hero-header { padding: 14px 16px; gap: 12px; }
  .hero-badges { display: none; }
  .aqi-panel { flex-direction: column-reverse; text-align: center; padding: 22px 16px; gap: 16px; }
  .eyebrow-row, .insight-pills { justify-content: center; }
  .aqi-copy p { margin: 0 auto 14px; }
  .tier-cards-row { grid-template-columns: repeat(3, 1fr); }
  .weather-strip { grid-template-columns: repeat(2, 1fr); }
  .health-grid, .pollutant-grid, .forecast-summary { grid-template-columns: 1fr; }
  .legend-grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
"""

BIRDS_HTML = """
<div class="birds-bg" aria-hidden="true">
  <div class="bird sz-s  sp-s  b1" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-xs sp-xs b2" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-m  sp-m  b3" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-xs sp-xs b4" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-xs sp-xs b5" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-s  sp-s  b6" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-l  sp-l  b7" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-m  sp-m  b8" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-xs sp-xs b9" ><div class="wing wl"></div><div class="wing wr"></div></div>
  <div class="bird sz-s  sp-s  b10"><div class="wing wl"></div><div class="wing wr"></div></div>
</div>
"""


# ═══════════════════════════════════════════════════════════
#  UI Component Builders
# ═══════════════════════════════════════════════════════════
def build_sleek_gauge(aqi, color, label, emoji, scale="US AQI"):
    """Speedometer arc gauge + interactive 6-tier spectrum bar."""
    max_val = 120.0 if scale == "EU AQI" else 500.0
    if aqi is not None:
        pct = max(0.0, min(1.0, aqi / max_val))
        aqi_text = f"{int(round(aqi))}"
    else:
        pct = 0.0
        aqi_text = "—"

    cx, cy, r = 120, 115, 82
    sweep = 260
    start_angle = 140
    arc_len = (sweep / 360.0) * (2 * math.pi * r)

    def polar(deg):
        rad = math.radians(deg)
        return cx + r * math.cos(rad), cy + r * math.sin(rad)

    sx, sy = polar(start_angle)
    ex, ey = polar(start_angle + sweep)
    arc_d = f"M {sx:.2f} {sy:.2f} A {r} {r} 0 1 1 {ex:.2f} {ey:.2f}"

    fill_len = max(4.0, pct * arc_len) if aqi is not None else 0.0
    tx, ty = polar(start_angle + pct * sweep)

    ticks_svg = []
    tick_marks = [0, 20, 40, 60, 80, 100, 120] if scale == "EU AQI" else [0, 50, 100, 150, 200, 300, 500]
    for mark in tick_marks:
        m_deg = start_angle + (mark / max_val) * sweep
        p1 = polar(m_deg)
        rad_t = math.radians(m_deg)
        x_out = cx + (r + 7) * math.cos(rad_t)
        y_out = cy + (r + 7) * math.sin(rad_t)
        ticks_svg.append(
            f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{x_out:.1f}" y2="{y_out:.1f}" '
            f'stroke="rgba(255,255,255,0.22)" stroke-width="1.5" stroke-linecap="round"/>'
        )

    tiers = EU_TIERS if scale == "EU AQI" else US_TIERS
    short_names = (
        ["Good", "Fair", "Moderate", "Poor", "V.Poor", "Extreme"]
        if scale == "EU AQI"
        else ["Good", "Moderate", "USG", "Unhealthy", "V.Unh", "Hazardous"]
    )
    tier_bars, tier_chips = [], []
    prev_ceil = -1
    for (ceil, full_name, rng, col, _, desc), short_name in zip(tiers, short_names):
        is_active = aqi is not None and prev_ceil < aqi <= ceil
        prev_ceil = ceil
        act_cls = "active" if is_active else ""
        tier_bars.append(
            f'<div class="tier-bar-seg {act_cls}" style="background:{col};color:{col};" '
            f'title="{html.escape(full_name)} ({rng}): {html.escape(desc)}"></div>'
        )
        active_style = f"border-color:{col};color:{col};background:{col}22;" if is_active else ""
        badge = '<span class="active-dot"></span>' if is_active else ""
        tier_chips.append(
            f'<div class="tier-chip {act_cls}" style="{active_style}" title="{html.escape(full_name)} ({rng}): {html.escape(desc)}">'
            f'<div class="tier-chip-title" style="color:{col};">{badge}{short_name}</div>'
            f'<div class="tier-chip-range">{rng}</div></div>'
        )

    spectrum_html = (
        f'<div class="tier-spectrum-container">'
        f'<div class="tier-bar">{"".join(tier_bars)}</div>'
        f'<div class="tier-cards-row">{"".join(tier_chips)}</div>'
        f"</div>"
    )

    short_badge = label if len(label) <= 22 else "Sensitive Groups"
    gauge_svg = f"""
    <div class="sleek-gauge-wrap" style="--gauge-glow:{color}55;">
      <svg class="sleek-gauge-svg" viewBox="0 0 240 205" width="240" height="205">
        <defs>
          <linearGradient id="rainbow-track" x1="0%" y1="100%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#10b981"/>
            <stop offset="20%" stop-color="#facc15"/>
            <stop offset="40%" stop-color="#fb923c"/>
            <stop offset="60%" stop-color="#f43f5e"/>
            <stop offset="80%" stop-color="#a855f7"/>
            <stop offset="100%" stop-color="#881337"/>
          </linearGradient>
          <filter id="glow-active" x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur in="SourceGraphic" stdDeviation="5" result="blur1"/>
            <feGaussianBlur in="SourceGraphic" stdDeviation="2" result="blur2"/>
            <feMerge>
              <feMergeNode in="blur1"/>
              <feMergeNode in="blur2"/>
              <feMergeNode in="SourceGraphic"/>
            </feMerge>
          </filter>
        </defs>
        <path d="{arc_d}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="15" stroke-linecap="round"/>
        <path d="{arc_d}" fill="none" stroke="url(#rainbow-track)" stroke-width="15" stroke-linecap="round" opacity="0.26" class="gauge-bg-track"/>
        {"".join(ticks_svg)}
        <path d="{arc_d}" fill="none" stroke="{color}" stroke-width="15" stroke-linecap="round" stroke-dasharray="{fill_len:.1f} {arc_len:.1f}" filter="url(#glow-active)"/>
        <circle cx="{tx:.1f}" cy="{ty:.1f}" r="10" fill="none" stroke="{color}" stroke-width="2" class="bead-pulse"/>
        <circle cx="{tx:.1f}" cy="{ty:.1f}" r="7" fill="{color}" filter="url(#glow-active)"/>
        <circle cx="{tx:.1f}" cy="{ty:.1f}" r="3" fill="#ffffff"/>
        <text x="120" y="106" text-anchor="middle" class="svg-aqi-num">{aqi_text}</text>
        <text x="120" y="126" text-anchor="middle" class="svg-aqi-sub">{scale}</text>
        <text x="120" y="147" text-anchor="middle" font-family="Inter,sans-serif" font-size="12" font-weight="800" fill="{color}">{emoji} {html.escape(short_badge)}</text>
      </svg>
    </div>
    """
    return gauge_svg, spectrum_html


def render_weather_strip(current_aq, weather_data):
    """Render AccuWeather/IQAir style 5-card meteorological strip."""
    wx = (weather_data or {}).get("current") or {}
    temp = safe_float(wx.get("temperature_2m"))
    feels = safe_float(wx.get("apparent_temperature"))
    hum = safe_float(wx.get("relative_humidity_2m"))
    wind = safe_float(wx.get("wind_speed_10m"))
    wind_dir = wx.get("wind_direction_10m")
    press = safe_float(wx.get("surface_pressure"))
    uv = safe_float(current_aq.get("uv_index"))

    compass, deg = wind_compass(wind_dir)
    uv_lbl, uv_col = uv_category(uv)
    hum_note = "Dry" if (hum or 50) < 35 else ("Humid" if (hum or 50) > 70 else "Comfortable")
    press_note = "Low" if (press or 1013) < 1005 else ("High" if (press or 1013) > 1020 else "Normal")

    cards = [
        (
            "🌡️ Temperature",
            f"{temp:.1f}°C" if temp is not None else "—",
            f"Feels like {feels:.1f}°C" if feels is not None else "Live ambient",
            "#e6fff2",
        ),
        (
            "💧 Humidity",
            f"{int(round(hum))}%" if hum is not None else "—",
            hum_note if hum is not None else "Relative moisture",
            "#7dd3fc",
        ),
        (
            "💨 Wind",
            f"{wind:.1f} km/h" if wind is not None else "—",
            f"Direction {compass} ({deg}°)" if wind is not None else "Surface wind",
            "#a7f3d0",
        ),
        (
            "☀️ UV Index",
            f"{uv:.1f}" if uv is not None else "—",
            f"{uv_lbl} UV exposure" if uv is not None else "Solar UV",
            uv_col,
        ),
        (
            "⏲️ Pressure",
            f"{press:.0f} hPa" if press is not None else "—",
            f"{press_note} atmospheric" if press is not None else "Surface pressure",
            "#e6fff2",
        ),
    ]

    items = "".join(
        f"""<div class="wx-card">
          <div class="wx-label">{lbl}</div>
          <div class="wx-val" style="color:{col}">{val}</div>
          <div class="wx-sub">{sub}</div>
        </div>"""
        for lbl, val, sub, col in cards
    )
    raw_html(f'<div class="weather-strip">{items}</div>')


def render_health_section(us_aqi):
    """Render IQAir / AQI.in 4-card actionable lifestyle guidance row."""
    raw_html(
        """<div class="section-header">
          <div class="section-icon">🛡️</div>
          <div>
            <div class="section-title">Health &amp; Lifestyle Guidance</div>
            <div class="section-sub">Actionable recommendations based on current outdoor air quality</div>
          </div>
        </div>"""
    )
    cards_html = []
    for icon, title, badge, color, desc in get_health_recommendations(us_aqi):
        cards_html.append(
            f"""<div class="health-card" style="border-top:2px solid {color}88;">
              <div class="health-top">
                <div class="health-icon">{icon}</div>
                <span class="health-pill" style="background:{color}22;color:{color};border:1px solid {color}55;">{badge}</span>
              </div>
              <div class="health-title">{title}</div>
              <div class="health-desc">{desc}</div>
            </div>"""
        )
    raw_html(f'<div class="health-grid">{"".join(cards_html)}</div>')


def render_pollutant_section(current, units):
    """Render 6-card granular pollutant breakdown with WHO limit multipliers."""
    raw_html(
        """<div class="section-header">
          <div class="section-icon">🧪</div>
          <div>
            <div class="section-title">Granular Pollutant Breakdown</div>
            <div class="section-sub">Live concentrations compared against WHO air quality guidelines</div>
          </div>
        </div>"""
    )
    cards = ['<div class="pollutant-grid">']
    for i, (key, info) in enumerate(POLLUTANT_INFO.items()):
        fval = safe_float(current.get(key))
        unit_str = html.escape(units.get(key, "μg/m³"))
        if fval is not None:
            display = f"{fval:,.1f}"
            ratio = fval / info["who_limit"]
            pct = min(1.0, fval / info["max_scale"])
            if ratio <= 1.0:
                badge_text, badge_col = "Within WHO", "#10b981"
            elif ratio <= 2.5:
                badge_text, badge_col = f"{ratio:.1f}× WHO", "#f59e0b"
            elif ratio <= 5.0:
                badge_text, badge_col = f"{ratio:.1f}× WHO", "#f97316"
            else:
                badge_text, badge_col = f"{ratio:.1f}× WHO", "#ef4444"
            bar_w = f"{max(3.0, pct * 100):.1f}%"
        else:
            display, unit_str = "—", ""
            badge_text, badge_col, bar_w = "No data", "#64748b", "0%"

        cards.append(
            f"""<div class="poll-card" style="animation-delay:{i * 0.06:.2f}s">
              <div class="poll-head">
                <div class="poll-id">
                  <span class="poll-icon">{info['icon']}</span>
                  <div>
                    <div class="poll-symbol">{info['symbol']}</div>
                    <div class="poll-name">{info['name']}</div>
                  </div>
                </div>
                <span class="who-badge" style="background:{badge_col}22;color:{badge_col};border:1px solid {badge_col}55;">{badge_text}</span>
              </div>
              <div class="poll-val-row">
                <span class="poll-value">{display}</span>
                <span class="poll-unit">{unit_str}</span>
              </div>
              <div class="poll-desc">{info['desc']} · WHO limit {info['who_limit']:g} μg/m³</div>
              <div class="poll-bar-bg">
                <div class="poll-bar-fill" style="width:{bar_w};background:{badge_col}"></div>
              </div>
            </div>"""
        )
    cards.append("</div>")
    raw_html("".join(cards))


def render_forecast_section(data, scale):
    """Render IQAir-style color-coded 24h bar forecast and AccuWeather 48h PM trend."""
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    aqi_key = "european_aqi" if scale == "EU AQI" else "us_aqi"
    aqis = hourly.get(aqi_key) or []
    pm25s = hourly.get("pm2_5") or []
    pm10s = hourly.get("pm10") or []
    if not times or not aqis:
        return

    current_time = (data.get("current") or {}).get("time", "")
    start_idx = 0
    if current_time:
        prefix = current_time[:13]
        for idx, t in enumerate(times):
            if t[:13] >= prefix:
                start_idx = idx
                break

    rows = []
    for t, a, p25, p10 in zip(times[start_idx : start_idx + 48], aqis[start_idx : start_idx + 48], pm25s[start_idx : start_idx + 48], pm10s[start_idx : start_idx + 48]):
        fa = safe_float(a)
        if fa is None:
            continue
        cat, col, _, _ = get_aqi_status(fa, scale)
        rows.append({
            "timestamp": t,
            "Hour": t[11:16] if len(t) >= 16 else t,
            "DayHour": f"{t[5:10]} {t[11:16]}" if len(t) >= 16 else t,
            "AQI": round(fa),
            "Category": cat,
            "Color": col,
            "PM2.5": round(safe_float(p25) or 0.0, 1),
            "PM10": round(safe_float(p10) or 0.0, 1),
        })

    if not rows:
        return

    raw_html(
        f"""<div class="section-header">
          <div class="section-icon">📈</div>
          <div>
            <div class="section-title">Air Quality Forecast</div>
            <div class="section-sub">Hourly {scale} outlook &amp; particulate concentration trend</div>
          </div>
        </div>"""
    )

    next24 = rows[:24]
    best = min(next24, key=lambda r: r["AQI"])
    peak = max(next24, key=lambda r: r["AQI"])
    avg_aqi = round(sum(r["AQI"] for r in next24) / len(next24))
    avg_cat, avg_col, _, _ = get_aqi_status(avg_aqi, scale)
    _, best_col, _, _ = get_aqi_status(best["AQI"], scale)
    _, peak_col, _, _ = get_aqi_status(peak["AQI"], scale)

    raw_html(
        f"""<div class="forecast-summary">
          <div class="fc-stat">
            <div><div class="fc-label">🌿 Best Air (Next 24h)</div><div class="fc-time">Around {best['Hour']} · {html.escape(best['Category'])}</div></div>
            <div class="fc-val" style="color:{best_col}">{best['AQI']}</div>
          </div>
          <div class="fc-stat">
            <div><div class="fc-label">🔺 Peak Pollution (Next 24h)</div><div class="fc-time">Around {peak['Hour']} · {html.escape(peak['Category'])}</div></div>
            <div class="fc-val" style="color:{peak_col}">{peak['AQI']}</div>
          </div>
          <div class="fc-stat">
            <div><div class="fc-label">📊 24h Projected Avg</div><div class="fc-time">{html.escape(avg_cat)}</div></div>
            <div class="fc-val" style="color:{avg_col}">{avg_aqi}</div>
          </div>
        </div>"""
    )

    df24 = pd.DataFrame(next24)
    df48 = pd.DataFrame(rows)
    tab_bars, tab_pm = st.tabs([f"📊 Hourly {scale} (24h)", "🌫️ PM2.5 vs PM10 Trend (48h)"])

    with tab_bars:
        bar_chart = (
            alt.Chart(df24)
            .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6, size=18)
            .encode(
                x=alt.X("Hour:N", sort=None, title=None, axis=alt.Axis(labelColor="#8abf9e", labelAngle=0, tickSize=0, domainColor="rgba(110,230,160,0.2)")),
                y=alt.Y("AQI:Q", title=scale, axis=alt.Axis(labelColor="#8abf9e", titleColor="#8abf9e", gridColor="rgba(110,230,160,0.08)", domain=False)),
                color=alt.Color("Color:N", scale=None),
                tooltip=[
                    alt.Tooltip("DayHour:N", title="Time"),
                    alt.Tooltip("AQI:Q", title=scale),
                    alt.Tooltip("Category:N", title="Category"),
                    alt.Tooltip("PM2.5:Q", title="PM2.5 (μg/m³)"),
                ],
            )
            .properties(height=240)
            .configure(background="transparent")
            .configure_view(strokeWidth=0)
        )
        st.altair_chart(bar_chart, width="stretch", theme=None)

    with tab_pm:
        melted = df48.melt(id_vars=["DayHour"], value_vars=["PM2.5", "PM10"], var_name="Pollutant", value_name="Concentration")
        line_chart = (
            alt.Chart(melted)
            .mark_area(line=True, opacity=0.22)
            .encode(
                x=alt.X("DayHour:N", sort=None, title=None, axis=alt.Axis(labelColor="#8abf9e", labelOverlap=True, tickSize=0, domainColor="rgba(110,230,160,0.2)")),
                y=alt.Y("Concentration:Q", title="μg/m³", axis=alt.Axis(labelColor="#8abf9e", titleColor="#8abf9e", gridColor="rgba(110,230,160,0.08)", domain=False)),
                color=alt.Color("Pollutant:N", scale=alt.Scale(domain=["PM2.5", "PM10"], range=["#34d399", "#fbbf24"]), legend=alt.Legend(labelColor="#d8f5e8", title=None, orient="top")),
                tooltip=[
                    alt.Tooltip("DayHour:N", title="Time"),
                    alt.Tooltip("Pollutant:N", title="Pollutant"),
                    alt.Tooltip("Concentration:Q", title="μg/m³"),
                ],
            )
            .properties(height=240)
            .configure(background="transparent")
            .configure_view(strokeWidth=0)
        )
        st.altair_chart(line_chart, width="stretch", theme=None)


def render_nearby_section(city, scale):
    """Render IQAir-style interactive colored PyDeck map and area scanner."""
    raw_html(
        """<div class="section-header">
          <div class="section-icon">🗺️</div>
          <div>
            <div class="section-title">Nearby Area Air Quality Map</div>
            <div class="section-sub">Color-coded model-grid estimates around this location (not physical monitor stations)</div>
          </div>
        </div>"""
    )

    with st.form("nearby_scan_form"):
        c_slider, c_btn = st.columns([4, 1.3], vertical_alignment="bottom")
        radius_km = c_slider.slider("Search radius", min_value=2, max_value=25, value=8, step=1, format="%d km")
        scan_clicked = c_btn.form_submit_button("🔍 Scan Area", type="primary", width="stretch")

    if scan_clicked:
        try:
            with st.spinner("Sampling nearby air-quality grid points…"):
                st.session_state["area_estimates"] = get_area_estimates(
                    float(city["latitude"]), float(city["longitude"]), radius_km
                )
        except requests.Timeout:
            st.error("Nearby scan timed out. Please try again.")
        except requests.RequestException:
            st.error("Could not load nearby estimates. Please try again later.")

    estimates = st.session_state.get("area_estimates")
    if not estimates:
        return

    aqi_key = "european_aqi" if scale == "EU AQI" else "us_aqi"
    rows, map_points = [], []
    for pt in estimates:
        pt_aqi = safe_float(pt.get(aqi_key))
        status, pcol, pem, _ = get_aqi_status(pt_aqi, scale)
        r_col, g_col, b_col = hex_to_rgb(pcol)
        rows.append({
            "Area sample": f"{pem} {pt['area']}",
            scale: round(pt_aqi) if pt_aqi is not None else None,
            "Category": status,
            "PM2.5 (μg/m³)": pt.get("pm2_5"),
            "PM10 (μg/m³)": pt.get("pm10"),
            "Latitude": pt.get("latitude"),
            "Longitude": pt.get("longitude"),
        })
        if pt.get("latitude") is not None and pt.get("longitude") is not None:
            map_points.append({
                "area": pt["area"],
                "aqi": f"{int(round(pt_aqi))}" if pt_aqi is not None else "—",
                "status": status,
                "pm25": pt.get("pm2_5") if pt.get("pm2_5") is not None else "—",
                "lat": float(pt["latitude"]),
                "lon": float(pt["longitude"]),
                "r": r_col,
                "g": g_col,
                "b": b_col,
                "radius": 650 if pt["area"] == "Center" else 500,
            })

    if map_points:
        map_df = pd.DataFrame(map_points)
        layer = pdk.Layer(
            "ScatterplotLayer",
            data=map_df,
            get_position="[lon, lat]",
            get_fill_color="[r, g, b, 215]",
            get_line_color="[255, 255, 255, 220]",
            line_width_min_pixels=2,
            stroked=True,
            get_radius="radius",
            radius_min_pixels=9,
            radius_max_pixels=24,
            pickable=True,
        )
        deck = pdk.Deck(
            layers=[layer],
            initial_view_state=pdk.ViewState(
                latitude=float(city["latitude"]),
                longitude=float(city["longitude"]),
                zoom=10.5,
                pitch=20,
            ),
            map_style="https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
            tooltip={"text": "{area}\nAQI: {aqi} ({status})\nPM2.5: {pm25} μg/m³"},
        )
        st.pydeck_chart(deck, width="stretch", height=360)

    chosen = st.selectbox("Inspect area sample", [pt["area"] for pt in estimates])
    pt = next(item for item in estimates if item["area"] == chosen)
    pt_aqi = safe_float(pt.get(aqi_key))
    pt_st, pt_col, pt_em, pt_adv = get_aqi_status(pt_aqi, scale)
    aqi_disp = f"{int(round(pt_aqi))}" if pt_aqi is not None else "—"
    raw_html(
        f"""<div class="sample-card" style="border-left:3px solid {pt_col};">
          <div class="sample-card-header">
            <div class="sample-card-name">{pt_em} {html.escape(chosen)}</div>
            <div class="sample-card-aqi" style="color:{pt_col}">{aqi_disp} {scale}</div>
          </div>
          <div style="font-size:12px;font-weight:700;color:{pt_col};margin-bottom:6px">{html.escape(pt_st)}</div>
          <div class="sample-card-advice">{html.escape(pt_adv)}</div>
        </div>"""
    )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# ═══════════════════════════════════════════════════════════
#  Dashboard Orchestration
# ═══════════════════════════════════════════════════════════
def show_dashboard(city, air_data, weather_data):
    current = air_data.get("current") or {}
    units = air_data.get("current_units") or {}

    location = ", ".join(v for v in (city.get("name"), city.get("admin1"), city.get("country")) if v)
    updated = current.get("time", "unknown")
    lat, lon = city.get("latitude"), city.get("longitude")

    wx_cur = (weather_data or {}).get("current") or {}
    wx_icon, wx_desc = decode_weather_code(wx_cur.get("weather_code"))
    wx_temp = safe_float(wx_cur.get("temperature_2m"))
    wx_pill = f"{wx_icon} {wx_desc}" + (f" · {wx_temp:.1f}°C" if wx_temp is not None else "")

    dom_sym, dom_val, _ = get_dominant_pollutant(current)
    dom_text = f"Primary: {dom_sym} ({dom_val:,.1f} μg/m³)" if dom_sym else "Primary: PM2.5"

    c_loc, c_scale = st.columns([4.2, 1.3], vertical_alignment="center")
    with c_loc:
        raw_html(
            f"""<div class="loc-strip" style="margin:0;">
              <div class="loc-left">
                <div class="loc-pin">📍</div>
                <div>
                  <div class="loc-name">{html.escape(location)}</div>
                  <div class="loc-meta">{lat}, {lon} &nbsp;·&nbsp; Updated {html.escape(str(updated))}</div>
                </div>
              </div>
              <div class="loc-right">
                <span class="ctx-badge">{wx_pill}</span>
                <span class="ctx-badge">🎯 {html.escape(dom_text)}</span>
              </div>
            </div>"""
        )
    with c_scale:
        scale = st.segmented_control(
            "AQI Scale",
            options=["US AQI", "EU AQI"],
            default="US AQI",
            label_visibility="collapsed",
        ) or "US AQI"

    us_aqi = safe_float(current.get("us_aqi"))
    eu_aqi = safe_float(current.get("european_aqi"))
    active_aqi = eu_aqi if scale == "EU AQI" else us_aqi
    label, color, emoji, advice = get_aqi_status(active_aqi, scale)

    pm25_val = safe_float(current.get("pm2_5"))
    cigs_day = (pm25_val / 22.0) if pm25_val is not None else None
    companion_label = "US AQI" if scale == "EU AQI" else "EU AQI"
    companion_val = us_aqi if scale == "EU AQI" else eu_aqi
    companion_str = f"{int(round(companion_val))}" if companion_val is not None else "—"

    insight_html = ['<div class="insight-pills">']
    if cigs_day is not None:
        cigs_disp = f"{cigs_day:.1f}" if cigs_day >= 0.1 else "< 0.1"
        insight_html.append(
            f'<div class="insight-chip"><span>🚬</span><div><strong>~{cigs_disp} cigarettes/day</strong>'
            f'<span class="insight-sub">PM2.5 inhalation equivalence</span></div></div>'
        )
    insight_html.append(
        f'<div class="insight-chip"><span>🌐</span><div><strong>{companion_label}: {companion_str}</strong>'
        f'<span class="insight-sub">Companion index scale</span></div></div>'
    )
    insight_html.append("</div>")

    gauge_svg, spectrum_html = build_sleek_gauge(active_aqi, color, label, emoji, scale)
    raw_html(
        f"""<div class="aqi-panel" style="--gauge-color:{color}; margin-top:16px;">
          <div class="aqi-bottle-shine"></div>
          <div class="aqi-copy">
            <div class="eyebrow-row">
              <span class="eyebrow">LIVE {scale}</span>
              <span class="dom-pill">🎯 {html.escape(dom_text)}</span>
            </div>
            <div class="aqi-status">{emoji}&nbsp; {html.escape(label)}</div>
            <p>{html.escape(advice)}</p>
            {"".join(insight_html)}
            {spectrum_html}
          </div>
          {gauge_svg}
        </div>"""
    )

    render_weather_strip(current, weather_data)
    render_health_section(us_aqi)
    render_pollutant_section(current, units)
    render_forecast_section(air_data, scale)
    st.caption("Data from Open-Meteo Air Quality & Weather APIs · Informational only, not medical advice.")
    render_nearby_section(city, scale)


def load_location(query_name):
    """Geocode city, fetch air quality & companion weather, and reset stale scans."""
    cleaned = query_name.strip()
    if not cleaned:
        st.warning("Enter a city name.")
        st.session_state.pop("city", None)
        st.session_state.pop("air", None)
        st.session_state.pop("weather", None)
        st.session_state.pop("area_estimates", None)
        return
    try:
        with st.spinner(f"Loading air quality & weather intelligence for {cleaned}…"):
            city = find_city(cleaned)
            if city is None:
                st.session_state.pop("city", None)
                st.session_state.pop("air", None)
                st.session_state.pop("weather", None)
                st.session_state.pop("area_estimates", None)
                st.error("City not found. Check the spelling or add a country name.")
                return
            air = get_air_quality(city["latitude"], city["longitude"])
            weather = get_weather(city["latitude"], city["longitude"])
            st.session_state["city"] = city
            st.session_state["air"] = air
            st.session_state["weather"] = weather
            st.session_state.pop("area_estimates", None)
    except requests.Timeout:
        st.error("The service took too long to respond. Please try again.")
    except requests.RequestException:
        st.error("Could not connect to Open-Meteo. Please try again later.")
    except (KeyError, TypeError, ValueError):
        st.error("The service returned incomplete or unexpected data.")


# ═══════════════════════════════════════════════════════════
#  Page Render
# ═══════════════════════════════════════════════════════════
raw_html(GLOBAL_CSS)
raw_html(BIRDS_HTML)

raw_html(
    """<div class="hero-header">
      <div class="hero-orb">🌿</div>
      <div>
        <div class="hero-title">AirScope</div>
        <div class="hero-sub">Real-time air quality, health guidance &amp; atmospheric intelligence</div>
      </div>
      <div class="hero-badges">
        <span class="hero-pill">US EPA · EU EAQI</span>
        <div class="hero-live"><div class="live-dot"></div>LIVE DATA</div>
      </div>
    </div>"""
)

with st.form("search_form"):
    col_in, col_btn = st.columns([5, 1.2], vertical_alignment="center")
    city_query = col_in.text_input(
        "City",
        placeholder="🔍  Search any city worldwide (e.g. New Delhi, London, Tokyo, Zurich)…",
        label_visibility="collapsed",
    )
    search_clicked = col_btn.form_submit_button("Search", type="primary", width="stretch")

quick_cols = st.columns(len(QUICK_CITIES))
clicked_quick = None
for col, (label_btn, city_name) in zip(quick_cols, QUICK_CITIES):
    if col.button(label_btn, key=f"quick_{city_name}", width="stretch"):
        clicked_quick = city_name

if search_clicked:
    load_location(city_query)
elif clicked_quick:
    load_location(clicked_quick)

if st.session_state.get("city") and st.session_state.get("air"):
    show_dashboard(
        st.session_state["city"],
        st.session_state["air"],
        st.session_state.get("weather"),
    )
else:
    legend_cards = "".join(
        f"""<div class="legend-card" style="border-top:2px solid {col};">
          <div class="legend-range" style="color:{col}">{rng}</div>
          <div class="legend-label">{emoji} {html.escape(lbl if len(lbl) <= 18 else 'Sensitive')}</div>
        </div>"""
        for _, lbl, rng, col, emoji, _ in US_TIERS
    )
    raw_html(
        f"""<div class="welcome-glass">
          <div style="font-size:52px;margin-bottom:12px;filter:drop-shadow(0 0 22px rgba(16,185,129,0.35))">🌍</div>
          <div style="font-size:20px;font-weight:800;color:#e6fff2;margin-bottom:6px">Explore Global Air Quality Live</div>
          <div style="font-size:13.5px;color:#8abf9e;max-width:520px;margin:0 auto;">
            Search any city above or pick a global hub to view real-time AQI, health &amp; mask recommendations,
            6 pollutant concentrations vs WHO limits, 24h forecasts, and nearby grid maps.
          </div>
          <div class="legend-grid">{legend_cards}</div>
        </div>"""
    )
