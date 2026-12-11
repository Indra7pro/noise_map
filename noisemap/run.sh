#!/usr/bin/env bash
# One-click launcher: ./run.sh   (add --hotspot to also create the Wi-Fi network the ESP32s join)
cd "$(dirname "$0")" || exit 1
exec python3 launcher.py "$@"
