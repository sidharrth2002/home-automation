"""Spotify's queue for the Hub: reading it, add, skip-to and search, against a fake Spotify.

Run: .venv/bin/python -m tests.test_spotify_queue
"""
import asyncio
from unittest import mock

import spotify_queue.__main__ as sq
from sleep import spotify


class FakeSpotify:
    def __init__(self):
        self.calls = []
        self.up = [{"name": f"Song {i}", "artist": "A", "image": None, "uri": f"spotify:track:{i}"} for i in range(30)]

    def queue(self):
        return {"name": "Now", "artist": "A", "image": None, "uri": "spotify:track:now"}, self.up

    def add_to_queue(self, uri): self.calls.append(("add", uri))
    def next_track(self): self.calls.append(("next",))
    def search(self, q): return [{"name": q, "artist": "B", "image": None, "uri": "spotify:track:s"}]


def run():
    album = {"uri": "spotify:track:1", "name": "Alright", "artists": [{"name": "Gracie Abrams"}, {"name": "X"}],
             "album": {"images": [{"url": "big", "width": 640}, {"url": "small", "width": 64}]}}
    assert spotify.track(album) == {"name": "Alright", "artist": "Gracie Abrams, X", "image": "small", "uri": "spotify:track:1"}
    episode = {"uri": "spotify:episode:1", "name": "Ep", "show": {"name": "Pod", "images": [{"url": "p"}]}}
    assert spotify.track(episode)["artist"] == "Pod" and spotify.track(episode)["image"] == "p"
    assert spotify.track(None) is None and spotify.track({"name": "no uri"}) is None

    reports = []
    sp = FakeSpotify()
    q = sq.Queue(lambda e, s, a: reports.append((e, s, a)), sp=sp)

    async def scenario():
        with mock.patch("asyncio.sleep", new=lambda *_: real_sleep(0)):
            await q.refresh()
            assert reports[-1][0] == sq.QUEUE and reports[-1][1] == "30" and len(reports[-1][2]["queue"]) == sq.SHOWN
            assert q.playing
            await q.refresh()
            assert len(reports) == 1, "an unchanged queue isn't sent again"

            await q.handle({"action": "add", "uri": "spotify:track:9"})
            assert sp.calls == [("add", "spotify:track:9")]
            await q.handle({"action": "add", "uri": "https://evil"})
            assert len(sp.calls) == 1, "only Spotify URIs"

            sp.calls.clear()
            await q.handle({"action": "skip", "index": "2"})
            assert sp.calls == [("next",)] * 3, "the third one up: next three times"
            sp.calls.clear()
            await q.handle({"action": "skip", "index": 500})
            assert len(sp.calls) == sq.MAX_SKIP, "never more than the shown queue"

            await q.handle({"action": "search", "q": "  gracie  "})
            assert reports[-1][0] == sq.SEARCH and reports[-1][1] == "gracie" and reports[-1][2]["results"][0]["name"] == "gracie"
            await q.handle({"action": "clear"})
            assert reports[-1] == (sq.SEARCH, "", {"results": []})

            def broken():
                raise spotify.SpotifyError(401, "no token")
            sp.queue = broken
            await q.refresh()  # logged, nothing reported, no crash
            assert reports[-1][0] == sq.SEARCH
    real_sleep = asyncio.sleep
    asyncio.run(scenario())
    print("spotify queue OK")



def stand_in():
    """With the Mac's music sync away, now-playing comes from Spotify's player, in the Mac's shape; with it there, not."""
    from datetime import datetime, timezone
    import spotify_queue.__main__ as sq
    sent, clock = [], [1000.0]

    class FakeSp:
        p = {"id": "t1", "title": "Sienna", "artist": "The Marías", "art": "https://i/a.jpg", "playing": True,
             "position": 12.0, "duration": 200.0, "device": "TV"}

        def player(self):
            return self.p

    sp = FakeSp()
    n = sq.NowPlaying(lambda e, st, a: sent.append((e, st, a)), sp=sp, palette_of=lambda url: ["#aa3355"], now=lambda: clock[0])

    async def go():
        assert await n.refresh() is True
        e, st, a = sent[-1]
        assert e == sq.NOW and st == "Sienna — The Marías" and a["player_state"] == "playing"
        assert a["entity_picture"] == "https://i/a.jpg" and a["palette"] == ["#aa3355"] and a["media_duration"] == 200.0
        clock[0] += 5
        assert await n.refresh() is False and len(sent) == 1, "nothing new: nothing sent"
        clock[0] += sq.POSITION_EVERY_S
        await n.refresh()
        assert len(sent) == 2, "a playing track's position is refreshed now and then"
        sp.p = {**sp.p, "playing": False}
        assert await n.refresh() is False and sent[-1][2]["player_state"] == "paused", "paused: reported, not a new track"
        sp.p = None
        await n.refresh()
        assert sent[-1][1] == "Nothing playing" and sent[-1][2]["player_state"] == "stopped"
        import urllib.error

        def drop():
            raise urllib.error.URLError("[SSL: UNEXPECTED_EOF_WHILE_READING]")
        sp.player = drop
        assert await n.refresh() is False, "a dropped connection is a missed round, not a dead loop (it was, 2026-12-01)"

    asyncio.run(go())
    fresh = datetime.now(timezone.utc).isoformat()
    mac = lambda state, updated=fresh: {sq.MAC_HEALTH: {"attributes": {"updated": updated, "services": {"music_sync": {"state": state}}}}}
    assert sq.mac_active(mac("running")) and not sq.mac_active(mac("stopped"))
    assert not sq.mac_active(mac("running", "2026-01-01T00:00:00+00:00")), "a Mac that stopped reporting (asleep) is away"
    assert not sq.mac_active({}), "no Mac at all"
    print("now playing stand-in OK")


if __name__ == "__main__":
    run()
    stand_in()
