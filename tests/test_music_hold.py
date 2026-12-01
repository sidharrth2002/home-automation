"""A light switched off by hand mid-show stays off, whatever the mode, until it's switched back on.

Run: .venv/bin/python -m tests.test_music_hold
"""
import asyncio

import backlight
from music_sync import lights as L
from music_sync.service import Controller

TV1, STRIP_MAC = "d8a0aaaaaaaa", "cc40bbbbbbbb"  # made up


class FakeTransport:
    def __init__(self):
        self.sent = []

    def sendto(self, msg, addr):
        self.sent.append((addr[0], msg.decode()))


def frame(r):
    return {"state": True, "r": r, "g": 0, "b": 0, "dimming": 50}


async def scenario():
    live = []
    backlight.live = live.append
    L.backlight = backlight
    lights = L.Lights()
    lights._transport = FakeTransport()
    lights.bulbs = {TV1: L.Bulb(TV1, "10.0.0.1"), STRIP_MAC: L.Bulb(STRIP_MAC, "10.0.0.2")}
    for b in lights.bulbs.values():
        b.saved = {"on": True, "brightness": 100, "rgb": None, "colortemp": 2700}

    ctl = Controller()
    ctl.lights = lights
    ctl.light_keys = {"light.tv_lamp": TV1, "light.tv_strip": STRIP_MAC, "light.tv_backlight": L.BACKLIGHT}
    call = lambda service, ids, domain="light": ctl.on_light_call(
        {"domain": domain, "service": service, "service_data": {"entity_id": ids}})

    lights.render([frame(100), frame(100), frame(100)])
    assert lights.bulbs[STRIP_MAC].pending and live[-1]["r"] == 100, "everything is in the show to begin with"

    call("turn_off", "light.tv_strip")
    strip = lights.bulbs[STRIP_MAC]
    assert STRIP_MAC in lights.held and strip.pending is None
    assert lights._transport.sent[-1] == ("10.0.0.2", '{"method": "setPilot", "params": {"state": false}}'), "off at once"
    lights.render([frame(200), frame(200), frame(200)])
    assert strip.pending is None and lights.bulbs[TV1].pending["r"] == 200, "the show goes on without it"

    call("toggle", ["light.tv_strip"])
    assert STRIP_MAC not in lights.held and strip.last_params is None, "toggled back on: in the show again"
    lights.render([frame(210), frame(210), frame(210)])
    assert strip.pending["r"] == 210

    call("turn_off", "light.tv_backlight")
    assert live[-1] is None, "the cabinet strip goes back to Home Assistant, which switched it off"
    n = len(live)
    lights.render([frame(1), frame(1), frame(1)])
    assert len(live) == n, "and gets no more frames"
    call("turn_on", "light.tv_backlight")
    lights.render([frame(2), frame(2), frame(2)])
    assert live[-1]["r"] == 2

    call("turn_on", "light.tv_lamp", domain="switch")
    call("turn_off", "light.not_in_show")
    assert lights.held == set(), "other domains and other lights change nothing"
    call("turn_off", "all")
    assert lights.held == {TV1, STRIP_MAC, L.BACKLIGHT}

    restored = []

    class Now:  # what a lamp reports back after its restore: as saved (on, 100, 2700 K)
        def get_state(self): return True
        def get_brightness(self): return 100
        def get_colortemp(self): return 2700

    async def fake_ask(ip, fn):
        restored.append(ip)
        return [Now()]
    L._ask = fake_ask
    call("turn_on", "light.tv_lamp")
    await lights.restore()
    assert set(restored) == {"10.0.0.1"}, "after the show, a light switched off by hand stays off"
    assert len(restored) == 2, "the other one: put back, then read back once (it took, so no second try)"

    ctl.lights = None
    call("turn_off", "light.tv_lamp")  # no show running: nothing to do


def run():
    asyncio.run(scenario())
    # after a show, a lamp is checked against what it was: the bug case (left on the show's last frame) is caught
    assert L.restored({"on": True, "brightness": 64, "colortemp": 2200}, {"on": True, "brightness": 66, "colortemp": 2200})
    assert not L.restored({"on": True, "brightness": 64, "colortemp": 2200}, {"on": True, "brightness": 38, "colortemp": 2700})
    assert not L.restored({"on": False}, {"on": True, "brightness": 10}) and L.restored({"on": False}, {"on": False})
    print("music hold ok")


if __name__ == "__main__":
    run()
