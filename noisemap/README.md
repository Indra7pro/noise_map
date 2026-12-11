# Noise map (Linux, one click)

    ./run.sh                 # everything: venv, deps, MQTT broker, backend, GUI, browser
    ./run.sh --hotspot       # also creates Wi-Fi "NoiseMap" / "noisemap123" for the ESP32s (NetworkManager)

First run needs internet (pip, and `apt install mosquitto` if missing). Python 3.9+.

## ESP32 nodes
Flash `firmware/noise_node/noise_node.ino` on every node (same sketch). Edit only the Wi-Fi list at the top.
Each node names itself from its MAC (e.g. S3A7F), finds the Wi-Fi, finds the broker via UDP broadcast
(port 4210), and shows up in the GUI by itself. Drag it to its real position on the map.

MQTT contract (unchanged): `noisemap/{project}/sensor/{id}/spl`  `{"sensor_id","spl_db","dbfs","peak_db"}`
plus retained `.../status` = online/offline (last-will).

## Test without hardware
`python simulator/sim_node.py --id S9 --base 60` (inside .venv) or switch the GUI to "Simulator".

## Firewall
If nodes don't appear and ufw is on:
`sudo ufw allow 1883:1890/tcp && sudo ufw allow 4210/udp && sudo ufw allow 8000/tcp`
