"""Shared state: config, latest readings, WebSocket fan-out, simulator loop."""
import asyncio, json, math, pathlib, re, time

from . import sim

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
CFG_FILE = DATA_DIR / "config.json"
ONLINE_WINDOW_S = 6.0
_SAFE = re.compile(r"[^A-Za-z0-9_-]")

DEFAULT_CFG = {
    "profile": "indoor", "mode": "live", "sensor_count": 4, "idw_power": 2.0,
    "area": {"w": 20.0, "h": 12.0}, "sensors": {}, "sources": [],
}


def clean_id(s):
    return _SAFE.sub("_", str(s))[:24] or "S"


class Hub:
    def __init__(self):
        DATA_DIR.mkdir(exist_ok=True)
        self.cfg = self._load()
        self.readings = {}          # sid -> {spl_db, dbfs, peak_db, ts}
        self.lwt_offline = set()    # nodes whose MQTT last-will fired
        self.clients = {}           # websocket -> client id
        self.loop = None
        self.mqtt = {"connected": False, "host": "127.0.0.1", "port": 1883}

    # ---- config ----
    def _load(self):
        try:
            return {**DEFAULT_CFG, **json.loads(CFG_FILE.read_text())}
        except Exception:
            return json.loads(json.dumps(DEFAULT_CFG))

    def _save(self):
        try:
            CFG_FILE.write_text(json.dumps(self.cfg, indent=1))
        except OSError:
            pass

    async def set_config(self, new, origin=None):
        self.cfg = new
        self._save()
        await self.broadcast({"type": "config", "config": self.cfg}, skip=origin)

    def _auto_place(self, sid):
        n = len(self.cfg["sensors"])
        cols = max(1, math.ceil(math.sqrt(n + 1)))
        a = self.cfg["area"]
        self.cfg["sensors"][sid] = {
            "x": round(a["w"] * ((n % cols) + 0.5) / cols, 1),
            "y": round(a["h"] * ((n // cols) + 0.5) / cols, 1),
        }

    # ---- ingest ----
    def ingest_threadsafe(self, *args, **kw):
        if self.loop:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.ingest(*args, **kw)))

    async def ingest(self, sid, spl, dbfs=None, peak=None, via="mqtt"):
        mode = self.cfg["mode"]
        if (via == "sim") != (mode == "sim") and via != "http":
            return                                   # sim data only in sim mode, MQTT only in live mode
        try:
            spl = float(spl)
        except (TypeError, ValueError):
            return
        if not math.isfinite(spl) or not 0 <= spl <= 140:
            return
        sid = clean_id(sid)
        if sid not in self.cfg["sensors"]:
            self._auto_place(sid)
            self._save()
            await self.broadcast({"type": "config", "config": self.cfg})
        r = {"sensor_id": sid, "spl_db": round(spl, 1),
             "dbfs": dbfs if dbfs is not None else round(spl - 120, 1),
             "peak_db": peak if peak is not None else round(spl, 1), "ts": time.time()}
        self.readings[sid] = r
        self.lwt_offline.discard(sid)
        await self.broadcast({"type": "reading", **r})

    def mark_offline(self, sid):
        self.lwt_offline.add(clean_id(sid))

    # ---- websocket fan-out ----
    async def broadcast(self, msg, skip=None):
        text = json.dumps(msg)
        for ws, cid in list(self.clients.items()):
            if skip and cid == skip:
                continue
            try:
                await ws.send_text(text)
            except Exception:
                self.clients.pop(ws, None)

    def status(self):
        now = time.time()
        ages = {s: round(now - r["ts"], 1) for s, r in self.readings.items()}
        online = [s for s, a in ages.items() if a < ONLINE_WINDOW_S and s not in self.lwt_offline]
        return {"type": "status", "ages": ages, "online": online, "mqtt": self.mqtt}

    def snapshot(self):
        return {**self.status(), "type": "snapshot", "config": self.cfg, "readings": self.readings}

    # ---- 1 Hz loop: simulator + status ----
    async def tick_loop(self):
        while True:
            if self.cfg["mode"] == "sim":
                await self._simulate()
            await self.broadcast(self.status())
            await asyncio.sleep(1.0)

    async def _simulate(self):
        for i in range(1, self.cfg["sensor_count"] + 1):
            sid = f"S{i}"
            if sid not in self.cfg["sensors"]:
                self._auto_place(sid)
                self._save()
                await self.broadcast({"type": "config", "config": self.cfg})
        indoor = self.cfg["profile"] == "indoor"
        for sid, p in list(self.cfg["sensors"].items()):
            lvl = sim.sensor_level(p["x"], p["y"], self.cfg["sources"], indoor)
            spl, dbfs, peak = sim.reading(lvl)
            await self.ingest(sid, spl, dbfs, peak, via="sim")


hub = Hub()
