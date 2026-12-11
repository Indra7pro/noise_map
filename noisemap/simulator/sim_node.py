"""Fake ESP32 node for testing without hardware: python sim_node.py --id S9 --base 55
Finds the broker with the same UDP discovery the firmware uses."""
import argparse, json, random, socket, time
import paho.mqtt.client as mqtt

ap = argparse.ArgumentParser()
ap.add_argument("--id", default="S9"); ap.add_argument("--base", type=float, default=55)
ap.add_argument("--host", default=None); ap.add_argument("--port", type=int, default=None)
a = ap.parse_args()

host, port = a.host, a.port
if not host:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1); s.settimeout(2)
    s.sendto(b"NOISEMAP_DISCOVER", ("255.255.255.255", 4210))
    data, addr = s.recvfrom(64); host, port = addr[0], int(data.split()[1]); print("discovered", host, port)
c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"fake-{a.id}")
c.will_set(f"noisemap/default/sensor/{a.id}/status", "offline", 1, True)
c.connect(host, port or 1883); c.loop_start()
c.publish(f"noisemap/default/sensor/{a.id}/status", "online", 1, True)
while True:
    spl = a.base + random.gauss(0, 2)
    c.publish(f"noisemap/default/sensor/{a.id}/spl", json.dumps({"sensor_id": a.id, "spl_db": round(spl, 1), "dbfs": round(spl - 120, 1), "peak_db": round(spl + 3, 1)}))
    time.sleep(1)
