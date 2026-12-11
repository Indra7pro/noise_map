"""Virtual INMP441 sensor physics: free-field inverse-square, 33 dBA self-noise, 120 dB overload."""
import math, random

SELF_NOISE_DB = 33.0
OVERLOAD_DB = 120.0


def sensor_level(x, y, sources, indoor):
    power = 10 ** (SELF_NOISE_DB / 10)
    for s in sources:
        d = max(math.hypot(x - s["x"], y - s["y"]), 1.0)          # source dB is defined at 1 m
        power += 10 ** ((s["db"] - 20 * math.log10(d)) / 10)
        if indoor:                                                  # crude diffuse/reverberant floor
            power += 10 ** ((s["db"] - 14) / 10)
    level = 10 * math.log10(power) + random.gauss(0, 0.6)
    return min(level, OVERLOAD_DB)


def reading(level):
    peak = min(level + abs(random.gauss(3, 1)), OVERLOAD_DB)
    return round(level, 1), round(level - 120.0, 1), round(peak, 1)
