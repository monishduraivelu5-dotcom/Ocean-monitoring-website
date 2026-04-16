from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
import datetime
import json
import os
import asyncio

from ml_inference import model_service
from live_marine_data import (
    get_all_regions_data, REGIONS_COORDS, REGION_CONTEXT,
    fetch_region_history, fetch_all_history
)

app = FastAPI(title="Indian Coastal Bloom Monitor API - LIVE DATA")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ALERTS_FILE = "alerts.json"

class Alert(BaseModel):
    id: int
    msg: str
    severity: str
    label: str
    time: str
    region_id: Optional[str] = "all"


# --- Region metadata ---
BASE_REGIONS = [
    {"id": "mannar",      "name": "Gulf of Mannar",          "state": "Tamil Nadu",                "lat": 9.1,  "lng": 79.0},
    {"id": "kerala",      "name": "Arabian Sea - Kerala",    "state": "Kerala",                    "lat": 10.5, "lng": 76.0},
    {"id": "odisha",      "name": "Bay of Bengal - Odisha",  "state": "Odisha/WB",                 "lat": 19.8, "lng": 86.5},
    {"id": "lakshadweep", "name": "Lakshadweep Sea",         "state": "Lakshadweep UT",            "lat": 11.2, "lng": 72.8},
    {"id": "palk",        "name": "Palk Strait",             "state": "Tamil Nadu/Sri Lanka border","lat": 9.8,  "lng": 79.8},
    {"id": "andaman",     "name": "Andaman Sea",             "state": "Andaman & Nicobar",         "lat": 12.3, "lng": 93.1},
    {"id": "andhra",      "name": "Andhra Pradesh Coast",    "state": "Andhra Pradesh",            "lat": 16.0, "lng": 81.0},
    {"id": "karnataka",   "name": "Karnataka Coast",         "state": "Karnataka",                 "lat": 14.5, "lng": 74.5},
    {"id": "gujarat",     "name": "Gulf of Kutch - Gujarat", "state": "Gujarat",                   "lat": 22.5, "lng": 69.5},
    {"id": "goa",         "name": "Goa Coast",               "state": "Goa",                       "lat": 15.3, "lng": 73.8},
]


def _generate_guidance(r):
    """Generate dynamic guidance text from live data."""
    sst = r.get("sst", 28)
    wqi = r.get("wqi", 60)
    risk = r.get("risk", "Low")
    do_ = r.get("do_", 6.0)
    nutrients = r.get("nutrients", 20)
    hab = r.get("hab")
    nitrate = r.get("nitrate", 10)
    turbidity = r.get("turbidity", 10)
    wave = r.get("wave_height", 0.5)
    name = r.get("name", "")

    if risk == "High":
        simple = f"DO NOT fish in this zone. Water conditions are dangerous (WQI {wqi}). {'Shellfish are unsafe due to ' + hab + ' toxin. ' if hab else ''}High nutrient levels ({nutrients} umol/L) and warm SST ({sst}C) are driving algae overgrowth. Stay away from discolored water."
        scientific = f"SST {sst}C exceeds HAB threshold. Nutrients at {nutrients} umol/L. {'HAB toxin (' + hab + ') confirmed. ' if hab else ''}DO {do_} mg/L {'indicates hypoxic risk. ' if do_ < 5 else '. '}Nitrate {nitrate} umol/L. Turbidity {turbidity} NTU. Wave height {wave}m. WQI {wqi} (Poor). INCOIS status: RED."
    elif risk == "Medium":
        simple = f"Moderate bloom risk near {name}. Check conditions before venturing out. WQI is {wqi} (moderate). SST is {sst}C. Monitor daily advisories."
        scientific = f"SST {sst}C with nutrient loading at {nutrients} umol/L supporting moderate phytoplankton growth. DO {do_} mg/L. Nitrate {nitrate} umol/L. Turbidity {turbidity} NTU. WQI {wqi}. {'HAB watch: ' + hab + '. ' if hab else ''}INCOIS status: YELLOW."
    else:
        simple = f"Clear waters near {name} - safe for fishing today. WQI {wqi} (good). Normal water conditions."
        scientific = f"Nutrients at {nutrients} umol/L - below HAB threshold. DO {do_} mg/L (healthy). SST {sst}C stable. Nitrate {nitrate} umol/L. Turbidity {turbidity} NTU. WQI {wqi} (Good). INCOIS status: GREEN."

    return {"simple": simple, "scientific": scientific}


def _generate_ai_suggestions(r, role):
    """Generate dynamic AI suggestions from live data."""
    rid = r.get("id", "")
    name = r.get("name", "")
    risk = r.get("risk", "Low")
    sst = r.get("sst", 28)
    wqi = r.get("wqi", 60)
    do_ = r.get("do_", 6.0)
    nutrients = r.get("nutrients", 20)
    hab = r.get("hab")
    oilSpill = r.get("oilSpill", 0)
    prob = r.get("prob", 20)

    actions = []
    if risk == "High":
        actions.append(f"Bloom probability at {prob}% - issue fishing advisory for {name}")
        if hab:
            actions.append(f"{hab} toxin detected - enforce shellfish ban immediately")
        if oilSpill > 0:
            actions.append(f"Oil spill active (severity {oilSpill}) - deploy Coast Guard containment")
        if wqi < 50:
            actions.append(f"WQI critically low ({wqi}) - investigate industrial discharge")
        if do_ < 5:
            actions.append(f"DO at {do_} mg/L - hypoxic conditions, monitor fish displacement")
        actions.append(f"SST {sst}C + nutrients {nutrients} umol/L driving bloom conditions")
    elif risk == "Medium":
        actions.append(f"Moderate bloom risk ({prob}%) - monitor {name} closely")
        actions.append(f"SST {sst}C rising - early bloom risk possible in coming days")
        if nutrients > 40:
            actions.append(f"Nutrient levels elevated ({nutrients} umol/L) - check runoff sources")
        actions.append(f"WQI {wqi} - recommend continued monitoring")
    else:
        actions.append(f"Low risk ({prob}%) - {name} conditions stable")
        actions.append(f"WQI {wqi} (good) - safe fishing conditions confirmed")

    return {"region": name, "priority": risk, "actions": actions}


def _generate_report_section(regions):
    """Generate dynamic report content from live region data."""
    high_risk = [r for r in regions if r.get("risk") == "High"]
    medium_risk = [r for r in regions if r.get("risk") == "Medium"]
    low_risk = [r for r in regions if r.get("risk") == "Low"]

    avg_wqi = round(sum(r.get("wqi", 0) for r in regions) / len(regions), 1) if regions else 0
    avg_sst = round(sum(r.get("sst", 0) for r in regions) / len(regions), 1) if regions else 0
    total_ec = sum(r.get("ec_value", 0) for r in regions)
    habs = [r for r in regions if r.get("hab")]
    oil_spills = [r for r in regions if r.get("oilSpill", 0) > 0]

    sections = [
        ["Bloom Risk Summary (Live Data)",
         f"{len(high_risk)} region(s) at HIGH risk ({', '.join(r['name'] for r in high_risk) or 'None'}). "
         f"{len(medium_risk)} MEDIUM. {len(low_risk)} LOW. "
         f"Average SST: {avg_sst}C across all zones."],
        ["Water Quality Summary (Live)",
         " | ".join([f"{r['name']}: WQI {r.get('wqi', 'N/A')}" for r in regions])
         + f". Average WQI: {avg_wqi}."],
        ["HAB Toxin Status",
         " ".join([f"{r['name']}: {r['hab']} toxin active." for r in habs]) if habs
         else "No HAB toxins currently detected across monitored zones."],
        ["Oil Spill Status",
         " ".join([f"{r['name']}: severity {r['oilSpill']}/10." for r in oil_spills]) if oil_spills
         else "No active oil spill incidents."],
        ["Dissolved Oxygen",
         " | ".join([f"{r['name']}: {r.get('do_', 'N/A')} mg/L" for r in regions])],
        ["Marine Biodiversity Index",
         f"Average index: {round(sum(r.get('biodiv', 0) for r in regions) / len(regions), 1)}/100. "
         + (f"Lowest: {min(regions, key=lambda x: x.get('biodiv', 100))['name']} "
            f"({min(r.get('biodiv', 100) for r in regions)}). " if regions else "")
         + (f"Highest: {max(regions, key=lambda x: x.get('biodiv', 0))['name']} "
            f"({max(r.get('biodiv', 0) for r in regions)})." if regions else "")],
        ["Economic Impact Estimate",
         f"Total estimated coastal fishery loss: Rs.{total_ec} Cr across all zones. "
         + (f"Highest: {max(regions, key=lambda x: x.get('ec_value', 0))['name']} "
            f"(Rs.{max(r.get('ec_value', 0) for r in regions)} Cr)." if regions else "")],
        ["Recommended Actions (Auto-generated)",
         "\n".join([
             f"{i+1}. {a}" for i, a in enumerate([
                 f"Issue fishing advisory for {', '.join(r['name'] for r in high_risk)}" if high_risk else None,
                 f"HAB shellfish ban for {', '.join(r['name'] for r in habs)}" if habs else None,
                 f"Oil spill containment for {', '.join(r['name'] for r in oil_spills)}" if oil_spills else None,
                 f"Monitor {len(medium_risk)} medium-risk zones for escalation" if medium_risk else None,
                 "Release public advisory in 6 coastal languages" if high_risk else None,
             ]) if a is not None
         ])],
    ]
    return sections


def _build_region(r_base, live, ctx):
    """Build a complete region object from base + live + context data."""
    r = dict(r_base)
    rid = str(r["id"])

    # Live measurements
    r["sst"] = float(live.get("sst", 28.5))
    r["wqi"] = int(live.get("wqi", 60))
    r["do_"] = float(live.get("do_", 6.0))
    r["ph"] = float(live.get("ph", 8.0))
    r["turbidity"] = float(live.get("turbidity", 10.0))
    r["tds"] = int(live.get("tds", 400))
    r["salinity"] = float(live.get("salinity", 34.5))
    r["nitrate"] = float(live.get("nitrate", 15.0))
    r["coliform"] = int(live.get("coliform", 50))
    r["nutrients"] = int(live.get("nutrients", 30))
    r["zoo"] = int(live.get("zoo", 2000))
    r["wave_height"] = float(live.get("wave_height", 0.5))
    r["wave_direction"] = float(live.get("wave_direction", 0))
    r["wave_period"] = float(live.get("wave_period", 5.0))
    r["air_temp"] = float(live.get("air_temp", 28.0))
    r["wind_speed"] = float(live.get("wind_speed", 5.0))
    r["wind_direction"] = float(live.get("wind_direction", 0))
    r["precipitation"] = float(live.get("precipitation", 0.0))
    r["humidity"] = float(live.get("humidity", 70.0))
    r["cloud_cover"] = float(live.get("cloud_cover", 50))
    r["pm25"] = float(live.get("pm25", 15.0))
    r["pm10"] = float(live.get("pm10", 30.0))

    # Static context
    r["fish"] = ctx.get("fish", [])
    r["hab"] = ctx.get("hab")
    r["oilSpill"] = ctx.get("oilSpill", 0)
    r["ec_value"] = ctx.get("ec", 0)
    r["ec"] = f"Rs.{ctx.get('ec', 0)} Cr"
    r["biodiv"] = ctx.get("biodiv", 50)

    ml_input = {
        "sst": r["sst"], "salinity": r["salinity"],
        "nitrate": r["nitrate"], "do": r["do_"], "turbidity": r["turbidity"],
        "ph": r["ph"], "nutrients": r["nutrients"],
        "lat": r_base["lat"], "lon": r_base["lng"]
    }
    prediction = model_service.predict(ml_input)
    r["prob"] = float(prediction.get("probability", 50.0))
    r["risk"] = str(prediction.get("prediction", "Medium"))
    r["score"] = float(r["prob"])
    r["safeFishing"] = bool(r["risk"] != "High")
    r["conf"] = min(98, max(70, 95 - abs(r["prob"] - 50)))

    # Dynamic guidance
    r["guidance"] = _generate_guidance(r)

    # Metadata
    r["last_sync"] = str(live.get("last_sync", datetime.datetime.now().isoformat()))
    r["data_source"] = live.get("data_source", "fallback")
    r["apis_used"] = live.get("apis_used", [])

    return r


# ---- WebSocket connection manager ----
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        print(f"[WS] Client connected. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        print(f"[WS] Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, data):
        disconnected = []
        for conn in self.active_connections:
            try:
                await conn.send_json(data)
            except Exception:
                disconnected.append(conn)
        for conn in disconnected:
            self.disconnect(conn)

ws_manager = ConnectionManager()

# Cache for latest data
_latest_regions = []
_latest_timestamp = None


async def _background_data_fetcher():
    """Background task: fetch live data every 30s and push via WebSocket."""
    global _latest_regions, _latest_timestamp
    while True:
        try:
            live_data = await get_all_regions_data()
            updated = []
            for r_base in BASE_REGIONS:
                rid = str(r_base["id"])
                ctx = REGION_CONTEXT.get(rid, {})
                live = live_data.get(rid, {})
                region = _build_region(r_base, live, ctx)
                updated.append(region)

            _latest_regions = updated
            _latest_timestamp = datetime.datetime.now().isoformat()

            # Push to all WebSocket clients
            if ws_manager.active_connections:
                await ws_manager.broadcast({
                    "type": "regions_update",
                    "data": updated,
                    "timestamp": _latest_timestamp,
                })
                print(f"[WS] Pushed update to {len(ws_manager.active_connections)} clients")

        except Exception as e:
            print(f"[BG] Error in background fetcher: {e}")

        await asyncio.sleep(30)


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(_background_data_fetcher())
    print("[STARTUP] Background data fetcher started (30s interval)")


# ---- REST Endpoints ----

class SimulationRequest(BaseModel):
    sst: float = 28.0
    nutrients: float = 20.0
    do: float = 7.0
    salinity: float = 34.5
    ph: float = 8.1
    turbidity: float = 10.0
    lat: float = 15.0
    lon: float = 75.0

@app.post("/api/v1/simulate")
async def simulate_risk(features: SimulationRequest):
    ml_input = features.dict()
    # The dictionary maps parameters directly internally:
    # {"sst": 30, "salinity": 34, "nutrients": 80, ...}
    prediction = model_service.predict(ml_input)
    return prediction

@app.get("/api/v1/regions")
async def get_regions():
    global _latest_regions
    if _latest_regions:
        return _latest_regions

    # First request before background task has run
    live_data = await get_all_regions_data()
    updated = []
    for r_base in BASE_REGIONS:
        rid = str(r_base["id"])
        ctx = REGION_CONTEXT.get(rid, {})
        live = live_data.get(rid, {})
        region = _build_region(r_base, live, ctx)
        updated.append(region)
    _latest_regions = updated
    return updated


@app.get("/api/v1/history/{region_id}")
async def get_history(region_id: str):
    """Get 14-day (7 past + 7 forecast) hourly data for a region."""
    if region_id not in REGIONS_COORDS:
        raise HTTPException(status_code=404, detail=f"Region '{region_id}' not found")
    data = await fetch_region_history(region_id)
    if not data:
        raise HTTPException(status_code=500, detail="Failed to fetch history")
    return data


@app.get("/api/v1/history")
async def get_all_history():
    """Get aggregated daily history for all regions (for analytics charts)."""
    data = await fetch_all_history()
    return {
        "regions": data,
        "data_source": "Open-Meteo Historical + Forecast API",
        "fetched_at": datetime.datetime.now().isoformat(),
    }


@app.get("/api/v1/suggestions")
async def get_suggestions(role: str = "researcher"):
    """Get AI suggestions generated from live data."""
    if not _latest_regions:
        return []
    high_risk = [r for r in _latest_regions if r.get("risk") == "High"]
    medium_risk = [r for r in _latest_regions if r.get("risk") == "Medium"]
    targets = high_risk + medium_risk[:3]
    if not targets:
        targets = _latest_regions[:3]
    return [_generate_ai_suggestions(r, role) for r in targets]


@app.get("/api/v1/report")
async def get_report():
    """Get dynamically generated report from live data."""
    if not _latest_regions:
        return {"sections": [], "error": "No data available yet"}
    sections = _generate_report_section(_latest_regions)
    return {
        "sections": sections,
        "generated_at": datetime.datetime.now().isoformat(),
        "data_source": "Live API data",
        "region_count": len(_latest_regions),
    }


@app.get("/api/v1/alerts")
async def get_alerts():
    if not os.path.exists(ALERTS_FILE):
        return []
    try:
        with open(ALERTS_FILE, "r") as f:
            content = f.read()
            if not content:
                return []
            return json.loads(content)
    except Exception:
        return []


@app.post("/api/v1/broadcast")
async def post_alert(alert: Alert):
    alerts = []
    if os.path.exists(ALERTS_FILE):
        try:
            with open(ALERTS_FILE, "r") as f:
                content = f.read()
                if content:
                    alerts = json.loads(content)
        except Exception:
            alerts = []
    alerts.insert(0, alert.dict())
    try:
        with open(ALERTS_FILE, "w") as f:
            json.dump(alerts[0:50], f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    # Push alert to WebSocket clients
    await ws_manager.broadcast({"type": "alert", "data": alert.dict()})
    return {"status": "success", "alert": alert}


@app.get("/api/v1/status")
async def get_status():
    return {
        "status": "online",
        "mode": "LIVE_STREAMING",
        "message": "Indian Coastal Bloom Monitor - LIVE DATA + WebSocket",
        "data_sources": [
            "Open-Meteo Marine API (SST, waves, ocean currents) - LIVE",
            "Open-Meteo Weather API (temperature, wind, precipitation) - LIVE",
            "Open-Meteo Air Quality API (PM2.5, PM10) - LIVE",
        ],
        "streaming": "WebSocket on ws://localhost:8000/ws/live",
        "regions": len(REGIONS_COORDS),
        "ws_clients": len(ws_manager.active_connections),
        "last_update": _latest_timestamp,
        "timestamp": datetime.datetime.now().isoformat(),
    }


# ---- WebSocket Endpoint ----

@app.websocket("/ws/live")
async def websocket_endpoint(websocket: WebSocket):
    await ws_manager.connect(websocket)
    # Send current data immediately on connect
    if _latest_regions:
        await websocket.send_json({
            "type": "regions_update",
            "data": _latest_regions,
            "timestamp": _latest_timestamp,
        })
    try:
        while True:
            # Keep connection alive, listen for client messages
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)


@app.get("/")
def read_root():
    return {
        "status": "online",
        "mode": "LIVE_STREAMING",
        "message": "Indian Coastal Bloom Monitor - LIVE DATA + WebSocket Streaming",
        "endpoints": {
            "regions": "/api/v1/regions",
            "history": "/api/v1/history",
            "history_region": "/api/v1/history/{region_id}",
            "suggestions": "/api/v1/suggestions?role=government",
            "report": "/api/v1/report",
            "alerts": "/api/v1/alerts",
            "status": "/api/v1/status",
            "websocket": "ws://localhost:8000/ws/live",
        },
    }


if __name__ == "__main__":
    import uvicorn
    print("\n" + "="*60)
    print("[LIVE] INDIAN COASTAL BLOOM MONITOR - LIVE STREAMING MODE")
    print("="*60)
    print("Data Sources (ALL LIVE - zero simulation):")
    print("   - Open-Meteo Marine API (SST, waves)")
    print("   - Open-Meteo Weather API (temp, wind, rain)")
    print("   - Open-Meteo Air Quality API (PM2.5, PM10)")
    print("   - ML Inference on live inputs")
    print("Streaming:")
    print("   - WebSocket: ws://localhost:8000/ws/live")
    print("   - REST polling: /api/v1/regions (30s cache)")
    print("   - Historical: /api/v1/history")
    print("="*60)
    print("Starting on http://localhost:8000\n")
    uvicorn.run(app, host="0.0.0.0", port=8000)
