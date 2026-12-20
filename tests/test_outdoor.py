"""core/outdoor.py: the light outside, from the model for Home Assistant's home location (canned answers)."""
from core import outdoor


def test_outdoor():
    asked, reported, clock = [], [], [0.0]

    def get(url, headers=None):
        asked.append(url)
        if url.endswith("/api/config"):
            return {"latitude": 51.123456, "longitude": -0.123456}
        if get.down:
            raise OSError("offline")
        return {"current": {"time": "2026-12-20T14:15", "shortwave_radiation": 23.0, "cloud_cover": 100, "is_day": 1}}
    get.down = False

    w = outdoor.Watch(lambda e, s, a: reported.append((e, s, a)), get=get, clock=lambda: clock[0])
    w.tick()
    assert "latitude=51.12&longitude=-0.12" in asked[-1] and "ukmo_seamless" in asked[-1]  # ~1 km, the UK model
    e, s, a = reported[-1]
    assert e == "sensor.outdoor_light" and s == 2760 and a["unit_of_measurement"] == "lx" and a["radiation_wm2"] == 23

    # offline: the last reading stands for half an hour, then unavailable, once
    get.down, n = True, len(reported)
    clock[0] = 600
    w.tick()
    assert len(reported) == n
    clock[0] = 1900
    w.tick(), w.tick()
    assert len(reported) == n + 1 and reported[-1][1] == "unavailable"
    get.down = False
    w.tick()
    assert reported[-1][1] == 2760
    print("outdoor OK")


if __name__ == "__main__":
    test_outdoor()
