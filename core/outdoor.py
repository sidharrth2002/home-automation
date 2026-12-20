"""How light it is outside right now, for the home's own location: sensor.outdoor_light, in lux.

From the sunlight reaching the ground (global horizontal irradiance, W/m²) in the Met Office's UK model (2 km,
every 15 minutes) through Open-Meteo, which has the clouds in it, not just the sun's height. The location is Home
Assistant's home (Settings → System → General), read each time, rounded to about a kilometre; it's never in the repo.
TV mode uses it (music_sync/show.py): the side lamps go off and the strips dim while it's light out.
"""
import json
import logging
import os
import time
import urllib.parse
import urllib.request

from common.env import ha_http

log = logging.getLogger("core.outdoor")
ENTITY = "sensor.outdoor_light"
URL = "https://api.open-meteo.com/v1/forecast"
MODEL = os.environ.get("OUTDOOR_MODEL", "ukmo_seamless")  # the Met Office's; "best_match" outside the UK
LUX_PER_WM2 = 120  # daylight's luminous efficacy: about 110-120 lm per watt of sunlight, overcast or clear
EVERY_S = 600  # the model has a value every 15 minutes
STALE_S = 1800  # no new reading for this long: unavailable (TV mode then falls back to the sun and clouds)


def _get(url: str, headers: dict | None = None) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=15) as r:
        return json.loads(r.read())


def home(get=_get) -> tuple[float, float]:
    c = get(f"{ha_http()}/api/config", {"Authorization": f"Bearer {os.environ.get('TOKEN', '')}"})
    return round(c["latitude"], 2), round(c["longitude"], 2)


def reading(lat: float, lon: float, get=_get) -> dict:
    q = urllib.parse.urlencode({"latitude": lat, "longitude": lon, "models": MODEL,
                                "current": "shortwave_radiation,cloud_cover,is_day"})
    cur = get(f"{URL}?{q}")["current"]
    wm2 = float(cur["shortwave_radiation"])
    return {"lux": round(wm2 * LUX_PER_WM2), "radiation_wm2": wm2, "cloud_cover": cur.get("cloud_cover"),
            "is_day": bool(cur.get("is_day")), "time": cur.get("time")}


class Watch:
    def __init__(self, report, get=_get, clock=time.monotonic):
        self.report, self.get, self.clock = report, get, clock
        self.last_ok: float | None = None
        self.down = False

    def tick(self):
        try:
            r = reading(*home(self.get), get=self.get)
        except Exception as e:  # offline, Open-Meteo down, Home Assistant restarting
            log.warning("no outdoor light reading (%s)", e)
            if not self.down and (self.last_ok is None or self.clock() - self.last_ok >= STALE_S):
                self.report(ENTITY, "unavailable", {"friendly_name": "Outdoor light", "icon": "mdi:weather-sunny"})
                self.down = True
            return
        self.last_ok, self.down = self.clock(), False
        self.report(ENTITY, r["lux"], {
            "friendly_name": "Outdoor light", "unit_of_measurement": "lx", "device_class": "illuminance",
            "state_class": "measurement", "icon": "mdi:weather-sunny" if r["lux"] >= 1000 else "mdi:weather-sunset",
            "radiation_wm2": r["radiation_wm2"], "cloud_cover": r["cloud_cover"], "model_time": r["time"],
            "source": "Met Office UK model via Open-Meteo"})

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("outdoor light failed")
            time.sleep(EVERY_S)
