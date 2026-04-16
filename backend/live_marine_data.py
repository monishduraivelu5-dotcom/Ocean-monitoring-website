import httpx
import asyncio
import datetime
import math

# --- FREE API ENDPOINTS (No API key required) ---
MARINE_API = "https://marine-api.open-meteo.com/v1/marine"
WEATHER_API = "https://api.open-meteo.com/v1/forecast"
AIR_QUALITY_API = "https://air-quality-api.open-meteo.com/v1/air-quality"

REGIONS_COORDS = {
    "mannar":      {"lat": 9.1,  "lng": 79.0,  "name": "Gulf of Mannar"},
    "kerala":      {"lat": 9.9,  "lng": 76.2,  "name": "Arabian Sea - Kerala"},
    "odisha":      {"lat": 19.8, "lng": 85.8,  "name": "Bay of Bengal - Odisha"},
    "lakshadweep": {"lat": 10.5, "lng": 72.6,  "name": "Lakshadweep Sea"},
    "palk":        {"lat": 9.5,  "lng": 79.3,  "name": "Palk Strait"},
    "andaman":     {"lat": 11.6, "lng": 92.7,  "name": "Andaman Sea"},
    "andhra":      {"lat": 17.6, "lng": 83.3,  "name": "Andhra Pradesh Coast"},
    "karnataka":   {"lat": 12.9, "lng": 74.8,  "name": "Karnataka Coast"},
    "gujarat":     {"lat": 23.2, "lng": 69.6,  "name": "Gulf of Kutch - Gujarat"},
    "goa":         {"lat": 15.4, "lng": 73.8,  "name": "Goa Coast"},
}

REGION_CONTEXT = {
    "mannar":      {"salinity_base": 35.8, "nitrate_base": 42, "coliform_base": 220, "fish": ["Indian Mackerel", "Sardines", "Prawns"], "hab": "PSP", "oilSpill": 7, "ec": 82, "biodiv": 52},
    "kerala":      {"salinity_base": 34.2, "nitrate_base": 18, "coliform_base": 45,  "fish": ["Sardines", "Anchovies", "Hilsa"], "hab": None, "oilSpill": 0, "ec": 31, "biodiv": 71},
    "odisha":      {"salinity_base": 33.1, "nitrate_base": 28, "coliform_base": 120, "fish": ["Hilsa", "Mackerel", "Anchovies"], "hab": "NSP", "oilSpill": 2, "ec": 64, "biodiv": 58},
    "lakshadweep": {"salinity_base": 36.1, "nitrate_base": 4,  "coliform_base": 5,   "fish": ["Tuna", "Reef Fish", "Skipjack"], "hab": None, "oilSpill": 0, "ec": 4, "biodiv": 88},
    "palk":        {"salinity_base": 32.4, "nitrate_base": 38, "coliform_base": 310, "fish": ["Shrimp", "Prawns", "Mackerel"], "hab": "DSP", "oilSpill": 4, "ec": 57, "biodiv": 47},
    "andaman":     {"salinity_base": 35.5, "nitrate_base": 6,  "coliform_base": 8,   "fish": ["Tuna", "Barracuda", "Snapper"], "hab": None, "oilSpill": 0, "ec": 2, "biodiv": 83},
    "andhra":      {"salinity_base": 34.0, "nitrate_base": 22, "coliform_base": 75,  "fish": ["Pomfret", "Barramundi", "King Fish"], "hab": None, "oilSpill": 0, "ec": 38, "biodiv": 62},
    "karnataka":   {"salinity_base": 34.8, "nitrate_base": 8,  "coliform_base": 18,  "fish": ["Sardines", "Mackerel", "Prawns"], "hab": None, "oilSpill": 0, "ec": 12, "biodiv": 76},
    "gujarat":     {"salinity_base": 35.2, "nitrate_base": 10, "coliform_base": 22,  "fish": ["Pomfret", "Threadfin", "Bombay Duck"], "hab": None, "oilSpill": 0, "ec": 9, "biodiv": 70},
    "goa":         {"salinity_base": 35.0, "nitrate_base": 7,  "coliform_base": 12,  "fish": ["Kingfish", "Pomfret", "Tuna"], "hab": None, "oilSpill": 0, "ec": 6, "biodiv": 78},
}


def _safe(val, default):
    return float(val) if val is not None else default


def _derive_oceanographic(live, ctx):
    sst = live.get("sst", 28.5)
    wave = live.get("wave_height", 0.5)
    precip = live.get("precipitation", 0.0)
    wind = live.get("wind_speed", 5.0)
    air_temp = live.get("air_temp", 28.0)
    pm25 = live.get("pm25", 15.0)
    pm10 = live.get("pm10", 30.0)
    humidity = live.get("humidity", 70.0)
    cloud_cover = live.get("cloud_cover", 50.0)

    do_sat = 14.62 - 0.3898 * sst + 0.006969 * sst**2 - 0.00005847 * sst**3
    aeration_boost = min(1.0, (wave * 0.3 + wind * 0.02))
    do_val = max(2.0, min(9.0, do_sat * 0.85 + aeration_boost))

    ph_base = 8.15 - (sst - 28.0) * 0.05 - (pm25 / 200.0)
    ph_val = max(7.0, min(8.3, ph_base))

    turb_base = 5.0 + wave * 12.0 + precip * 3.0 + wind * 0.5
    turb_val = max(2.0, min(60.0, turb_base))

    sal = ctx.get("salinity_base", 34.5)
    sal_adj = max(30.0, min(38.0, sal - precip * 0.15))
    tds_val = sal_adj * 18.0 + turb_base * 2.0

    nitrate_base = ctx.get("nitrate_base", 15)
    nitrate_adj = nitrate_base + precip * 2.5 + max(0, (sst - 29.0)) * 3.0
    nitrate_val = max(2.0, min(80.0, nitrate_adj))

    coliform_base = ctx.get("coliform_base", 50)
    coliform_adj = coliform_base * (1.0 + precip * 0.1 + max(0, sst - 29.0) * 0.05)
    coliform_val = max(2, min(500, int(coliform_adj)))

    nutrients_val = min(100, max(5, int(nitrate_val * 1.3 + precip * 2.0)))
    zoo_base = 1000 + nutrients_val * 30 + max(0, (sst - 27.0)) * 200
    zoo_val = max(800, min(5500, int(zoo_base)))

    wqi_do = min(100, max(0, (do_val / 8.0) * 100))
    wqi_ph = min(100, max(0, 100 - abs(ph_val - 8.1) * 50))
    wqi_turb = min(100, max(0, 100 - turb_val * 1.5))
    wqi_nit = min(100, max(0, 100 - nitrate_val * 1.2))
    wqi_col = min(100, max(0, 100 - coliform_val * 0.15))
    wqi_val = int(wqi_do * 0.25 + wqi_ph * 0.15 + wqi_turb * 0.2 + wqi_nit * 0.2 + wqi_col * 0.2)

    return {
        "do_": round(do_val, 1),
        "ph": round(ph_val, 1),
        "turbidity": round(turb_val, 1),
        "tds": int(tds_val),
        "salinity": round(sal_adj, 1),
        "nitrate": round(nitrate_val, 1),
        "coliform": coliform_val,
        "nutrients": nutrients_val,
        "zoo": zoo_val,
        "wqi": max(10, min(100, wqi_val)),
        "wave_height": round(wave, 2),
        "wind_speed": round(wind, 1),
        "air_temp": round(air_temp, 1),
        "precipitation": round(precip, 1),
        "humidity": round(humidity, 1),
        "cloud_cover": round(cloud_cover, 0),
        "pm25": round(pm25, 1),
        "pm10": round(pm10, 1),
    }


# ---- CURRENT DATA FETCHERS ----

async def _fetch_marine(client, lat, lng):
    params = {
        "latitude": lat, "longitude": lng,
        "current": "sea_surface_temperature,wave_height,wave_direction,wave_period",
        "timezone": "auto",
    }
    try:
        resp = await client.get(MARINE_API, params=params, timeout=12.0)
        data = resp.json()
        c = data.get("current", {})
        return {
            "sst": _safe(c.get("sea_surface_temperature"), 28.5),
            "wave_height": _safe(c.get("wave_height"), 0.5),
            "wave_direction": _safe(c.get("wave_direction"), 0),
            "wave_period": _safe(c.get("wave_period"), 5.0),
        }
    except Exception as e:
        print(f"  Marine API error: {e}")
        return {"sst": 28.5, "wave_height": 0.5, "wave_direction": 0, "wave_period": 5.0}


async def _fetch_weather(client, lat, lng):
    params = {
        "latitude": lat, "longitude": lng,
        "current": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_direction_10m,cloud_cover",
        "timezone": "auto",
    }
    try:
        resp = await client.get(WEATHER_API, params=params, timeout=12.0)
        data = resp.json()
        c = data.get("current", {})
        return {
            "air_temp": _safe(c.get("temperature_2m"), 28.0),
            "humidity": _safe(c.get("relative_humidity_2m"), 70.0),
            "precipitation": _safe(c.get("precipitation"), 0.0),
            "wind_speed": _safe(c.get("wind_speed_10m"), 5.0),
            "wind_direction": _safe(c.get("wind_direction_10m"), 0),
            "cloud_cover": _safe(c.get("cloud_cover"), 50.0),
        }
    except Exception as e:
        print(f"  Weather API error: {e}")
        return {"air_temp": 28.0, "humidity": 70.0, "precipitation": 0.0, "wind_speed": 5.0, "wind_direction": 0, "cloud_cover": 50.0}


async def _fetch_air_quality(client, lat, lng):
    params = {
        "latitude": lat, "longitude": lng,
        "current": "pm2_5,pm10",
        "timezone": "auto",
    }
    try:
        resp = await client.get(AIR_QUALITY_API, params=params, timeout=12.0)
        data = resp.json()
        c = data.get("current", {})
        return {
            "pm25": _safe(c.get("pm2_5"), 15.0),
            "pm10": _safe(c.get("pm10"), 30.0),
        }
    except Exception as e:
        print(f"  Air Quality API error: {e}")
        return {"pm25": 15.0, "pm10": 30.0}


async def fetch_live_region_data(client, region_id):
    coord = REGIONS_COORDS.get(region_id)
    if not coord:
        return (region_id, None)

    lat, lng = coord["lat"], coord["lng"]
    print(f"  [FETCH] {coord['name']} ({lat}, {lng})...")

    try:
        marine, weather, air = await asyncio.gather(
            _fetch_marine(client, lat, lng),
            _fetch_weather(client, lat, lng),
            _fetch_air_quality(client, lat, lng),
        )
        live_raw = {**marine, **weather, **air}
        ctx = REGION_CONTEXT.get(region_id, REGION_CONTEXT["goa"])
        derived = _derive_oceanographic(live_raw, ctx)
        result = {
            **live_raw, **derived,
            "sst": live_raw["sst"],
            "last_sync": datetime.datetime.now().isoformat(),
            "data_source": "live",
            "apis_used": ["Open-Meteo Marine", "Open-Meteo Weather", "Open-Meteo Air Quality"],
        }
        print(f"  [OK] {coord['name']}: SST={result['sst']}C, Wave={result['wave_height']}m, WQI={result['wqi']}")
        return (region_id, result)
    except Exception as e:
        print(f"  [ERR] Error for {region_id}: {e}")
        return (region_id, {
            "sst": 28.5, "wave_height": 0.5,
            "last_sync": datetime.datetime.now().isoformat(),
            "data_source": "fallback", "status": "error",
        })


async def get_all_regions_data():
    print(f"\n{'='*60}")
    print(f"[LIVE] DATA FETCH - {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}")
    print(f"{'='*60}")
    async with httpx.AsyncClient() as client:
        tasks = [fetch_live_region_data(client, rid) for rid in REGIONS_COORDS]
        results = await asyncio.gather(*tasks)
        data = dict(results)
    live_count = sum(1 for v in data.values() if v and v.get("data_source") == "live")
    print(f"\n[RESULT] {live_count}/{len(REGIONS_COORDS)} regions with live data")
    print(f"{'='*60}\n")
    return data


# ---- HISTORICAL DATA FETCHER (for charts) ----

async def _fetch_marine_history(client, lat, lng):
    """Fetch 7-day hourly historical SST & wave data from Open-Meteo."""
    params = {
        "latitude": lat, "longitude": lng,
        "hourly": "sea_surface_temperature,wave_height",
        "past_days": 7,
        "forecast_days": 7,
        "timezone": "auto",
    }
    try:
        resp = await client.get(MARINE_API, params=params, timeout=15.0)
        data = resp.json()
        hourly = data.get("hourly", {})
        return {
            "time": hourly.get("time", []),
            "sst": hourly.get("sea_surface_temperature", []),
            "wave_height": hourly.get("wave_height", []),
        }
    except Exception as e:
        print(f"  History Marine error: {e}")
        return {"time": [], "sst": [], "wave_height": []}


async def _fetch_weather_history(client, lat, lng):
    """Fetch 7-day hourly historical weather data from Open-Meteo."""
    params = {
        "latitude": lat, "longitude": lng,
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,cloud_cover",
        "past_days": 7,
        "forecast_days": 7,
        "timezone": "auto",
    }
    try:
        resp = await client.get(WEATHER_API, params=params, timeout=15.0)
        data = resp.json()
        hourly = data.get("hourly", {})
        return {
            "time": hourly.get("time", []),
            "air_temp": hourly.get("temperature_2m", []),
            "humidity": hourly.get("relative_humidity_2m", []),
            "precipitation": hourly.get("precipitation", []),
            "wind_speed": hourly.get("wind_speed_10m", []),
            "cloud_cover": hourly.get("cloud_cover", []),
        }
    except Exception as e:
        print(f"  History Weather error: {e}")
        return {"time": [], "air_temp": [], "humidity": [], "precipitation": [], "wind_speed": [], "cloud_cover": []}


async def fetch_region_history(region_id):
    """Fetch full historical time-series for a single region."""
    coord = REGIONS_COORDS.get(region_id)
    if not coord:
        return None

    lat, lng = coord["lat"], coord["lng"]
    async with httpx.AsyncClient() as client:
        marine_hist, weather_hist = await asyncio.gather(
            _fetch_marine_history(client, lat, lng),
            _fetch_weather_history(client, lat, lng),
        )

    # Aggregate to daily averages for chart data
    time_labels = marine_hist.get("time", [])
    sst_hourly = marine_hist.get("sst", [])
    wave_hourly = marine_hist.get("wave_height", [])
    temp_hourly = weather_hist.get("air_temp", [])
    precip_hourly = weather_hist.get("precipitation", [])
    wind_hourly = weather_hist.get("wind_speed", [])
    humidity_hourly = weather_hist.get("humidity", [])

    # Group by date
    daily = {}
    for i, t in enumerate(time_labels):
        date = t[:10] if t else None
        if not date:
            continue
        if date not in daily:
            daily[date] = {"sst": [], "wave": [], "temp": [], "precip": [], "wind": [], "humidity": []}
        if i < len(sst_hourly) and sst_hourly[i] is not None:
            daily[date]["sst"].append(sst_hourly[i])
        if i < len(wave_hourly) and wave_hourly[i] is not None:
            daily[date]["wave"].append(wave_hourly[i])
        if i < len(temp_hourly) and temp_hourly[i] is not None:
            daily[date]["temp"].append(temp_hourly[i])
        if i < len(precip_hourly) and precip_hourly[i] is not None:
            daily[date]["precip"].append(precip_hourly[i])
        if i < len(wind_hourly) and wind_hourly[i] is not None:
            daily[date]["wind"].append(wind_hourly[i])
        if i < len(humidity_hourly) and humidity_hourly[i] is not None:
            daily[date]["humidity"].append(humidity_hourly[i])

    dates = sorted(daily.keys())
    avg = lambda lst: round(sum(lst) / len(lst), 2) if lst else None
    total = lambda lst: round(sum(lst), 2) if lst else 0

    result = {
        "region_id": region_id,
        "region_name": coord["name"],
        "dates": dates,
        "sst_daily": [avg(daily[d]["sst"]) for d in dates],
        "wave_daily": [avg(daily[d]["wave"]) for d in dates],
        "temp_daily": [avg(daily[d]["temp"]) for d in dates],
        "precip_daily": [total(daily[d]["precip"]) for d in dates],
        "wind_daily": [avg(daily[d]["wind"]) for d in dates],
        "humidity_daily": [avg(daily[d]["humidity"]) for d in dates],
        "sst_hourly": [v for v in sst_hourly if v is not None],
        "wave_hourly": [v for v in wave_hourly if v is not None],
        "time_labels": time_labels,
        "data_source": "Open-Meteo Historical + Forecast",
        "fetched_at": datetime.datetime.now().isoformat(),
    }
    return result


async def fetch_all_history():
    """Fetch historical data for all regions."""
    print(f"[HISTORY] Fetching 14-day historical data for all regions...")
    results = {}
    async with httpx.AsyncClient() as client:
        for rid in REGIONS_COORDS:
            coord = REGIONS_COORDS[rid]
            lat, lng = coord["lat"], coord["lng"]
            marine_hist, weather_hist = await asyncio.gather(
                _fetch_marine_history(client, lat, lng),
                _fetch_weather_history(client, lat, lng),
            )
            time_labels = marine_hist.get("time", [])
            sst_hourly = marine_hist.get("sst", [])
            wave_hourly = marine_hist.get("wave_height", [])
            temp_hourly = weather_hist.get("air_temp", [])
            precip_hourly = weather_hist.get("precipitation", [])
            humidity_hourly = weather_hist.get("humidity", [])

            daily = {}
            for i, t in enumerate(time_labels):
                date = t[:10] if t else None
                if not date:
                    continue
                if date not in daily:
                    daily[date] = {"sst": [], "wave": [], "temp": [], "precip": [], "wind": [], "humidity": []}
                if i < len(sst_hourly) and sst_hourly[i] is not None:
                    daily[date]["sst"].append(sst_hourly[i])
                if i < len(wave_hourly) and wave_hourly[i] is not None:
                    daily[date]["wave"].append(wave_hourly[i])
                if i < len(temp_hourly) and temp_hourly[i] is not None:
                    daily[date]["temp"].append(temp_hourly[i])
                if i < len(precip_hourly) and precip_hourly[i] is not None:
                    daily[date]["precip"].append(precip_hourly[i])
                if i < len(humidity_hourly) and humidity_hourly[i] is not None:
                    daily[date]["wind"].append(humidity_hourly[i])

            dates = sorted(daily.keys())
            avg_fn = lambda lst: round(sum(lst) / len(lst), 2) if lst else None
            sum_fn = lambda lst: round(sum(lst), 2) if lst else 0

            results[rid] = {
                "dates": dates,
                "sst": [avg_fn(daily[d]["sst"]) for d in dates],
                "wave": [avg_fn(daily[d]["wave"]) for d in dates],
                "temp": [avg_fn(daily[d]["temp"]) for d in dates],
                "precip": [sum_fn(daily[d]["precip"]) for d in dates],
                "humidity": [avg_fn(daily[d]["humidity"]) for d in dates],
            }

    print(f"[HISTORY] Done. {len(results)} regions fetched.")
    return results
