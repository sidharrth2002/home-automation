"""Fall asleep to music: a Spotify playlist on the TV, the room winding down, the music fading out, then off.

Home Assistant's `home_sleep` event drives it (script.sleep_timer_start / _cancel / _extend, which the Hub, the TV
app and the phone call):

- start {playlist, name, minutes}: the TV on if it's off; the playlist on the TV through Spotify Connect; the Sleep
  lights (music sync off, a warm glow stepping down to dark); and the TV's own sleep timer set a couple of minutes
  later than ours over adb, so the TV still turns itself off if this machine or Spotify isn't there at the end
- the last FADE_S: the TV's Spotify volume eases down to nothing (no sudden silence to wake you)
- the end: music paused, the volume put back for next time, the TV and the lights off
- cancel: the timer stops, the music carries on at its volume; extend {minutes}: more time (the fade restarts)
- turned down by hand while it runs: that volume stays (the fade goes on down from it, never back up), and it's
  the level put back at the end

It reports sensor.sleep_timer (on/off; ends_at, minutes, playlist, image) and sensor.spotify_playlists (your
playlists for the pickers; checked every minute, so one added in Spotify shows within a minute) through core. A
running timer survives a restart of this service (data/sleep.json).
Run by ./home up.
"""
import asyncio
import json
import logging
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import telemetry

import websockets

from core import client as core
from common.env import load_env
from common.ha import HA

from . import spotify

log = logging.getLogger("sleep")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "sleep.json"
EVENT = "home_sleep"
TIMER = "sensor.sleep_timer"
PLAYLISTS = "sensor.spotify_playlists"
TV = "media_player.smart_tv_pro"
ROOM_LIGHTS = ["light.wiz_rgbw_tunable_624d4e", "light.wiz_rgbw_tunable_4b472c", "light.tv_strip", "light.tv_backlight", "light.desk_lamp"]
FADE_S = 600  # the music fades out over the last 10 minutes
TICK_S = 15
TV_BACKUP_MIN = 2  # the TV's own timer runs this much longer than ours
PLAYLISTS_EVERY_S = 1800  # a full re-read at least this often
PLAYLISTS_CHECK_S = 60  # one request: has the list changed? (Spotify can't tell us; a new one shows within a minute)
DEVICE_WAIT_S = 60
TV_WAKE_S = 15  # seconds for the TV to report "on" before "on" is sent again


def fade_volume(start: int, remaining_s: float) -> int:
    """The volume with `remaining_s` to go: full until the fade, then down in a straight line to 0."""
    if remaining_s >= FADE_S:
        return start
    return max(0, round(start * max(0.0, remaining_s) / FADE_S))


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Sleeper:
    """The running timer (or none). The outside world comes in as callables, so tests can fake it."""

    def __init__(self, ha_service, tv_state, adb_timer, report, now=time.time, sp=spotify, open_spotify=None):
        self.ha_service, self.tv_state, self.adb_timer, self.report, self.now, self.sp = \
            ha_service, tv_state, adb_timer, report, now, sp
        self.open_spotify = open_spotify or (lambda: asyncio.sleep(0))  # the Spotify app on the TV, over adb
        self.t: dict | None = None  # {ends, minutes, uri, name, image, device, volume, applied}

    # ── what the UIs see ──
    def publish(self, error: str | None = None):
        t = self.t
        attrs = {"friendly_name": "Sleep timer", "icon": "mdi:bed-clock"}
        if t:
            attrs.update(ends_at=iso(t["ends"]), minutes=t["minutes"], playlist=t["name"], image=t.get("image"),
                         uri=t["uri"], starting=not t.get("device"))
        if error:
            attrs["error"] = error
        self.report(TIMER, "on" if t else "off", attrs)

    def save(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        if self.t:
            STATE.write_text(json.dumps(self.t))
        else:
            STATE.unlink(missing_ok=True)

    def resume(self):
        """After a restart: carry on with a timer that hasn't run out."""
        try:
            t = json.loads(STATE.read_text())
        except (OSError, ValueError):
            return
        if t.get("ends", 0) > self.now():
            self.t = t
            log.info("resuming the sleep timer: %d min left", (t["ends"] - self.now()) // 60)
        else:
            STATE.unlink(missing_ok=True)

    # ── commands ──
    async def start(self, uri: str, name: str, minutes: int, playlists: list[dict]):
        minutes = max(5, min(180, int(minutes)))
        if self.t:  # a new start replaces the running one (its volume first)
            await self._restore_volume()
        image = next((p.get("image") for p in playlists if p["uri"] == uri), None)
        name = name or next((p["name"] for p in playlists if p["uri"] == uri), "Spotify")
        # "on" before the TV wakes, so the TV's bias lighting stays out of the way
        t = self.t = {"ends": self.now() + minutes * 60, "minutes": minutes, "uri": uri, "name": name, "image": image,
                      "device": None, "volume": None, "applied": None}
        self.publish()  # "starting" until the TV shows up in Spotify (up to a minute): the UIs say so
        await self._wake_tv()
        # Spotify only lists the TV while its app is up: open it, rather than hope it's already there
        await self.open_spotify()
        device = await self._wait_for_tv()
        if self.t is not t:  # cancelled, or another start, while the TV was waking: that one is in charge now
            return log.info("sleep timer: a start was superseded while waiting for the TV")
        if not device:
            self.t = None
            self.save()
            self.publish("The TV didn't show up in Spotify. Is the TV on, and Spotify signed in on it?")
            return
        t["device"], t["volume"] = device["id"], device.get("volume_percent") or 30
        await self._spotify(self.sp.play, uri)
        if self.t is not t:
            return
        await self.ha_service("script", "turn_on", "script.sleep_lights")
        await self._tv_backup(minutes)
        self.save()
        self.publish()
        log.info("sleep timer: %s for %d min", name, minutes)

    async def cancel(self):
        if not self.t:
            return self.publish()
        await self._restore_volume()
        await self.adb_timer(-1)
        await self.ha_service("script", "turn_off", "script.sleep_lights")  # stop the wind-down; the music carries on
        self.t = None
        self.save()
        self.publish()
        log.info("sleep timer cancelled")

    async def extend(self, minutes: int):
        if not self.t:
            return self.publish()
        self.t["ends"] = max(self.t["ends"], self.now()) + max(1, int(minutes)) * 60
        self.t["minutes"] += int(minutes)
        await self._restore_volume()  # the fade starts again from the top
        self.t.pop("fade_from", None)
        await self._tv_backup((self.t["ends"] - self.now()) / 60)
        self.save()
        self.publish()

    async def tick(self):
        """Every TICK_S: fade, or finish."""
        if not self.t or not self.t.get("device"):
            return
        left = self.t["ends"] - self.now()
        if left <= 0:
            return await self.finish()
        if await self._turned_down(left):
            return
        want = self._want(left)
        applied = self.t.get("applied")
        if want != (applied if applied is not None else self.t["volume"]) and \
                (applied is None or abs(want - applied) >= 2 or want == 0):
            await self._spotify(self.sp.volume, want)
            self.t["applied"] = want
            self.save()

    def _want(self, left: float) -> int:
        """The volume now: the fade, or, once it was turned down by hand mid-fade, down in a line from there."""
        if self.t.get("fade_from"):
            v0, left0 = self.t["fade_from"]
            return max(0, round(v0 * max(0.0, left) / left0)) if left0 > 0 else 0
        return fade_volume(self.t["volume"], left)

    async def _turned_down(self, left: float) -> bool:
        """Turned down by hand (the remote, a phone, the Hub)? Then that's the volume: never back up again. The fade
        carries on down from it, and it's the level put back at the end. Only lower counts: Spotify can report a
        moment late, and a stale higher reading right after a fade step mustn't undo the fade."""
        t = self.t
        try:
            device = await asyncio.to_thread(self.sp.tv_device)
        except (spotify.SpotifyError, OSError):
            return False
        now = (device or {}).get("volume_percent")
        expected = t["applied"] if t.get("applied") is not None else t["volume"]
        if now is None or (device or {}).get("id") != t["device"] or now > expected - 3:
            return False
        log.info("sleep timer: turned down by hand (%d -> %d); keeping it", expected, now)
        t["volume"], t["applied"] = now, now
        if left < FADE_S:
            t["fade_from"] = [now, left]
        self.save()
        return True

    async def finish(self):
        t = self.t
        log.info("sleep timer done: pausing and turning everything off")
        try:
            await self._spotify(self.sp.pause)
            await asyncio.sleep(1)
            await self._spotify(self.sp.volume, t["volume"])  # back to normal for next time
        except OSError as e:
            log.warning("couldn't pause or reset Spotify: %s", e)
        await self.ha_service("media_player", "turn_off", TV)
        await self.ha_service("script", "turn_off", "script.sleep_lights")  # a timer shorter than the wind-down
        await self.ha_service("light", "turn_off", ROOM_LIGHTS)
        await asyncio.sleep(10)  # "on" until the TV is off, so its bias lighting doesn't put the lights back on
        self.t = None
        self.save()
        self.publish()

    # ── helpers ──
    async def _wake_tv(self):
        """On, and checked: the TV sometimes ignores the first "on" from standby, so one more after a pause."""
        for attempt in range(2):
            if (await self.tv_state()) == "on":
                return
            await self.ha_service("media_player", "turn_on", TV)
            for _ in range(TV_WAKE_S):
                await asyncio.sleep(1)
                if (await self.tv_state()) == "on":
                    return
            log.warning("the TV didn't come on (try %d)", attempt + 1)

    async def _spotify(self, fn, *args):
        """A Spotify call on the TV's device. The TV drops out of Spotify's device list when it dozes or the app is in
        the background, and can come back under a new id: on "Device not found", look it up again and retry once."""
        try:
            return await asyncio.to_thread(fn, self.t["device"], *args)
        except spotify.SpotifyError as e:
            if e.status != 404:
                raise
            device = await asyncio.to_thread(self.sp.tv_device)
            if not device:
                await self.open_spotify()  # it went to the background: bring it back
                await asyncio.sleep(5)
                device = await asyncio.to_thread(self.sp.tv_device)
            if not device:
                raise
            self.t["device"] = device["id"]
            return await asyncio.to_thread(fn, device["id"], *args)

    async def _wait_for_tv(self):
        deadline = self.now() + DEVICE_WAIT_S
        while True:
            try:
                device = await asyncio.to_thread(self.sp.tv_device)
                if device:
                    return device
            except OSError as e:
                log.debug("Spotify devices: %s", e)
            if self.now() >= deadline:
                return None
            await asyncio.sleep(3)

    async def _restore_volume(self):
        t = self.t
        if t and t.get("device") and t.get("applied") is not None and t["applied"] != t["volume"]:
            try:
                await self._spotify(self.sp.volume, t["volume"])
            except OSError as e:
                log.warning("couldn't put the volume back: %s", e)
        if t:
            t["applied"] = None

    async def _tv_backup(self, minutes_left: float):
        await self.adb_timer(int(minutes_left + 0.999) + TV_BACKUP_MIN)


# ── the TV's own timer, over adb (as the Home Button watchdog reaches the TV) ──
def tv_timer_value(minutes: int) -> int:
    """What tcl_app_power_off_time_delay takes: MILLISECONDS (the TV's own "10 min" writes 600000), -1 cancels.
    A bare minute count reads as a few ms and the TV switches off at once."""
    return -1 if minutes < 0 else minutes * 60_000


async def set_tv_timer(minutes: int):
    """The TCL TV's sleep timer: global tcl_app_power_off_time_delay (see tv_timer_value); -1 cancels it. Its own
    service (com.tcl.shutdowndialog) watches the setting and starts the countdown at once."""
    from home_button.__main__ import serial, shell

    def go():
        s = serial()
        if not s:
            return log.warning("TV not reachable over adb: no backup sleep timer on the TV")
        shell(s, "settings", "put", "global", "tcl_app_power_off_time_delay", str(tv_timer_value(minutes)))
    try:
        await asyncio.to_thread(go)
    except OSError as e:
        log.warning("couldn't set the TV's sleep timer: %s", e)


async def open_spotify_on_tv():
    """The Spotify app in front on the TV (over adb, as the TV's timer is set), so Spotify Connect lists the TV."""
    from home_button.__main__ import serial, shell

    def go():
        s = serial()
        if not s:
            return log.warning("TV not reachable over adb: can't open Spotify on it")
        shell(s, "monkey", "-p", "com.spotify.tv.android", "-c", "android.intent.category.LEANBACK_LAUNCHER", "1")
    try:
        await asyncio.to_thread(go)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("couldn't open Spotify on the TV: %s", e)


async def refresh_playlists(cache: list):
    try:
        found = await asyncio.to_thread(spotify.playlists)
    except OSError as e:
        return log.warning("couldn't read the Spotify playlists: %s", e)
    cache[:] = found
    try:
        await asyncio.to_thread(core.report, PLAYLISTS, len(found),
                                {"friendly_name": "Spotify playlists", "icon": "mdi:playlist-music", "playlists": found})
    except OSError as e:
        log.warning("couldn't report the playlists: %s", e)


async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("sleep")
    token = os.environ["TOKEN"]
    playlists: list[dict] = []
    ha_ref: dict = {}

    async def ha_service(domain, service, entity_id):
        if ha_ref.get("ha"):
            await ha_ref["ha"].service(domain, service, entity_id)

    async def tv_state():
        try:
            for s in await ha_ref["ha"].call(type="get_states"):
                if s["entity_id"] == TV:
                    return s["state"]
        except (KeyError, RuntimeError, asyncio.TimeoutError):
            pass
        return None

    await asyncio.to_thread(core.ready, 120)  # started alongside the core

    def report_now(entity, state, attrs):
        try:
            core.report(entity, state, attrs)
        except OSError as e:
            log.warning("couldn't report %s: %s", entity, e)

    def report(entity, state, attrs):  # from async code: off the event loop, never blocking it
        asyncio.get_running_loop().run_in_executor(None, report_now, entity, state, attrs)
    sleeper = Sleeper(ha_service, tv_state, set_tv_timer, report, open_spotify=open_spotify_on_tv)
    sleeper.resume()

    async def background():
        last = checked = 0.0
        seen = None
        while True:
            if time.time() - checked > PLAYLISTS_CHECK_S:
                checked = time.time()
                try:
                    now = await asyncio.to_thread(spotify.playlists_fingerprint)
                except Exception as e:  # anything: this loop also runs the sleep timer, so it must never die here
                    now = None
                    log.debug("couldn't check the Spotify playlists: %s", e)
                if (now is not None and now != seen) or time.time() - last > PLAYLISTS_EVERY_S:
                    await refresh_playlists(playlists)
                    last, seen = time.time(), now if now is not None else seen
            try:
                await sleeper.tick()
            except Exception:
                log.exception("sleep timer tick failed")
            await asyncio.sleep(TICK_S)

    async def handle(data: dict):
        action = data.get("action")
        try:
            if action == "start" and data.get("playlist"):
                if not playlists:
                    await refresh_playlists(playlists)
                await sleeper.start(data["playlist"], data.get("name") or "", int(data.get("minutes") or 45), playlists)
            elif action == "cancel":
                await sleeper.cancel()
            elif action == "extend":
                await sleeper.extend(int(data.get("minutes") or 15))
        except spotify.SpotifyError as e:
            log.warning("sleep timer: %s", e)
            sleeper.t = None
            sleeper.save()
            sleeper.publish("Spotify wouldn't start it" + (" (Premium needed)" if e.status == 403 else f": {e}"))

    asyncio.create_task(background())
    backoff = 1
    while True:
        try:
            ha = await HA.connect(token)
            ha_ref["ha"] = ha
            pump = asyncio.create_task(_listen(ha, handle))
            await ha.call(type="subscribe_events", event_type=EVENT)
            sleeper.publish()
            log.info("listening for %s", EVENT)
            backoff = 1
            await pump
        except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
            log.warning("Home Assistant connection lost (%s); retrying in %ds", e, backoff)
        ha_ref.pop("ha", None)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


async def _listen(ha: HA, handle):
    async for event in ha.events():
        if event.get("event_type") == EVENT:
            asyncio.create_task(handle(event.get("data") or {}))  # never block the pump: handlers call HA themselves


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["login"]:  # once: this service's own Spotify sign-in (see sleep/spotify.py)
        load_env()
        spotify.login()
    else:
        asyncio.run(main())
