"""The music sleep timer: start, the fade, extend, cancel and the end, against fake Spotify, HA and adb.

Run: .venv/bin/python -m tests.test_sleep
"""
import asyncio
import tempfile
from pathlib import Path
from unittest import mock

import sleep.__main__ as sl


class FakeSpotify:
    def __init__(self, tv=True):
        self.calls, self.tv = [], tv

    vol = 40  # what the TV's Spotify volume reads: the timer's own changes, or a hand on the remote

    def tv_device(self):
        return {"id": "tv1", "name": "Living room TV", "type": "TV", "volume_percent": self.vol} if self.tv else None

    def play(self, d, uri): self.calls.append(("play", d, uri))
    def pause(self, d): self.calls.append(("pause", d))
    def volume(self, d, v):
        self.calls.append(("volume", d, v))
        self.vol = v


def run():
    assert sl.fade_volume(40, 3600) == 40 and sl.fade_volume(40, sl.FADE_S) == 40
    assert sl.fade_volume(40, sl.FADE_S / 2) == 20 and sl.fade_volume(40, 0) == 0 and sl.fade_volume(40, -5) == 0
    # the TV's setting is in ms: 32 (minutes) written as-is switched the TV off at once
    assert sl.tv_timer_value(10) == 600_000 and sl.tv_timer_value(32) == 1_920_000 and sl.tv_timer_value(-1) == -1

    with tempfile.TemporaryDirectory() as d:
        sl.STATE = Path(d) / "sleep.json"
        clock = [1000.0]
        ha, adb, reports = [], [], []
        sp = FakeSpotify()

        async def ha_service(domain, service, entity):
            ha.append((domain, service, entity))

        async def tv_off():
            return "off"

        async def adb_timer(m):
            adb.append(m)

        s = sl.Sleeper(ha_service, tv_off, adb_timer, lambda e, st, a: reports.append((e, st, a)),
                       now=lambda: clock[0], sp=sp)
        playlists = [{"name": "Night", "uri": "spotify:playlist:1", "image": "https://i/1.jpg"}]

        real_sleep = asyncio.sleep

        async def scenario():
            with mock.patch("asyncio.sleep", new=lambda *_: real_sleep(0)):
                await s.start("spotify:playlist:1", "", 30, playlists)
                assert reports[0][1] == "on", "on before the TV wakes (the bias lighting reads it)"
                assert ("media_player", "turn_on", sl.TV) in ha, "the TV is woken"
                assert ("play", "tv1", "spotify:playlist:1") in sp.calls
                assert ("script", "turn_on", "script.sleep_lights") in ha
                assert adb[-1] == 32, "the TV's own timer as a backup, a little later"
                assert reports[-1][2]["playlist"] == "Night" and reports[-1][2]["image"] == "https://i/1.jpg"
                assert sl.STATE.exists(), "survives a restart"

                clock[0] += 10 * 60  # 20 min left: no fade yet
                await s.tick()
                assert not [c for c in sp.calls if c[0] == "volume"]
                clock[0] += 15 * 60  # 5 min left: halfway down
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 20)
                clock[0] += 10  # tiny steps aren't sent
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 20)

                await s.extend(15)
                assert sp.calls[-1] == ("volume", "tv1", 40), "more time: the volume back up, the fade later"
                assert adb[-1] == 22 and s.t["minutes"] == 45

                clock[0] += 30 * 60  # past the end
                await s.tick()
                assert ("pause", "tv1") in sp.calls and sp.calls[-1] == ("volume", "tv1", 40), "paused, volume reset"
                assert ("media_player", "turn_off", sl.TV) in ha and ("light", "turn_off", sl.ROOM_LIGHTS) in ha
                assert s.t is None and reports[-1][1] == "off" and not sl.STATE.exists()

                # turned down by hand mid-fade: it stays down, and the fade goes on down from there
                sp.vol = 40
                await s.start("spotify:playlist:1", "Night", 30, playlists)
                clock[0] += 22 * 60  # 8 min left: the fade has it at 32
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 32)
                sp.vol = 12  # a hand on the remote
                clock[0] += 15
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 32), "the timer doesn't touch it on the step that notices"
                for _ in range(8):  # the next two minutes: never back above 12, on down from it
                    clock[0] += 15
                    await s.tick()
                    assert sp.vol <= 12, sp.vol
                assert sp.vol < 12, "and still fading"
                clock[0] += 10 * 60
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 12), "the end puts back the level chosen by hand"

                # turned down before the fade: the fade starts from that, not the old level
                sp.vol = 40
                await s.start("spotify:playlist:1", "Night", 30, playlists)
                clock[0] += 5 * 60
                sp.vol = 25
                await s.tick()
                clock[0] += 20 * 60  # 5 min left: halfway down from 25, not from 40
                await s.tick()
                assert sp.calls[-1] == ("volume", "tv1", 12), sp.calls[-1]
                sp.vol = 30  # a stale, higher reading right after a fade step is ignored
                clock[0] += 60
                await s.tick()
                assert sp.calls[-1][2] < 12
                await s.cancel()

                # cancel: the music carries on; the TV's backup timer is cleared
                sp.vol = 40
                await s.start("spotify:playlist:1", "Night", 45, playlists)
                ha.clear()
                await s.cancel()
                assert adb[-1] == -1 and s.t is None and reports[-1][1] == "off"
                assert ("script", "turn_off", "script.sleep_lights") in ha, "the lights stop winding down"
                assert sp.calls[-1][0] == "play", "cancel doesn't pause the music"

                # the TV never appears in Spotify: a clear message, nothing left running
                s.sp = FakeSpotify(tv=False)
                with mock.patch.object(sl, "DEVICE_WAIT_S", 0):
                    await s.start("spotify:playlist:1", "Night", 30, playlists)
                assert s.t is None and reports[-1][1] == "off" and "didn't show up" in reports[-1][2]["error"]

                # a restart mid-timer resumes it
                s.sp = sp
                await s.start("spotify:playlist:1", "Night", 30, playlists)
                again = sl.Sleeper(ha_service, tv_off, adb_timer, lambda *a: None, now=lambda: clock[0], sp=sp)
                again.resume()
                assert again.t and again.t["uri"] == "spotify:playlist:1"
        asyncio.run(scenario())

    assert sl.spotify.cover([{"url": "big", "width": 640}, {"url": "mid", "width": 300}, {"url": "tiny", "width": 60}]) == "mid"
    assert sl.spotify.cover([{"url": "mosaic", "width": None}]) == "mosaic" and sl.spotify.cover([]) is None
    print("sleep timer OK")



def race():
    """Tonight's crash: Cancel (or Start again) pressed while a start was still waiting for the TV to show up."""
    with tempfile.TemporaryDirectory() as d:
        sl.STATE = Path(d) / "sleep.json"
        clock, reports = [1000.0], []
        sp = FakeSpotify(tv=False)  # the TV hasn't appeared in Spotify yet

        async def ha_service(*a):
            pass

        async def tv_on():
            return "on"

        async def adb_timer(m):
            pass

        s = sl.Sleeper(ha_service, tv_on, adb_timer, lambda e, st, a: reports.append((e, st, a)), now=lambda: clock[0], sp=sp)
        playlists = [{"name": "Night", "uri": "spotify:playlist:1", "image": None}]

        async def scenario():
            first = asyncio.create_task(s.start("spotify:playlist:1", "", 30, playlists))
            await asyncio.sleep(0.05)
            assert reports[-1][1] == "on" and reports[-1][2]["starting"] is True, "the UIs can say 'starting on the TV'"
            await s.cancel()  # pressed while it waits
            sp.tv = True
            await asyncio.wait_for(first, 10)  # used to raise TypeError ('NoneType' object does not support item assignment)
            assert s.t is None and ("play", "tv1", "spotify:playlist:1") not in sp.calls, "a cancelled start stays cancelled"

            sp.tv = False
            older = asyncio.create_task(s.start("spotify:playlist:1", "", 30, playlists))
            await asyncio.sleep(0.05)
            sp.tv = True
            await s.start("spotify:playlist:1", "", 45, playlists)  # Start pressed again: this one wins
            await asyncio.wait_for(older, 10)
            assert s.t["minutes"] == 45 and sp.calls.count(("play", "tv1", "spotify:playlist:1")) == 1
            assert reports[-1][2]["starting"] is False

        sl.DEVICE_WAIT_S = 30
        asyncio.run(scenario())
    print("sleep timer race OK")



def flaky_tv():
    """The TV ignores the first "on", Spotify is opened on it, and its device drops out mid-fade under a new id."""
    from unittest import mock
    import sleep.spotify as real
    with tempfile.TemporaryDirectory() as d:
        sl.STATE = Path(d) / "sleep.json"
        clock, ons, opened = [1000.0], [], []

        class Sp(FakeSpotify):
            dev = "tv1"
            def tv_device(self):
                return {"id": self.dev, "name": "TV", "type": "TV", "volume_percent": 40}
            def volume(self, d, v):
                if d != self.dev:
                    raise real.SpotifyError(404, "Device not found")
                self.calls.append(("volume", d, v))

        sp = Sp()
        state = {"tv": "off"}

        async def ha_service(domain, service, entity):
            if service == "turn_on" and entity == sl.TV:
                ons.append(1)
                if len(ons) == 2:  # the second "on" works
                    state["tv"] = "on"

        async def tv_state():
            return state["tv"]

        async def open_spotify():
            opened.append(1)

        async def adb_timer(m):
            pass

        s = sl.Sleeper(ha_service, tv_state, adb_timer, lambda *a: None, now=lambda: clock[0], sp=sp, open_spotify=open_spotify)
        real_sleep = asyncio.sleep

        async def go():
            with mock.patch("asyncio.sleep", new=lambda *_: real_sleep(0)):
                await s.start("spotify:playlist:1", "Night", 30, [])
                assert len(ons) == 2 and state["tv"] == "on", "a second 'on' when the first was ignored"
                assert opened, "Spotify opened on the TV"
                sp.dev = "tv2"  # the TV came back in Spotify under a new id
                clock[0] = s.t["ends"] - sl.FADE_S / 2
                await s.tick()
                assert s.t["device"] == "tv2" and sp.calls[-1][0] == "volume", "the fade follows the TV to its new id"

        asyncio.run(go())
    print("sleep timer flaky TV OK")



def test_playlists_fingerprint():
    """The minute check: a playlist added to the library (top of the first page) or changed changes the fingerprint."""
    from sleep import spotify
    pages = [{"total": 2, "items": [{"id": "a", "snapshot_id": "1"}, {"id": "b", "snapshot_id": "1"}]},
             {"total": 2, "items": [{"id": "a", "snapshot_id": "1"}, {"id": "b", "snapshot_id": "1"}]},
             {"total": 3, "items": [{"id": "c", "snapshot_id": "1"}, {"id": "a", "snapshot_id": "1"}, {"id": "b", "snapshot_id": "1"}]},
             {"total": 3, "items": [{"id": "c", "snapshot_id": "2"}, {"id": "a", "snapshot_id": "1"}, None]}]
    real = spotify.call
    spotify.call = lambda *a, **k: pages.pop(0)
    try:
        f = [spotify.playlists_fingerprint() for _ in range(4)]
    finally:
        spotify.call = real
    assert f[0] == f[1] and f[1] != f[2] and f[2] != f[3], f
    print("playlists fingerprint OK")



def test_non_json_reply():
    """Spotify's player commands can succeed with a body that isn't JSON: that's a success, not a crash at the end."""
    import io
    import urllib.request
    from sleep import spotify

    class Reply(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    real_open, real_token = urllib.request.urlopen, spotify.token
    spotify.token = lambda: "t"
    try:
        for body, want in ((b"abc123", None), (b"", None), (b"  ", None), (b'{"a": 1}', {"a": 1})):
            urllib.request.urlopen = lambda *a, body=body, **k: Reply(body)
            assert spotify.call("PUT", "/me/player/pause") == want, body
    finally:
        urllib.request.urlopen, spotify.token = real_open, real_token
    print("non-JSON reply OK")

if __name__ == "__main__":
    run()
    race()
    flaky_tv()
    test_playlists_fingerprint()
    test_non_json_reply()
