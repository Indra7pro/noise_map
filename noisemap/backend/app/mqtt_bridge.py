"""MQTT -> hub bridge. Topic: noisemap/{project}/sensor/{sensor_id}/spl  (+ .../status for LWT)."""
import json, logging, os
import paho.mqtt.client as mqtt

log = logging.getLogger("mqtt")


class MqttBridge:
    def __init__(self, hub, host, port):
        self.hub, self.host, self.port = hub, host, port
        hub.mqtt.update(host=host, port=port, connected=False)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"noisemap-backend-{os.getpid()}")
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 5)

    def start(self):
        self.client.connect_async(self.host, self.port)
        self.client.loop_start()

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        ok = not reason_code.is_failure
        self.hub.mqtt["connected"] = ok
        if ok:
            client.subscribe([("noisemap/+/sensor/+/spl", 0), ("noisemap/+/sensor/+/status", 1)])
            log.info("MQTT connected to %s:%s", self.host, self.port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.hub.mqtt["connected"] = False

    def _on_message(self, client, userdata, msg):
        parts = msg.topic.split("/")
        if len(parts) != 5:
            return
        sid, kind = parts[3], parts[4]
        try:
            if kind == "spl":
                d = json.loads(msg.payload)
                self.hub.ingest_threadsafe(sid, d.get("spl_db"), d.get("dbfs"), d.get("peak_db"), via="mqtt")
            elif kind == "status" and msg.payload.decode(errors="ignore").strip() == "offline":
                self.hub.loop.call_soon_threadsafe(self.hub.mark_offline, sid)
        except Exception as e:
            log.warning("bad message on %s: %s", msg.topic, e)
