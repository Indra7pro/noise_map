import asyncio, os, pathlib
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import discovery
from .hub import hub
from .mqtt_bridge import MqttBridge

MQTT_HOST = os.environ.get("NOISEMAP_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("NOISEMAP_MQTT_PORT", "1883"))
FRONTEND = pathlib.Path(__file__).resolve().parent.parent.parent / "frontend"


class Pos(BaseModel):
    x: float
    y: float


class Src(BaseModel):
    id: str = "v1"
    x: float
    y: float
    db: float = Field(90, ge=0, le=140)


class Area(BaseModel):
    w: float = Field(20, gt=0, le=1000)
    h: float = Field(12, gt=0, le=1000)


class Config(BaseModel):
    profile: Literal["indoor", "outdoor"] = "indoor"
    mode: Literal["sim", "live"] = "live"
    sensor_count: int = Field(4, ge=1, le=64)
    idw_power: float = Field(2.0, ge=0.5, le=6)
    area: Area = Area()
    sensors: dict[str, Pos] = {}
    sources: list[Src] = []


class Ingest(BaseModel):
    sensor_id: str
    spl_db: float
    dbfs: Optional[float] = None
    peak_db: Optional[float] = None


@asynccontextmanager
async def lifespan(app):
    hub.loop = asyncio.get_running_loop()
    bridge = MqttBridge(hub, MQTT_HOST, MQTT_PORT)
    bridge.start()
    discovery.start(MQTT_PORT)
    task = asyncio.create_task(hub.tick_loop())
    yield
    task.cancel()
    bridge.stop()


app = FastAPI(title="Noise mapping platform", lifespan=lifespan)


@app.get("/api/state")
async def state():
    return hub.snapshot()


@app.get("/api/config")
async def get_config():
    return hub.cfg


@app.put("/api/config")
async def put_config(cfg: Config, cid: Optional[str] = None):
    await hub.set_config(cfg.model_dump(), origin=cid)
    return {"ok": True}


@app.post("/api/ingest")
async def ingest(m: Ingest):
    await hub.ingest(m.sensor_id, m.spl_db, m.dbfs, m.peak_db, via="http")
    return {"ok": True}


@app.websocket("/ws/telemetry")
async def telemetry(ws: WebSocket, cid: str = Query("")):
    await ws.accept()
    hub.clients[ws] = cid
    try:
        await ws.send_json(hub.snapshot())
        while True:
            await ws.receive_text()          # keep-alive; clients send nothing important
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.pop(ws, None)


app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
