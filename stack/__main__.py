"""Supervises the Mac-side services next to the Home Assistant container (started by `./home up`).

Runs each service as a child process, restarts it with backoff if it dies, and on SIGTERM/SIGINT stops them all
(SIGTERM first, so music sync restores the bulbs, then SIGKILL after a grace period) before exiting.

It also reports on them: every minute, and whenever a service changes state, it publishes `sensor.system_health`
(each service's state, uptime and restarts, plus the host's load and free disk) for the Hub's health card.
"""
import asyncio
import json
import logging
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import telemetry
from common.env import load_env, ha_http

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"  # each service's output, <name>.log (git-ignored); ./home logs <name>
PY = sys.executable
GRACE_S = 10
HEALTH_SENSOR = "sensor.system_health"  # the server's (or the only machine's); a Mac that only adds its own services
HEALTH_SENSOR_MAC = "sensor.system_health_mac"  # (HOME_ONLY, server/use-server) reports here, so they don't overwrite each other
HEARTBEAT_S = 60

log = logging.getLogger("home")




def services():
    """name -> argv. Presence only runs once it knows which phone to look for."""
    out = {"music_sync": [PY, "-m", "music_sync"], "widget": [PY, "-m", "widget", "--watch"],
           "announce": [PY, "-m", "announce"]}
    if os.environ.get("CORE_TOKEN"):  # the central state service (core/); the investments service writes to it
        out = {"core": [PY, "-m", "core", "serve"], "tasks": [PY, "-m", "core.worker"], **out,
               # the home-state MCP over HTTP, next to the core it fronts (MCP_BIND: 127.0.0.1 unless the server's .env opens it)
               "home_mcp": [PY, "-m", "home_mcp", "--http"]}
    if os.environ.get("PRESENCE_PHONE_MAC"):
        out["presence"] = [PY, "-m", "presence"]
    from investments.__main__ import any_configured  # Keychain lookup; only run once credentials are stored
    if any_configured():
        out["investments"] = [PY, "-m", "investments", "--watch"]
    if os.environ.get("BACKLIGHT_NAME"):  # the Bluetooth strip behind the cabinet
        out["backlight"] = [PY, "-m", "backlight"]
    if os.environ.get("TV_HOST"):  # puts the TV app's Home button service back when the TV drops it
        out["home_button"] = [PY, "-m", "home_button"]
        out["sleep"] = [PY, "-m", "sleep"]  # the music sleep timer (Spotify on the TV, the TV's own timer over adb)
    out["spotify_queue"] = [PY, "-m", "spotify_queue"]  # the Hub's Up next (Spotify's queue; search and add)
    out["hostwatch"] = [PY, "-m", "hostwatch"]  # the Hub's Server tab: this machine's logs and vitals, while watched
    out["readlater"] = [PY, "-m", "readlater"]  # articles shared from the phone, to read or hear on the TV (Piper)
    if shutil.which("rclone") and "[onedrive]" in rclone_config():  # photos, once OneDrive is signed in
        out["photos"] = [PY, "-m", "photos", "--watch"]
    return pick(out)


def pick(out: dict) -> dict:
    """Two machines can share the work: the always-on server runs most services (HOME_SKIP=music_sync,announce in
    its .env), and the Mac only the ones that need a Mac (HOME_ONLY=music_sync,announce). Unset: everything here."""
    names = lambda k: {n.strip() for n in os.environ.get(k, "").split(",") if n.strip()}
    only, skip = names("HOME_ONLY"), names("HOME_SKIP")
    return {k: v for k, v in out.items() if (not only or k in only) and k not in skip}


def rclone_config() -> str:
    try:
        return subprocess.run(["rclone", "config", "show"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


class Child:
    def __init__(self, name, argv):
        self.name, self.argv = name, argv
        self.proc: asyncio.subprocess.Process | None = None
        self.state = "starting"  # starting | running | restarting | stopped
        self.started_at: float | None = None
        self.restarts = 0
        self.last_exit: int | None = None

    async def run(self, stopping: asyncio.Event, changed: asyncio.Event):
        backoff = 1
        while not stopping.is_set():
            started = time.monotonic()
            LOGS.mkdir(exist_ok=True)
            with open(LOGS / f"{self.name}.log", "ab") as out:
                self.proc = await asyncio.create_subprocess_exec(*self.argv, cwd=ROOT, stdout=out, stderr=out)
            self.state, self.started_at = "running", time.time()
            changed.set()
            log.info("%s started (pid %d)", self.name, self.proc.pid)
            code = await self.proc.wait()
            self.last_exit = code
            if stopping.is_set():
                break
            self.state = "restarting"
            self.restarts += 1
            changed.set()
            backoff = 1 if time.monotonic() - started > 60 else min(backoff * 2, 60)
            log.warning("%s exited (%s); restarting in %ds", self.name, code, backoff)
            try:
                await asyncio.wait_for(stopping.wait(), backoff)
            except asyncio.TimeoutError:
                pass
        self.state = "stopped"

    async def stop(self):
        if not self.proc or self.proc.returncode is not None:
            return
        self.proc.terminate()
        try:
            await asyncio.wait_for(self.proc.wait(), GRACE_S)
        except asyncio.TimeoutError:
            log.warning("%s ignored SIGTERM; killing", self.name)
            self.proc.kill()
            await self.proc.wait()
        log.info("%s stopped", self.name)


# ── health reporting ─────────────────────────────────────────────
def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def snapshot(children, started_at, *, stopped=False):
    """(state, attributes) for sensor.system_health. Timestamps are UTC so any browser reads them correctly."""
    services = {c.name: {"state": "stopped" if stopped else c.state,
                         "pid": c.proc.pid if c.proc and c.proc.returncode is None else None,
                         "since": iso(c.started_at) if c.started_at else None,
                         "restarts": c.restarts, "last_exit": c.last_exit} for c in children}
    try:
        disk = shutil.disk_usage(ROOT)
        host = {"disk_free_pct": round(disk.free / disk.total * 100, 1)}
    except OSError:
        host = {}
    try:
        host["load1"] = round(os.getloadavg()[0], 2)
    except OSError:
        pass
    host.update(cores=os.cpu_count(), platform=platform.system(), **vitals())
    state = "stopped" if stopped else ("ok" if all(c.state == "running" for c in children) else "degraded")
    return state, {"friendly_name": "System health", "icon": "mdi:heart-pulse", "updated": iso(time.time()),
                   "supervisor_since": iso(started_at), "services": services, "host": host}


def vitals() -> dict:
    """Linux: the processor's temperature, free memory and whether the cabinet strip's Bluetooth link is up, for the
    alerts (homeassistant/automations/home_alerts.json). Empty elsewhere."""
    out = {}
    for hw in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (hw / "name").read_text().strip() in ("k10temp", "coretemp", "zenpower"):
                out["temp_c"] = round(int((hw / "temp1_input").read_text()) / 1000)
                break
        except (OSError, ValueError):
            pass
    try:
        mem = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        total, avail = (int(mem[k].split()[0]) for k in ("MemTotal", "MemAvailable"))
        out["mem_free_pct"] = round(avail / total * 100, 1)
    except (OSError, KeyError, ValueError):
        pass
    # the TV's debug connection (the Home button watchdog and the sleep timer's backup use it): Android switches it off
    # whenever the TV's Wi-Fi drops, and only the TV's own settings turn it back on, so say when it's gone
    tv, adb = os.environ.get("TV_HOST"), shutil.which("adb")
    if tv and adb and platform.system() == "Linux":
        try:
            said = subprocess.run([adb, "connect", tv], capture_output=True, text=True, timeout=8).stdout
            out["tv_adb"] = "connected" in said  # "connected to" or "already connected to"
        except (OSError, subprocess.SubprocessError):
            out["tv_adb"] = False
    prefix = os.environ.get("BACKLIGHT_NAME")
    if prefix and shutil.which("bluetoothctl"):
        try:
            linked = subprocess.run(["bluetoothctl", "devices", "Connected"], capture_output=True, text=True, timeout=5).stdout
            out["strip_connected"] = any(l.split(" ", 2)[-1].startswith(prefix) for l in linked.splitlines())
        except (OSError, subprocess.SubprocessError):
            pass
    return out


def post(state, attrs):
    token = os.environ.get("TOKEN")
    if not token:
        return
    sensor = HEALTH_SENSOR_MAC if os.environ.get("HOME_ONLY") else HEALTH_SENSOR
    if sensor == HEALTH_SENSOR_MAC:
        attrs = {**attrs, "friendly_name": "System health (Mac)"}
    req = urllib.request.Request(f"{ha_http()}/api/states/{sensor}",
                                 method="POST", data=json.dumps({"state": state, "attributes": attrs}).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5).close()
    except OSError as e:  # Home Assistant restarting or down: the next heartbeat will get through
        log.debug("health not published: %s", e)


async def report(children, started_at, changed: asyncio.Event):
    while True:
        changed.clear()  # before the snapshot: a change that lands while it's being sent must trigger another report
        await asyncio.to_thread(post, *snapshot(children, started_at))
        try:
            await asyncio.wait_for(changed.wait(), HEARTBEAT_S)
            await asyncio.sleep(1)  # let a burst of restarts settle into one update
        except asyncio.TimeoutError:
            pass


async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("supervisor")
    stopping, changed = asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        loop.add_signal_handler(sig, stopping.set)

    started_at = time.time()
    children = [Child(name, argv) for name, argv in services().items()]
    telemetry.gauge("home.service.up", lambda: [(int(c.state == "running"), {"service": c.name}) for c in children],
                    "1 while the service is running")
    telemetry.gauge("home.service.restarts", lambda: [(c.restarts, {"service": c.name}) for c in children],
                    "restarts since the supervisor started")
    tasks = [asyncio.create_task(c.run(stopping, changed)) for c in children]
    reporter = asyncio.create_task(report(children, started_at, changed))
    log.info("supervising %s", ", ".join(c.name for c in children))
    await stopping.wait()
    log.info("shutting down")
    reporter.cancel()
    await asyncio.gather(*(c.stop() for c in children))
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.to_thread(post, *snapshot(children, started_at, stopped=True))  # so the Hub says "stopped"
    log.info("all services stopped")


if __name__ == "__main__":
    asyncio.run(main())
