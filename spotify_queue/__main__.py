"""Spotify's queue for the Hub and the TV app: what's up next, jump to a track in it, search and add a song.

It reports sensor.spotify_queue (state: how many are up next; now, queue: name, artist, image, uri) through core,
fresh within a moment of a track change (a trigger on the now-playing sensor) and every POLL_S anyway, and
sensor.spotify_search (state: the query; results) after a search. Home Assistant's `home_spotify` event drives the
rest (script.spotify_queue, with an action):

- add {uri}: onto the end of your queue (before the rest of the playlist)
- skip {index}: jump to that track in Up next (Spotify has no "play this one", so: next, that many times)
- search {q}: the top tracks, into sensor.spotify_search; clear: empty it again

Spotify's API can't remove or reorder queued tracks, so neither can this. It uses the sleep timer's Spotify
sign-in (sleep/spotify.py). Run by ./home up.

It also stands in for the Mac's music sync when that isn't running (the Mac off, asleep or not pointed here):
sensor.music_sync_now_playing (the Hub's music card, the TV app, album colours) from Spotify's player, whatever
device is playing, and the Hub's play/pause/next/previous (`music_sync_command`). While the Mac's music sync is
running and reporting (sensor.system_health_mac), it leaves both to it: it reads the Mac's own Spotify app.
"""
import asyncio
import logging
import os
import time
import urllib.request

import telemetry

import websockets

from core import client as core
from common.env import load_env
from common.ha import HA
from common.mac import MAC_HEALTH, mac_running
from sleep import spotify

log = logging.getLogger("spotify_queue")
EVENT = "home_spotify"
QUEUE = "sensor.spotify_queue"
SEARCH = "sensor.spotify_search"
NOW = "sensor.music_sync_now_playing"
POLL_S = 20
IDLE_POLL_S = 120  # nothing playing: look less often
SHOWN = 20  # Spotify sends about this many anyway
MAX_SKIP = 20
COMMAND = "music_sync_command"  # the Hub's transport buttons (script.music_command)
NOW_POLL_S, NOW_IDLE_S = 5, 10  # standing in for the Mac: how often to ask Spotify what's playing
POSITION_EVERY_S = 30  # a playing track's position is resent this often (UIs interpolate in between)


class NowPlaying:
    """sensor.music_sync_now_playing from Spotify's player, in the same shape the Mac's music sync sends it."""

    def __init__(self, report, sp=spotify, palette_of=None, now=time.time):
        self.report, self.sp, self.now = report, sp, now
        self.palette_of = palette_of or _palette
        self.last: tuple | None = None  # (track, state) as last reported
        self.sent_at = 0.0
        self._palettes: dict[str, list[str]] = {}

    async def refresh(self) -> bool:
        """Read and report; True when the track changed (the queue should be read again)."""
        try:
            p = await asyncio.to_thread(self.sp.player)
        except OSError as e:  # Spotify's errors, and the network's (a dropped TLS connection killed this loop once)
            log.warning("couldn't read Spotify's player: %s", e)
            return False
        state = "playing" if p and p["playing"] else "paused" if p else "stopped"
        key = (p and p["id"], state)
        changed = key != self.last
        new_track = key[0] != (self.last[0] if self.last else None)
        if not changed and not (state == "playing" and self.now() - self.sent_at >= POSITION_EVERY_S):
            return False
        attrs = {"friendly_name": "Now Playing", "icon": "mdi:spotify", "player_state": state, "palette": [],
                 "media_position": round(p["position"], 1) if p else 0, "media_duration": round(p["duration"], 1) if p else 0,
                 "media_position_updated_at": self.now(), "source": "spotify"}
        if p and p.get("art"):
            attrs["entity_picture"] = p["art"]
            if p["art"] not in self._palettes:
                self._palettes[p["art"]] = await asyncio.to_thread(self.palette_of, p["art"])
                if len(self._palettes) > 64:
                    self._palettes.pop(next(iter(self._palettes)))
            attrs["palette"] = self._palettes[p["art"]]
        label = f"{p['title']} — {p['artist']}" if p else "Nothing playing"
        self.report(NOW, label[:255], attrs)
        self.last, self.sent_at = key, self.now()
        return new_track and p is not None


def _palette(url: str) -> list[str]:
    """The album's colours, as music sync makes them (music_sync/palette.py), for the Hub's and TV's glow."""
    from music_sync import palette  # numpy and Pillow: only when there's art to read
    try:
        return [s.hex for s in palette.extract(urllib.request.urlopen(url, timeout=5).read())]
    except Exception as e:
        log.warning("couldn't read the album art: %s", e)
        return []


def mac_active(states: dict) -> bool:
    """The Mac's music sync is running and reporting: it owns now-playing and the transport buttons."""
    return mac_running(states, "music_sync")


class Queue:
    """The queue as last read, and the actions on it. Spotify and the reporting come in as arguments, for tests."""

    def __init__(self, report, sp=spotify):
        self.report, self.sp = report, sp
        self.last = None  # what was reported, so an unchanged queue isn't sent again
        self.playing = False

    async def refresh(self):
        try:
            now, up = await asyncio.to_thread(self.sp.queue)
        except spotify.SpotifyError as e:
            return log.warning("couldn't read the Spotify queue: %s", e)
        self.playing = now is not None
        attrs = {"now": now, "queue": up[:SHOWN]}
        if attrs != self.last:
            self.last = attrs
            self.report(QUEUE, str(len(up)), attrs)

    async def handle(self, data: dict):
        action = data.get("action")
        try:
            if action == "add" and str(data.get("uri", "")).startswith("spotify:"):
                await asyncio.to_thread(self.sp.add_to_queue, data["uri"])
            elif action == "skip":
                for _ in range(min(int(data.get("index") or 0), MAX_SKIP - 1) + 1):
                    await asyncio.to_thread(self.sp.next_track)
                    await asyncio.sleep(0.25)  # one at a time, or Spotify drops some
            elif action == "search" and str(data.get("q", "")).strip():
                q = str(data["q"]).strip()[:100]
                self.report(SEARCH, q[:250], {"results": await asyncio.to_thread(self.sp.search, q)})
                return
            elif action == "clear":
                self.report(SEARCH, "", {"results": []})
                return
            else:
                return
        except spotify.SpotifyError as e:
            log.warning("spotify queue %s: %s", action, e)
            return
        await asyncio.sleep(0.8)  # Spotify's queue catches up a moment after a change
        await self.refresh()


async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("spotify_queue")
    token = os.environ["TOKEN"]
    await asyncio.to_thread(core.ready, 120)  # started alongside the core

    def report_now(entity, state, attrs):
        try:
            core.report(entity, state, attrs)
        except OSError as e:
            log.warning("couldn't report %s: %s", entity, e)

    def report(entity, state, attrs):  # from async code: off the event loop, never blocking it
        asyncio.get_running_loop().run_in_executor(None, report_now, entity, state, attrs)
    q = Queue(report)
    np_ = NowPlaying(report)
    wake = asyncio.Event()
    ha_ref: dict = {}

    async def stand_in() -> bool:
        """Is the Mac's music sync away? (Read from Home Assistant; unsure means stay out of its way.)"""
        ha = ha_ref.get("ha")
        if not ha:
            return False
        try:
            return not mac_active({s["entity_id"]: s for s in await ha.call(type="get_states")})
        except (RuntimeError, asyncio.TimeoutError, websockets.WebSocketException):
            return False

    async def now_playing():
        while True:
            try:
                if await stand_in() and await np_.refresh():
                    await asyncio.sleep(1)
                    wake.set()  # a new track: the queue too
            except Exception:  # whatever it is, the next round tries again: this loop must never die
                log.exception("now playing: a round failed")
            await asyncio.sleep(NOW_POLL_S if np_.last and np_.last[1] == "playing" else NOW_IDLE_S)

    async def poll():
        while True:
            await q.refresh()
            wake.clear()
            try:
                await asyncio.wait_for(wake.wait(), POLL_S if q.playing else IDLE_POLL_S)
            except asyncio.TimeoutError:
                pass

    async def listen(ha: HA):
        async for event in ha.events():
            if event.get("event_type") == EVENT:
                asyncio.create_task(q.handle(event.get("data") or {}))
            elif event.get("event_type") == COMMAND:  # play/pause/skip, when the Mac isn't there to do it
                asyncio.create_task(transport((event.get("data") or {}).get("command")))
            elif "variables" in event:  # the track changed: read the queue again in a moment
                await asyncio.sleep(1)
                wake.set()

    async def transport(command):
        if command in ("play_pause", "next", "previous") and await stand_in():
            try:
                await asyncio.to_thread(spotify.transport, command)
                await asyncio.sleep(0.8)
                np_.last = None  # report the new state now
                await np_.refresh()
                wake.set()
            except spotify.SpotifyError as e:
                log.warning("couldn't %s: %s", command, e)

    asyncio.create_task(poll())
    asyncio.create_task(now_playing())
    backoff = 1
    while True:
        try:
            ha = await HA.connect(token)
            ha_ref["ha"] = ha
            pump = asyncio.create_task(listen(ha))
            await ha.call(type="subscribe_events", event_type=EVENT)
            await ha.call(type="subscribe_events", event_type=COMMAND)
            await ha.call(type="subscribe_trigger", trigger={"platform": "state", "entity_id": NOW})
            log.info("listening for %s", EVENT)
            backoff = 1
            await pump
        except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
            log.warning("Home Assistant connection lost (%s); retrying in %ds", e, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    asyncio.run(main())
