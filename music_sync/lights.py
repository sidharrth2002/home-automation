"""Robust WiZ output for beat sync.

- Bulbs are tracked by MAC and (re)discovered on the LAN, so DHCP changes don't break us.
- Beats are sent as fire-and-forget UDP setPilot datagrams (no waiting on replies), at most
  MAX_HZ per bulb, always latest-wins so a slow bulb never builds a backlog.
- A heartbeat marks bulbs unhealthy/healthy and re-resolves their IP when they stop answering.
- The pre-sync state of every bulb is saved to disk, so it can be restored even after a crash.
- The cabinet LED strip (Bluetooth, held by the backlight service) gets one more frame of its own, sent over
  localhost; when the show ends it's handed back to Home Assistant.
- A light switched off by hand mid-show is held: left out of the show and off (also after it), until it's switched
  back on (service.py sees the light.turn_off / turn_on calls).
"""
import asyncio
import json
import logging
import os
import socket
import time
from pathlib import Path

from pywizlight import PilotBuilder, discovery, wizlight

import backlight

from .engine import Beat

log = logging.getLogger("music_sync.lights")

WIZ_PORT = 38899
MAX_HZ = 15
HEARTBEAT_S = 20
BACKLIGHT = "backlight"  # the cabinet strip's key in Lights.held (bulbs are held by MAC)
STATE_FILE = Path(__file__).resolve().parent.parent / ".music_sync_saved_state.json"


def _broadcast_addr() -> str:
    """Best-effort /24 broadcast for the active interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        return ".".join(ip.split(".")[:3] + ["255"])
    except OSError:
        return "255.255.255.255"


async def _ask(ip: str, fn):
    """Run fn on a throwaway wizlight, then close it: each one opens its own socket, and they used to pile up."""
    w = wizlight(ip)
    try:
        return await fn(w)
    finally:
        await w.async_close()


class Bulb:
    def __init__(self, mac: str, ip: str):
        self.mac, self.ip = mac, ip
        self.healthy = True
        self.pending: dict | None = None
        self.last_sent = 0.0
        self.last_params: dict | None = None
        self.saved: dict | None = None


def _similar(a: dict, b: dict | None) -> bool:
    """Close enough that sending would waste one of the bulb's few updates per second."""
    if b is None or ("temp" in a) != ("temp" in b):
        return False
    if a.get("state") is False or b.get("state") is False:  # off (TV mode's side lamps by day)
        return a == b
    if "temp" in a:
        return a == b
    return (abs(a["r"] - b["r"]) + abs(a["g"] - b["g"]) + abs(a["b"] - b["b"]) < 12
            and abs(a["dimming"] - b["dimming"]) < 3)


class _Sink(asyncio.DatagramProtocol):
    """Ignore bulb replies; we only care that sends don't raise."""

    def error_received(self, exc):
        log.debug("udp error: %s", exc)


def restored(want: dict, now: dict) -> bool:
    """Is a lamp back as it was? On/off exactly; brightness within a few steps; colour temperature if it had one."""
    if bool(want.get("on")) != bool(now.get("on")):
        return False
    if not want.get("on"):
        return True
    if want.get("brightness") is not None and abs((now.get("brightness") or 0) - want["brightness"]) > 8:
        return False
    return not want.get("colortemp") or abs((now.get("colortemp") or 0) - want["colortemp"]) <= 100


class Lights:
    def __init__(self, extra_ips: list[str] | None = None):
        self.bulbs: dict[str, Bulb] = {}
        self._extra_ips = extra_ips or [i for i in os.environ.get("WIZ_BULB_IPS", "").split(",") if i]
        # Bulbs that have their own job (e.g. the adaptive desk lamp) and must never join a show.
        self._exclude = {m.strip().lower() for m in os.environ.get("WIZ_EXCLUDE_MACS", "").split(",") if m.strip()}
        self.held: set[str] = set()  # switched off by hand during this show: MACs, or BACKLIGHT
        self._transport: asyncio.DatagramTransport | None = None
        self._tasks: list[asyncio.Task] = []
        self._wake = asyncio.Event()

    # -- lifecycle ---------------------------------------------------------
    async def start(self):
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(_Sink, family=socket.AF_INET, local_addr=("0.0.0.0", 0))
        await self.discover()
        if not self.bulbs:
            self._transport.close()
            raise RuntimeError("No WiZ bulbs found; set WIZ_BULB_IPS or check 'Allow local communication' in the WiZ app")
        await self._save_state()
        self._tasks = [asyncio.create_task(self._sender()), asyncio.create_task(self._heartbeat())]

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.restore()
        backlight.live(None)
        if self._transport:
            self._transport.close()

    # -- discovery ---------------------------------------------------------
    async def discover(self):
        found = {}
        try:
            # Shielded: cancelled mid-wait, find_wizlights never closes its socket on the discovery port, and every
            # later discovery fails with "Address already in use".
            for b in await asyncio.shield(discovery.find_wizlights(wait_time=3, broadcast_address=_broadcast_addr())):
                found[b.mac_address] = b.ip_address
        except Exception as e:
            log.warning("broadcast discovery failed: %s", e)
        for ip in self._extra_ips:
            try:
                found.setdefault(await _ask(ip, lambda w: w.getMac()), ip)
            except Exception as e:
                log.warning("bulb %s unreachable: %s", ip, e)
        for mac, ip in found.items():
            if mac.lower() in self._exclude:
                continue
            if mac in self.bulbs:
                if self.bulbs[mac].ip != ip:
                    log.info("bulb %s moved %s -> %s", mac, self.bulbs[mac].ip, ip)
                self.bulbs[mac].ip = ip
                self.bulbs[mac].healthy = True
            else:
                self.bulbs[mac] = Bulb(mac, ip)
                log.info("found bulb %s at %s", mac, ip)

    # -- output ------------------------------------------------------------
    def show(self, beat: Beat):
        """Same colour on every bulb (used by the classic engine)."""
        frame = {"state": True, "r": beat.rgb[0], "g": beat.rgb[1], "b": beat.rgb[2],
                 "dimming": max(10, round(beat.brightness * 100 / 255))}
        self.render([frame] * (len(self.bulbs) + 1))

    @property
    def ordered(self) -> list[Bulb]:
        """Stable bulb order (by MAC), so show roles don't shuffle between runs."""
        return [self.bulbs[m] for m in sorted(self.bulbs)]

    @property
    def outputs(self) -> int:
        """Frames a show should make: one per bulb, plus the backlight strip."""
        return len(self.bulbs) + 1

    def hold(self, key: str, held: bool):
        """Switched off by hand (held) or back on: a held light gets no frames and stays off, also after the show."""
        if held == (key in self.held):
            return
        if held:
            self.held.add(key)
            if key == BACKLIGHT:
                backlight.live(None)  # back to Home Assistant, which has just switched it off
            elif (bulb := self.bulbs.get(key)) and self._transport:
                bulb.pending = None
                self._send(bulb, {"state": False})  # in case a frame landed after Home Assistant's off
        else:
            self.held.discard(key)
            if bulb := self.bulbs.get(key):
                bulb.last_params = None  # the show's next frame goes out at once
        log.info("%s %s", key, "switched off by hand: out of the show" if held else "back on: in the show again")

    def render(self, frames: list[dict]):
        """Non-blocking: set each bulb's next setPilot params, skipping no-op changes.

        Unchanged bulbs are still re-sent once a second, since UDP gives no delivery guarantee. A frame past the
        bulbs goes to the backlight strip (the backlight service rate-limits it).
        """
        if len(frames) > len(self.bulbs) and BACKLIGHT not in self.held:
            backlight.live(frames[len(self.bulbs)])
        now = time.monotonic()
        for bulb, params in zip(self.ordered, frames):
            if bulb.mac in self.held:
                continue
            if _similar(params, bulb.last_params) and now - bulb.last_sent < 1.0:
                continue
            bulb.pending = params
        self._wake.set()

    async def _sender(self):
        min_gap = 1 / MAX_HZ
        while True:
            await self._wake.wait()
            self._wake.clear()
            now = time.monotonic()
            next_due = None
            for bulb in self.bulbs.values():
                if bulb.pending is None:
                    continue
                wait = bulb.last_sent + min_gap - now
                if wait > 0:
                    next_due = wait if next_due is None else min(next_due, wait)
                    continue
                self._send(bulb, bulb.pending)
                bulb.pending, bulb.last_sent = None, now
            if next_due is not None:
                await asyncio.sleep(next_due)
                self._wake.set()

    def _send(self, bulb: Bulb, params: dict):
        msg = json.dumps({"method": "setPilot", "params": params}).encode()
        try:
            self._transport.sendto(msg, (bulb.ip, WIZ_PORT))
            bulb.last_params = params
        except OSError as e:
            log.warning("send to %s failed: %s", bulb.ip, e)
            bulb.healthy = False

    async def _heartbeat(self):
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            lost = False
            for bulb in self.bulbs.values():
                try:
                    await asyncio.wait_for(_ask(bulb.ip, lambda w: w.updateState()), 2)
                    if not bulb.healthy:
                        log.info("bulb %s is back", bulb.mac)
                    bulb.healthy = True
                except Exception:
                    if bulb.healthy:
                        log.warning("bulb %s at %s stopped responding", bulb.mac, bulb.ip)
                    bulb.healthy, lost = False, True
            if lost:
                await self.discover()

    # -- state save / restore ---------------------------------------------
    async def _save_state(self):
        # A leftover file means a previous run died mid-sync; its snapshot is the real "before".
        if STATE_FILE.exists():
            try:
                old = json.loads(STATE_FILE.read_text())
                for mac, st in old.items():
                    if mac in self.bulbs:
                        self.bulbs[mac].saved = st
                log.info("recovered saved light state from a previous unclean exit")
                return
            except (OSError, ValueError):
                log.warning("ignoring unreadable %s", STATE_FILE)
        snap = {}
        for mac, bulb in self.bulbs.items():
            try:
                st = (await _ask(bulb.ip, lambda w: w.updateState()))[0]
                bulb.saved = {"on": bool(st.get_state()), "brightness": st.get_brightness(),
                              "rgb": st.get_rgb(), "colortemp": st.get_colortemp()}
                snap[mac] = bulb.saved
            except Exception as e:
                log.warning("could not read state of %s: %s", bulb.ip, e)
        STATE_FILE.write_text(json.dumps(snap))

    async def restore(self):
        for bulb in self.bulbs.values():
            st = bulb.saved
            if not st or bulb.mac in self.held:  # switched off by hand: it stays off
                continue
            if not st["on"]:
                put = lambda w: w.turn_off()
            elif st.get("colortemp"):
                put = lambda w: w.turn_on(PilotBuilder(colortemp=st["colortemp"], brightness=st["brightness"]))
            elif st.get("rgb") and any(st["rgb"]):
                put = lambda w: w.turn_on(PilotBuilder(rgb=tuple(st["rgb"]), brightness=st["brightness"]))
            else:
                put = lambda w: w.turn_on(PilotBuilder(brightness=st["brightness"]))
            # put back, then read it back: a dropped command left a lamp on the show's last frame once (15 %, 2700 K
            # instead of 25 %, 2200 K, 2026-11-29); one more try if it didn't take
            for attempt in range(2):
                try:
                    await _ask(bulb.ip, put)
                    await asyncio.sleep(0.4)
                    now = (await _ask(bulb.ip, lambda w: w.updateState()))[0]
                    if restored(st, {"on": bool(now.get_state()), "brightness": now.get_brightness(),
                                     "colortemp": now.get_colortemp()}):
                        break
                    log.warning("%s didn't take its restore%s", bulb.ip, "; again" if attempt == 0 else "")
                except Exception as e:
                    log.warning("could not restore %s: %s", bulb.ip, e)
                    break
        STATE_FILE.unlink(missing_ok=True)
