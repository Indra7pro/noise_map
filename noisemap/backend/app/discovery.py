"""UDP auto-discovery: ESP32 broadcasts NOISEMAP_DISCOVER, we answer with the broker port.
The node takes our IP from the reply packet, so nothing is hard-coded in firmware."""
import logging, socket, threading

log = logging.getLogger("discovery")
PORT = 4210


def start(mqtt_port):
    def run():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", PORT))
        except OSError as e:
            log.error("discovery disabled, cannot bind UDP %d: %s", PORT, e)
            return
        while True:
            data, addr = s.recvfrom(128)
            if data.strip() == b"NOISEMAP_DISCOVER":
                s.sendto(f"NOISEMAP_BROKER {mqtt_port}".encode(), addr)
    threading.Thread(target=run, daemon=True).start()
