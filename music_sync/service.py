"""Bridges Home Assistant UI controls to the music-sync pipeline.

Creates helpers in HA (a toggle, mode and colour-source dropdowns, sensitivity and latency sliders) and
tempo / now-playing sensors, then watches the helpers over the websocket API. Turning the toggle on starts audio capture + bulb
output; turning it off (or 30s of silence) stops it and restores the bulbs.

On the microphone, a paused TV (its Cast device, TV_CAST, says "paused") feeds the show silence and holds the mic
gain, so the lights settle instead of the gain lifting room noise up to look like music.
"""
import asyncio
import json
import logging
import os
import signal
import time
from pathlib import Path

import telemetry
from common.env import load_env
from common.mac import mac_running
from common.ha import HA
from core import client as core

import numpy as np
import websockets

from . import capture
from .analysis import HOP, Analyzer
from .engine import BeatEngine
from .lights import BACKLIGHT, Lights
from .nowplaying import NowPlaying
from .show import Show, daylight

log = logging.getLogger("music_sync")

SWITCH = "input_boolean.music_sync"
STRIP = "light.tv_backlight"  # the cabinet strip (the backlight service's template light)
MODE = "input_select.music_sync_mode"
SENSITIVITY = "input_number.music_sync_sensitivity"
LATENCY = "input_number.music_sync_latency"
COLOURS = "input_select.music_sync_colours"
TEMPO_SENSOR = "sensor.music_sync_tempo"
NOW_PLAYING_SENSOR = "sensor.music_sync_now_playing"
COMMAND_EVENT = "music_sync_command"  # fired by the play/pause/skip scripts: {"command": "play_pause"|"next"|"previous"}
TV = os.environ.get("TV_ENTITY", "media_player.smart_tv_pro")
SUN = "sun.sun"  # elevation and cloud cover set how bright TV mode's glow is
WEATHER = os.environ.get("WEATHER_ENTITY", "weather.forecast_home")
OUTDOOR = "sensor.outdoor_light"  # lux outside, from the core (core/outdoor.py); preferred over sun + clouds
# TV mode: the lights that are strips (dim by day); every other bulb in the show is a side lamp (off by day)
TV_STRIPS = [e.strip() for e in os.environ.get("TV_STRIPS", "light.tv_strip").split(",") if e.strip()]
WATCHED = (SWITCH, MODE, SENSITIVITY, LATENCY, COLOURS, TV, SUN, WEATHER, OUTDOOR)
MODES = ("auto", "calm", "party", "tv", "classic")
ALBUM_ART, MUSIC_KEY = "Album art", "Music key"
# TV apps that play music rather than video: TV mode gives these a real (auto) show instead of bias lighting.
TV_MUSIC_APPS = ("com.spotify.tv.android", "com.google.android.youtube.tvmusic", "com.apple.android.music",
                 "com.amazon.music.tv", "deezer.android.tv", "com.aspiro.tidal", "com.soundcloud.android")
SILENCE_RMS = 0.005
SILENCE_STOP_S = 30
TV_FALLBACK_S = 3  # Mac silent this long while the TV is on -> listen to the room instead
MAC_TAKEOVER_S = 1.5  # Mac sound sustained this long while on the mic -> back to Mac audio


class Controller:
    def __init__(self):
        self.mode = "auto"
        self.sensitivity = 1.35
        self.latency_ms = 60.0
        self.colours = MUSIC_KEY  # by default the show follows the music itself; album art is opt-in
        self.tv_app: str | None = None  # foreground app while the TV is on, else None
        self.cast = os.environ.get("TV_CAST", "")  # the TV's Cast device; Spotify on the TV plays through it
        self.cast_state = ""
        self.sun_elevation: float | None = None
        self.clouds: float | None = None
        self.outdoor_lux: float | None = None  # None: unavailable, use the sun and clouds
        self.mac_heard_at = 0.0
        self.now_playing = NowPlaying()
        self.session: asyncio.Task | None = None
        self.ha: HA | None = None
        self.lights: Lights | None = None  # the running show's lights
        self.light_keys: dict[str, str] = {}  # light entity -> its key in Lights.held (a WiZ MAC, or the strip)
        self.token = ""
        self._bg: set[asyncio.Task] = set()

    async def ensure_helpers(self):
        states = {s["entity_id"]: s for s in await self.ha.call(type="get_states")}
        if SWITCH not in states:
            await self.ha.call(type="input_boolean/create", name="Music Sync", icon="mdi:music")
        if MODE not in states:
            await self.ha.call(type="input_select/create", name="Music Sync Mode", icon="mdi:tune",
                               options=list(MODES), initial="auto")
        elif states[MODE]["attributes"].get("options") != list(MODES):
            await self.ha.call(type="input_select/update", input_select_id=MODE.split(".")[1],
                               name="Music Sync Mode", icon="mdi:tune", options=list(MODES))
        if SENSITIVITY not in states:
            await self.ha.call(type="input_number/create", name="Music Sync Sensitivity", icon="mdi:sine-wave",
                               min=1.0, max=2.5, step=0.05, mode="slider", initial=1.35)
        if LATENCY not in states:
            await self.ha.call(type="input_number/create", name="Music Sync Latency", icon="mdi:timer-sync",
                               min=-200, max=300, step=10, mode="slider", unit_of_measurement="ms", initial=60)
        if COLOURS not in states:
            await self.ha.call(type="input_select/create", name="Music Sync Colours", icon="mdi:palette",
                               options=[ALBUM_ART, MUSIC_KEY], initial=MUSIC_KEY)
        # Home Assistant's WiZ lights are known by MAC, as the show knows its bulbs
        self.light_keys = {e["entity_id"]: e["unique_id"].lower() for e in await self.ha.call(type="config/entity_registry/list")
                           if e.get("platform") == "wiz" and e["entity_id"].startswith("light.")}
        self.light_keys[STRIP] = BACKLIGHT
        states = {s["entity_id"]: s for s in await self.ha.call(type="get_states")}
        for eid in (*WATCHED, self.cast):
            if eid in states:
                self.apply(eid, states[eid]["state"], states[eid]["attributes"])
        self.publish_status()
        if capture.HAS_SYSTEM_AUDIO:
            self.publish_now_playing(self.now_playing)

    @property
    def tv_on(self):
        return self.tv_app is not None

    @property
    def tv_paused(self):
        return self.cast_state == "paused"

    @property
    def show_mode(self):
        """TV mode follows the TV: bias lighting for video, a proper show when a music app is up."""
        if self.mode == "tv" and self.tv_app in TV_MUSIC_APPS:
            return "auto"
        return self.mode

    def want_mic(self):
        """Listen to the room for TV mode, or when the TV is on (and the Mac is silent; see run_session).

        The Mac's Spotify state can't decide this: it reports "playing" while remote-controlling the TV.
        """
        return self.mode == "tv" or self.tv_on

    async def _watch_mac(self):
        """While listening to the room, keep an ear on the Mac so a Mac session can take back over."""
        source = capture.hops(HOP)
        loud = 0  # consecutive hops with sound; a notification blip shouldn't steal the session
        try:
            async for samples in source:
                loud = loud + 1 if float(np.sqrt(np.mean(samples ** 2))) >= SILENCE_RMS else 0
                if loud * HOP / capture.SAMPLE_RATE >= MAC_TAKEOVER_S:
                    self.mac_heard_at = time.monotonic()
        finally:
            await source.aclose()

    def apply(self, entity_id, state, attrs=None):
        if entity_id == self.cast and entity_id:
            self.cast_state = state
        elif entity_id == SUN:
            self.sun_elevation = (attrs or {}).get("elevation")
        elif entity_id == WEATHER:
            self.clouds = (attrs or {}).get("cloud_coverage")
        elif entity_id == OUTDOOR:
            try:
                self.outdoor_lux = float(state)
            except (TypeError, ValueError):
                self.outdoor_lux = None
        elif entity_id == TV:
            self.tv_app = ((attrs or {}).get("app_id") or "") if state not in ("off", "unavailable", "unknown") else None
        elif entity_id == MODE and state in MODES:
            self.mode = state
        elif entity_id == COLOURS and state in (ALBUM_ART, MUSIC_KEY):
            self.colours = state
        elif entity_id in (SENSITIVITY, LATENCY):
            try:
                value = float(state)
            except ValueError:
                return
            if entity_id == SENSITIVITY:
                self.sensitivity = value
            else:
                self.latency_ms = value
        elif entity_id == SWITCH:
            running = self.session is not None and not self.session.done()
            if state == "on" and not running:
                self.session = asyncio.create_task(self.run_session())
            elif state == "off" and running:
                self.session.cancel()

    def on_light_call(self, data: dict):
        """A light switched off by hand mid-show (Hub, TV app, phone, Claude...) leaves the show and stays off,
        whatever the mode; switched back on, the mode has it again. Seen as the service call, not the light's state,
        which the show itself keeps changing."""
        if data.get("domain") != "light" or self.lights is None:
            return
        service = data.get("service")
        ids = (data.get("service_data") or {}).get("entity_id") or []
        ids = [i.strip() for i in ids.split(",")] if isinstance(ids, str) else ids
        if "all" in ids:
            ids = list(self.light_keys)
        for eid in ids:
            key = self.light_keys.get(eid)
            if key is None:
                continue
            if service == "turn_off" or (service == "toggle" and key not in self.lights.held):
                self.lights.hold(key, True)
            elif service in ("turn_on", "toggle"):
                self.lights.hold(key, False)

    async def run_session(self):
        if not capture.HAS_SYSTEM_AUDIO and self.ha:  # the server: the Mac's music sync, when it runs, has the show
            try:
                if mac_running({s["entity_id"]: s for s in await self.ha.call(type="get_states")}, "music_sync"):
                    return log.info("the Mac's music sync is running: leaving the show to it")
            except (RuntimeError, asyncio.TimeoutError, websockets.WebSocketException):
                pass
        lights = Lights()
        try:
            await lights.start()
            self.lights = lights
            analyzer, show = Analyzer(), Show(lights.outputs)
            strips = {self.light_keys.get(e) for e in TV_STRIPS}
            show.tv_lamps = {i for i, b in enumerate(lights.ordered) if b.mac not in strips}  # the cabinet strip,
            # the last output, is never a lamp
            classic, classic_buf = BeatEngine(), []
            last_status = time.monotonic()
            log.info("music sync started with %d bulbs", len(lights.bulbs))
            done = False
            # TV mode listens to the room (whatever the TV plays, from any app). Other modes tap the Mac, but
            # fall back to the room when the Mac is silent and the TV is on (e.g. Spotify on the TV).
            # The server has no sound of its own: always the room (the TV's mic).
            use_mic = self.mode == "tv" or not capture.HAS_SYSTEM_AUDIO
            while not done:
                source = capture.room_hops(HOP, hold=lambda: self.tv_paused) if use_mic else capture.hops(HOP)
                log.info("listening to %s", "the room" if use_mic else "system audio")
                last_sound = time.monotonic()
                watcher = (asyncio.create_task(self._watch_mac())
                           if use_mic and self.mode != "tv" and capture.HAS_SYSTEM_AUDIO else None)
                try:
                    async for samples in source:
                        now = time.monotonic()
                        mac_live = watcher is not None and now - self.mac_heard_at < 0.5
                        if use_mic and capture.HAS_SYSTEM_AUDIO and (not self.want_mic() or mac_live):
                            use_mic = False  # TV off, or the Mac started making sound
                            break
                        if not use_mic and self.mode == "tv":  # (only ever on the Mac)
                            use_mic = True
                            break
                        if use_mic and self.tv_paused:
                            samples = np.zeros_like(samples)  # paused: let the lights settle, not chase room noise
                        if self._step(samples, now, analyzer, show, classic, classic_buf, lights) >= SILENCE_RMS:
                            last_sound = now
                        elif not use_mic and self.tv_on and now - last_sound > TV_FALLBACK_S:
                            use_mic = True
                            break
                        elif not use_mic and now - last_sound > SILENCE_STOP_S:
                            # Rooms are never silent, so only Mac-audio sessions time out.
                            log.info("no audio for %ds, stopping", SILENCE_STOP_S)
                            done = True
                        if now - last_status > 2:
                            last_status = now
                            self.publish_status(analyzer.tempo)
                        if done:
                            break
                    else:
                        done = True  # the capture source ended
                finally:
                    if watcher:
                        watcher.cancel()
                        await asyncio.gather(watcher, return_exceptions=True)
                    await source.aclose()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("music sync failed")
        finally:
            self.lights = None
            await asyncio.shield(lights.stop())
            log.info("music sync stopped, lights restored")
            self.publish_status()
            if self.ha:
                try:
                    await self.ha.service("input_boolean", "turn_off", SWITCH)
                    # the show talked to the bulbs directly: have Home Assistant read them again, or the Hub can
                    # keep showing the last frame instead of the restored lamps
                    wiz = [e for e, k in self.light_keys.items() if k != BACKLIGHT]
                    if wiz:
                        await self.ha.service("homeassistant", "update_entity", wiz)
                except Exception:
                    pass

    def _step(self, samples, now, analyzer, show, classic, classic_buf, lights):
        """Analyse one hop and drive the bulbs. Returns the hop's RMS."""
        show.mode, show.latency_ms = self.show_mode, self.latency_ms
        show.daylight = daylight(self.sun_elevation, self.clouds, self.outdoor_lux)
        # Album colours only while Spotify is actually what's playing; otherwise follow the music's key.
        use_art = self.colours == ALBUM_ART and self.now_playing.state == "playing"
        show.palette = self.now_playing.palette if use_art else []
        analyzer.sensitivity = self.sensitivity
        analyzer.hue_tau = show.profile["hue_tau"]
        frame = analyzer.process(samples, now)
        if self.mode == "classic":
            # The original wiz_spotify algorithm, fed ~140 ms windows like it was designed for.
            classic_buf.append(samples)
            if len(classic_buf) >= 6:
                classic.sensitivity = self.sensitivity
                beat, _ = classic.process(np.concatenate(classic_buf), capture.SAMPLE_RATE, now * 1000)
                classic_buf.clear()
                if beat:
                    lights.show(beat)
        else:
            lights.render(show.update(frame, analyzer.tempo, now))
        return frame.rms

    async def command(self, name):
        """Transport controls: the Mac's Spotify if it's open, otherwise whatever the TV is playing."""
        if name not in ("play_pause", "next", "previous"):
            return
        try:
            if self.now_playing.state in ("playing", "paused") and await self.now_playing.command(name):
                if await self.now_playing.poll():
                    self.publish_now_playing(self.now_playing)
            elif self.tv_on and self.ha:
                service = {"play_pause": "media_play_pause", "next": "media_next_track",
                           "previous": "media_previous_track"}[name]
                await self.ha.service("media_player", service, TV)
        except Exception:
            log.exception("command %s failed", name)

    def publish_status(self, tempo=None):
        """Mirror the detected tempo into HA as a sensor (REST, since the websocket API can't set states)."""
        locked = bool(tempo and tempo.locked)
        body = {"state": round(tempo.bpm) if locked else "unknown",
                "attributes": {"friendly_name": "Music Sync Tempo", "unit_of_measurement": "BPM",
                               "icon": "mdi:metronome", "locked": locked,
                               "confidence": round(tempo.confidence, 2) if tempo else 0.0}}
        self._background(asyncio.to_thread(self._post_state, TEMPO_SENSOR, body))

    def publish_now_playing(self, np_: NowPlaying):
        attrs = {"friendly_name": "Now Playing", "icon": "mdi:spotify", "player_state": np_.state,
                 "palette": [s.hex for s in np_.palette], "media_position": round(np_.position, 1),
                 "media_duration": round(np_.duration, 1), "media_position_updated_at": np_.position_at}
        if np_.art_url:
            attrs["entity_picture"] = np_.art_url
        self._background(asyncio.to_thread(self._post_state, NOW_PLAYING_SENSOR,
                                           {"state": np_.label[:255], "attributes": attrs}))

    def _background(self, coro):
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _post_state(self, entity_id, body):
        try:  # through the core, which mirrors it into Home Assistant
            core.report(entity_id, body["state"], body["attributes"], timeout=3)
        except OSError as e:
            log.debug("could not publish %s: %s", entity_id, e)

    async def run(self, token):
        self.token = token
        # what the Mac's Spotify app is playing (osascript): only on the Mac. On the server, spotify_queue reports
        # now-playing from Spotify's API, and two writers would fight over the sensor
        if capture.HAS_SYSTEM_AUDIO:
            self._background(self.now_playing.run(self.publish_now_playing))
        backoff = 1
        while True:
            try:
                self.ha = await HA.connect(token)
                pump = asyncio.create_task(self._pump())
                await self.ha.call(type="subscribe_events", event_type="state_changed")
                await self.ha.call(type="subscribe_events", event_type=COMMAND_EVENT)
                await self.ha.call(type="subscribe_events", event_type="call_service")  # lights switched by hand
                await self.ensure_helpers()
                log.info("connected to Home Assistant")
                backoff = 1
                await pump
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
                log.warning("Home Assistant connection lost (%s); retrying in %ds", e, backoff)
            except Exception:
                log.exception("controller error; reconnecting in %ds", backoff)
            self.ha = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def _pump(self):
        async for event in self.ha.events():
            data = event["data"]
            if event["event_type"] == COMMAND_EVENT:
                self._background(self.command(data.get("command")))
                continue
            if event["event_type"] == "call_service":
                self.on_light_call(data)
                continue
            eid = data.get("entity_id")
            if (eid in WATCHED or (eid and eid == self.cast)) and data.get("new_state"):
                self.apply(eid, data["new_state"]["state"], data["new_state"].get("attributes"))


async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("music_sync")
    token = os.environ.get("TOKEN")
    if not token:
        raise SystemExit("TOKEN missing from .env")
    ctl = Controller()
    loop = asyncio.get_running_loop()
    main_task = asyncio.current_task()

    def shutdown():
        if ctl.session and not ctl.session.done():
            ctl.session.cancel()
        main_task.cancel()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, shutdown)
    try:
        await ctl.run(token)
    except asyncio.CancelledError:
        if ctl.session:
            await asyncio.gather(ctl.session, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
