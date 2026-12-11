#!/usr/bin/env python3
"""One-click launcher: venv + deps, MQTT broker, backend, GUI, (optional) Wi-Fi hotspot, browser."""
import argparse, hashlib, os, pathlib, shutil, signal, socket, subprocess, sys, time, urllib.request, webbrowser

ROOT = pathlib.Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PY = VENV / "bin" / "python"


def ensure_venv():
    if os.environ.get("NOISEMAP_IN_VENV"):
        return
    if not PY.exists():
        print("» Creating virtual environment ...")
        if subprocess.run([sys.executable, "-m", "venv", str(VENV)]).returncode != 0:
            shutil.rmtree(VENV, ignore_errors=True)
            sys.exit("python3-venv is missing. Run:  sudo apt install python3-venv   then ./run.sh again")
    req = ROOT / "requirements.txt"
    stamp = VENV / ".req-stamp"
    digest = hashlib.sha256(req.read_bytes()).hexdigest()
    if not stamp.exists() or stamp.read_text() != digest:
        print("» Installing Python dependencies ...")
        subprocess.check_call([str(PY), "-m", "pip", "install", "-q", "-r", str(req)])
        stamp.write_text(digest)
    os.environ["NOISEMAP_IN_VENV"] = "1"
    os.execv(str(PY), [str(PY), str(pathlib.Path(__file__).resolve())] + sys.argv[1:])


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def port_free(p):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", p))
            return True
        except OSError:
            return False


def start_broker():
    exe = shutil.which("mosquitto")
    if not exe and shutil.which("apt-get"):
        print("» Installing mosquitto (sudo password may be asked once) ...")
        subprocess.run(["sudo", "apt-get", "install", "-y", "mosquitto"])
        exe = shutil.which("mosquitto")
    if not exe:
        print("! mosquitto not found. Install it (sudo apt install mosquitto) and rerun. "
              "GUI will start, but ESP32 nodes cannot publish without a broker.")
        return None, 1883
    # The apt package auto-starts a loopback-only system broker on 1883; we run our own LAN-visible
    # one on the first free port. ESP32 nodes learn the port through UDP discovery, so it doesn't matter which.
    port = next((p for p in range(1883, 1891) if port_free(p)), None)
    if port is None:
        sys.exit("No free port in 1883-1890 for the MQTT broker.")
    conf = ROOT / "mosquitto" / "generated.conf"
    conf.write_text(f"listener {port} 0.0.0.0\nallow_anonymous true\npersistence false\n")
    return subprocess.Popen([exe, "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), port


def start_hotspot(ssid, password):
    if not shutil.which("nmcli"):
        print("! nmcli not found, skipping hotspot.")
        return False
    out = subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE", "device"], capture_output=True, text=True).stdout
    wifi = [l.split(":")[0] for l in out.splitlines() if l.endswith(":wifi")]
    if not wifi:
        print("! No Wi-Fi interface, skipping hotspot.")
        return False
    print(f"» Creating hotspot '{ssid}' on {wifi[0]} (this takes the laptop off its current Wi-Fi) ...")
    subprocess.run(["nmcli", "connection", "delete", "NoiseMapHotspot"], capture_output=True)
    r = subprocess.run(["nmcli", "device", "wifi", "hotspot", "ifname", wifi[0], "con-name", "NoiseMapHotspot",
                        "ssid", ssid, "password", password])
    if r.returncode != 0:
        print("! Hotspot failed (try running with the right polkit permissions or use your router instead).")
        return False
    # ESP32 is 2.4 GHz only
    subprocess.run(["nmcli", "connection", "modify", "NoiseMapHotspot", "802-11-wireless.band", "bg"])
    subprocess.run(["nmcli", "connection", "up", "NoiseMapHotspot"], capture_output=True)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000, help="GUI/backend port")
    ap.add_argument("--hotspot", action="store_true", help="create a Wi-Fi hotspot for the ESP32 nodes")
    ap.add_argument("--ssid", default="NoiseMap")
    ap.add_argument("--password", default="noisemap123")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    procs, hotspot = [], False
    def cleanup(*_):
        for p in procs:
            if p.poll() is None:
                p.terminate()
        if hotspot:
            subprocess.run(["nmcli", "connection", "down", "NoiseMapHotspot"], capture_output=True)
        sys.exit(0)
    signal.signal(signal.SIGINT, cleanup)
    signal.signal(signal.SIGTERM, cleanup)

    if args.hotspot:
        hotspot = start_hotspot(args.ssid, args.password)
    broker, mqtt_port = start_broker()
    if broker:
        procs.append(broker)
    env = {**os.environ, "NOISEMAP_MQTT_HOST": "127.0.0.1", "NOISEMAP_MQTT_PORT": str(mqtt_port)}
    api = subprocess.Popen([str(PY), "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0",
                            "--port", str(args.port), "--log-level", "warning"], cwd=ROOT / "backend", env=env)
    procs.append(api)

    url = f"http://127.0.0.1:{args.port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/state", timeout=1)
            break
        except Exception:
            if api.poll() is not None:
                sys.exit("Backend failed to start.")
            time.sleep(0.5)

    ip = lan_ip()
    print(f"""
  Noise map is running
    GUI           {url}        (other devices: http://{ip}:{args.port})
    MQTT broker   {ip}:{mqtt_port}
    Node discovery UDP 4210 (ESP32s find the broker by themselves)
    Wi-Fi         {'hotspot ' + args.ssid + ' / ' + args.password if hotspot else 'use your existing network (nodes must be on the same one)'}
  Press Ctrl+C to stop everything.""")
    if shutil.which("ufw"):
        print("  If nodes never show up and ufw is on:  sudo ufw allow 1883:1890/tcp && sudo ufw allow 4210/udp && "
              f"sudo ufw allow {args.port}/tcp")
    if not args.no_browser:
        webbrowser.open(url)
    while all(p.poll() is None for p in procs):
        time.sleep(1)
    print("A component exited, shutting down.")
    cleanup()


if __name__ == "__main__":
    ensure_venv()
    main()
