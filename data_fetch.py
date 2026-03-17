import os
import requests
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from cities import cities

# ── OpenWeatherMap key (PM2.5 / AQI) ────────────────────────────────────────
API_KEY = os.environ.get("OPENWEATHER_API_KEY", "")

# ── NASA Earthdata token (NO2, SO2, CO, O3 via NASA POWER) ──────────────────
# Get yours at: https://urs.earthdata.nasa.gov → Profile → Generate Token
# Set with:  export NASA_EARTHDATA_TOKEN=your_token   (Mac/Linux)
#        or  set NASA_EARTHDATA_TOKEN=your_token       (Windows)
NASA_TOKEN = os.environ.get("NASA_EARTHDATA_TOKEN", "")

# NASA POWER date range — use yesterday (today's data is not yet published)
_yesterday = (datetime.utcnow() - timedelta(days=1)).strftime("%Y%m%d")


# ─── AQI conversion ─────────────────────────────────────────────────────────

def pm25_to_aqi(pm25):
    """
    PM2.5 (µg/m³) → US EPA AQI via piecewise linear interpolation.
    Breakpoints from EPA AQI Technical Assistance Document (2024).
    """
    breakpoints = [
        (0.0,   9.0,    0,   50),
        (9.1,   35.4,   51,  100),
        (35.5,  55.4,   101, 150),
        (55.5,  125.4,  151, 200),
        (125.5, 225.4,  201, 300),
        (225.5, 325.4,  301, 500),
    ]
    pm25 = round(pm25, 1)
    for c_low, c_high, aqi_low, aqi_high in breakpoints:
        if c_low <= pm25 <= c_high:
            return round(((aqi_high - aqi_low) / (c_high - c_low)) * (pm25 - c_low) + aqi_low)
    return 500


def classify_aqi(aqi):
    if aqi <= 50:  return "Good"
    if aqi <= 100: return "Moderate"
    if aqi <= 150: return "Unhealthy for Sensitive Groups"
    if aqi <= 200: return "Unhealthy"
    if aqi <= 300: return "Very Unhealthy"
    return "Hazardous"


# ─── NASA POWER satellite gas fetch ─────────────────────────────────────────

def fetch_nasa_gases(lat, lon):
    """
    Fetches NO2, SO2, CO, O3 directly from NASA POWER API.

    NASA POWER (Prediction Of Worldwide Energy Resources) ingests data from:
      - MERRA-2  reanalysis (Modern-Era Retrospective analysis for Research)
      - Sentinel-5P / OMI satellite instruments
    It provides daily global coverage at 0.5° × 0.625° resolution.

    Parameters returned:
      TO3   → Total column ozone          (Dobson Units  → converted to µg/m³ equiv.)
      NO2   → Nitrogen dioxide column     (molecules/cm² → converted to µg/m³)
      CO    → Carbon monoxide surface     (kg/kg          → converted to ppm)
      SO2   → Sulfur dioxide column       (molecules/cm² → converted to µg/m³)
      AOD55 → Aerosol Optical Depth 550nm (dimensionless, used as PM2.5 proxy)

    Docs: https://power.larc.nasa.gov/api/pages/
    """
    gases = {"no2": None, "so2": None, "co": None, "o3": None}

    headers = {}
    if NASA_TOKEN:
        headers["Authorization"] = f"Bearer {NASA_TOKEN}"

    try:
        res = requests.get(
            "https://power.larc.nasa.gov/api/temporal/daily/point",
            params={
                "parameters": "TO3,NO2,CO,SO2,AOD55",
                "community":  "AG",
                "longitude":  lon,
                "latitude":   lat,
                "start":      _yesterday,
                "end":        _yesterday,
                "format":     "JSON",
                "header":     "false",
            },
            headers=headers,
            timeout=15,
        )
        res.raise_for_status()
        props = res.json().get("properties", {}).get("parameter", {})

        # Each parameter is a dict like {"20250316": value}
        def _val(key):
            d = props.get(key, {})
            v = list(d.values())[0] if d else None
            # NASA POWER uses -999 as fill/missing value
            if v is None or v <= -990:
                return None
            return v

        raw_o3  = _val("TO3")   # Dobson Units
        raw_no2 = _val("NO2")   # mol/m²  (column)
        raw_co  = _val("CO")    # kg/kg   (mass mixing ratio)
        raw_so2 = _val("SO2")   # mol/m²  (column)

        # ── Unit conversions to match what the frontend expects ──────────────
        # NO2: mol/m² × 46 g/mol × 1000 mg/g × 1/1000 m²/cm² → µg/m³ approx
        # We scale column density to a surface-layer approximate µg/m³
        # using a standard atmospheric mixing height of ~1000 m.
        MH = 1000  # mixing height in metres

        if raw_no2 is not None:
            # mol/m² → µg/m³:  mol/m² × MW(g/mol) × 1e6 µg/g ÷ MH(m)
            gases["no2"] = round(raw_no2 * 46.0055 * 1e6 / MH, 2)

        if raw_so2 is not None:
            gases["so2"] = round(raw_so2 * 64.066  * 1e6 / MH, 2)

        if raw_co is not None:
            # CO is a mass mixing ratio (kg/kg); convert to ppm
            # ppm = (mixing_ratio / MW_CO) × MW_air × 1e6
            # MW_CO = 28.01 g/mol, MW_air = 28.97 g/mol
            gases["co"] = round(raw_co * (28.97 / 28.01) * 1e6, 4)

        if raw_o3 is not None:
            # Dobson Units → µg/m³ surface equivalent (approx)
            # 1 DU = 2.69e16 molecules/cm² → we use a rough surface proxy
            gases["o3"] = round(raw_o3 * 2.1415, 2)   # empirical DU→µg/m³ factor

    except Exception as e:
        print(f"[WARNING] NASA POWER failed for ({lat:.2f},{lon:.2f}): {e}")

    return gases


# ─── Source attribution ──────────────────────────────────────────────────────

def infer_sources(gases, pm25):
    """
    Estimate dominant pollution sources from gas ratios.

    Science basis:
      High NO2 vs SO2  →  traffic / mobile sources
      High SO2 vs NO2  →  industrial / power-plant combustion
      High CO          →  incomplete combustion (fires, engines)
      High O3          →  photochemical smog (secondary pollutant)
      High PM2.5 alone →  dust, construction, mixed
    """
    no2 = gases.get("no2") or 0
    so2 = gases.get("so2") or 0
    co  = gases.get("co")  or 0
    o3  = gases.get("o3")  or 0

    traffic    = min(no2  / 40.0,  1.0) * 100
    industrial = min(so2  / 20.0,  1.0) * 100
    combustion = min(co   / 4.0,   1.0) * 100
    smog       = min(o3   / 100.0, 1.0) * 100
    dust       = min(pm25 / 75.0,  1.0) * 100

    raw = {
        "Traffic":    traffic,
        "Industrial": industrial,
        "Combustion": combustion,
        "Smog/O₃":   smog,
        "Dust/Other": dust,
    }

    total = sum(raw.values()) or 1
    color_map = {
        "Traffic":    "#38bdf8",
        "Industrial": "#f97316",
        "Combustion": "#ef4444",
        "Smog/O₃":   "#a855f7",
        "Dust/Other": "#eab308",
    }
    sources = [
        {"source": k, "pct": round(v / total * 100), "color": color_map[k]}
        for k, v in raw.items() if v > 0
    ]
    return sorted(sources, key=lambda x: x["pct"], reverse=True)


# ─── Main fetch ──────────────────────────────────────────────────────────────

def _fetch_one(c):
    """Fetch PM2.5 from OpenWeatherMap + satellite gases from NASA POWER."""

    # 1. PM2.5 from OpenWeatherMap
    url = (
        "https://api.openweathermap.org/data/2.5/air_pollution"
        f"?lat={c['lat']}&lon={c['lon']}&appid={API_KEY}"
    )
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()["list"][0]
        pm25 = float(data["components"]["pm2_5"])
    except Exception as e:
        print(f"[WARNING] OWM failed for {c['city']}: {e}")
        return None

    aqi = pm25_to_aqi(pm25)

    # 2. NO2 / SO2 / CO / O3 from NASA POWER (satellite)
    gases   = fetch_nasa_gases(c["lat"], c["lon"])
    sources = infer_sources(gases, pm25)

    return {
        "city":    c["city"],
        "lat":     c["lat"],
        "lon":     c["lon"],
        "pm25":    pm25,
        "aqi":     aqi,
        "level":   classify_aqi(aqi),
        # NASA satellite gas readings
        "no2":     gases["no2"],
        "so2":     gases["so2"],
        "co":      gases["co"],
        "o3":      gases["o3"],
        # derived source attribution
        "sources": sources,
    }


def fetch_pollution():
    """
    Fetch PM2.5 + NASA satellite gas data for all cities in parallel.
    Returns list of city dicts ready to be JSON-serialised by Flask.
    """
    if not API_KEY:
        raise EnvironmentError(
            "OpenWeatherMap API key not set.\n"
            "Set it with:  export OPENWEATHER_API_KEY=your_key"
        )

    if not NASA_TOKEN:
        print("[WARNING] NASA_EARTHDATA_TOKEN not set — NASA POWER requests may be rate-limited.")

    results = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futures = {ex.submit(_fetch_one, c): c for c in cities}
        for future in as_completed(futures):
            result = future.result()
            if result:
                results.append(result)

    return results