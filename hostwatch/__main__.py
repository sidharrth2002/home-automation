"""The Hub's Server tab: this machine's live logs and vitals, sent only while someone is looking.

It follows the home's service logs (logs/*.log, which ./home writes), the Docker containers (Home Assistant and the
rest) and, on Linux, the system journal, into one rolling buffer; and it reads the vitals: processor, temperature,
memory, disk, Wi-Fi signal, uptime. Nothing leaves the machine until a Hub asks: an open Server tab fires
`hostwatch_watch` every WATCH_EVERY_S ({hello: true} the first time, which gets the recent backlog), and for
WATCH_FOR_S after the last one this fires `hostwatch` events {host, os, vitals, lines, backlog?} once a second
through Home Assistant, so the tab works wherever the Hub does (Home Assistant's login, no ports of its own).
Both event types are kept out of the recorder (configuration.yaml), so they never reach the database.

It also follows one background job's output (data/tasks/<id>/output.log, core/jobs.py) for the Hub's job panel:
`hostwatch_watch` {job: <id>} gets `hostwatch` events {job, lines, backlog?, missing?}, on the same terms.

Lines are [t, source, level, text]: tokens, passwords and long keys are masked before they leave. Run by ./home up.
"""
import asyncio
import json
import logging
import os
import platform
import re
import shutil
import socket
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import websockets

import telemetry
from common.env import load_env
from common.ha import HA

log = logging.getLogger("hostwatch")
ROOT = Path(__file__).resolve().parent.parent
EVENT, WATCH = "hostwatch", "hostwatch_watch"
WATCH_FOR_S = 40  # the Hub asks every WATCH_EVERY_S (15 s); a closed tab stops the stream within this
SEND_EVERY_S = 1.0
VITALS_EVERY_S = 3.0
BUFFER = 600  # lines kept for a new viewer's backlog
BACKLOG = 300
MAX_LEN = 400  # characters per line
SEED = 40  # lines read back from each source at start, so the tab isn't empty
SKIP_FILES = {"hostwatch.log"}  # its own: no echo
TASKS = ROOT / "data" / "tasks"  # background jobs' folders (core/worker.py)
JOB_BACKLOG_BYTES = 96_000  # a job's log, from its end, when its panel opens

# ── what a line looks like on the way out ───────────────────────
_SECRETS = [
    (re.compile(r"(?i)(bearer\s+)[\w\-.~+/=]{8,}"), r"\1•••"),
    (re.compile(r"(?i)\b((?:access_|refresh_|api_|auth_)?token|password|passwd|secret|api_?key|psk|key)(\"?\s*[=:]\s*\"?)[^\s\"',&}]+"), r"\1\2•••"),
    (re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"), "•••jwt•••"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "•••"),
    # long random-looking strings (letters of both cases and digits): keys, not words or paths
    (re.compile(r"\b(?=[\w+-]*\d)(?=[\w+-]*[A-Z])(?=[\w+-]*[a-z])[\w+-]{32,}={0,2}"), "•••"),
]
# the level a line states wins; only a line without one is read for trouble (a traceback, "failed")
_LEVELS = [(re.compile(r"\b(ERROR|CRITICAL|FATAL)\b"), "error"), (re.compile(r"\b(WARNING|WARN)\b"), "warn"),
           (re.compile(r"\bINFO\b"), "info"), (re.compile(r"\bDEBUG\b"), "debug"),
           (re.compile(r"\b(Traceback|Exception|failed)\b", re.I), "error")]
_STAMP = re.compile(r"^\[?(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def redact(text: str) -> str:
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


def level_of(text: str) -> str:
    for pattern, lvl in _LEVELS:
        if pattern.search(text):
            return lvl
    return "info"


def stamp_of(text: str, default: float) -> float:
    """The time a line starts with (2026-11-29 21:04:05[,123] or ISO), else `default`."""
    m = _STAMP.match(text)
    if m:
        try:
            return datetime.fromisoformat(f"{m[1]} {m[2]}").timestamp()
        except ValueError:
            pass
    return default


def make_line(source: str, text: str, *, t: float | None = None, lvl: str | None = None) -> list:
    text = _ANSI.sub("", text).rstrip()
    now = time.time()
    return [round(t if t is not None else stamp_of(text, now), 3), source, lvl or level_of(text),
            redact(text)[:MAX_LEN]]


class JobLog:
    """One job's output.log: the end of it when a panel opens, then what's added."""

    def __init__(self, job_id: int):
        self.path = TASKS / str(int(job_id)) / "output.log"  # int(): only ever a job's own folder
        self.pos = 0

    def read(self, backlog: bool) -> tuple[list, bool]:
        """(lines, missing). With backlog, the last JOB_BACKLOG_BYTES; otherwise only what's new since last time."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return [], True
        if backlog:
            self.pos = max(0, size - JOB_BACKLOG_BYTES)
        if size < self.pos:  # rewritten (a re-run): from the top
            self.pos = 0
        if size == self.pos:
            return [], False
        with self.path.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read(min(size - self.pos, 256_000))
        self.pos += len(chunk)
        text = chunk.decode("utf-8", "replace")
        if backlog and self.pos - len(chunk) > 0:
            text = text.split("\n", 1)[-1]  # started mid-line
        now = time.time()
        return [make_line("job", l, t=now) for l in text.splitlines() if l.strip()], False


class Feed:
    """The rolling buffer and the lines not sent yet."""

    def __init__(self):
        self.buffer: deque = deque(maxlen=BUFFER)
        self.pending: list = []

    def add(self, line: list):
        if not line[3]:
            return
        self.buffer.append(line)
        self.pending.append(line)

    def seed(self, lines: list):
        for line in sorted(lines, key=lambda l: l[0]):
            self.buffer.append(line)

    def take(self) -> list:
        out, self.pending = self.pending[-BACKLOG:], []
        return out

    def backlog(self) -> list:
        return list(self.buffer)[-BACKLOG:]


# ── sources ──────────────────────────────────────────────────────
async def follow_files(feed: Feed):
    """The services' own logs (./home writes <service>.log next to the code): new lines as they're written."""
    pos: dict[Path, int] = {}
    first = True
    while True:
        files = [p for p in (ROOT / "logs").glob("*.log") if p.name not in SKIP_FILES]
        seed = []
        for p in files:
            try:
                size = p.stat().st_size
                if p not in pos:  # a new file: from its end (its last few lines on the first pass)
                    if first:
                        with p.open("rb") as f:
                            f.seek(max(0, size - 16_000))
                            tail = f.read().decode("utf-8", "replace").splitlines()[-SEED:]
                        seed += [make_line(p.stem, l, t=stamp_of(l, p.stat().st_mtime)) for l in tail if l.strip()]
                    pos[p] = size
                    continue
                if size < pos[p]:  # truncated or replaced
                    pos[p] = 0
                if size > pos[p]:
                    with p.open("rb") as f:
                        f.seek(pos[p])
                        chunk = f.read(min(size - pos[p], 256_000))
                    pos[p] += len(chunk)
                    for l in chunk.decode("utf-8", "replace").splitlines():
                        if l.strip():
                            feed.add(make_line(p.stem, l))
            except OSError:
                pos.pop(p, None)
        if first:
            feed.seed(seed)
            first = False
        await asyncio.sleep(0.5)


GONE = "No such container"  # docker logs, for a container that has been removed (a finished job: docker run --rm)


async def follow_command(feed: Feed, source, argv: list[str], parse=None):
    """A command that prints lines forever (docker logs -f, journalctl -f); restarted if it stops, unless what it
    follows is gone for good (a removed container: retrying that every 10 s, for every job the server ever ran, was
    ~20 failing docker commands a second and a flood of "No such container" lines, 2026-12)."""
    while True:
        try:
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
            gone = False
            async for raw in proc.stdout:
                text = raw.decode("utf-8", "replace")
                if GONE in text:
                    gone = True
                    continue
                line = parse(text) if parse else make_line(source, text)
                if line:
                    feed.add(line)
            await proc.wait()
            if gone:
                return
        except OSError as e:
            log.debug("%s: %s", argv[0], e)
            return
        await asyncio.sleep(10)


def journal_line(text: str):
    """One `journalctl -o json` record -> a line; the services' own logs come from their files, so skip those."""
    try:
        r = json.loads(text)
    except ValueError:
        return None
    msg = r.get("MESSAGE")
    if not isinstance(msg, str) or not msg.strip():
        return None
    src = r.get("SYSLOG_IDENTIFIER") or (r.get("_SYSTEMD_UNIT") or "system").removesuffix(".service")
    prio = int(r.get("PRIORITY", 6))
    lvl = "error" if prio <= 3 else "warn" if prio == 4 else "debug" if prio >= 7 else None
    t = int(r.get("__REALTIME_TIMESTAMP", 0)) / 1e6 or None
    return make_line(src, msg, t=t, lvl=lvl)


async def follow_docker(feed: Feed):
    """Every running container, Home Assistant included; new ones are picked up within a minute."""
    following: dict[str, asyncio.Task] = {}
    first = True
    while True:
        try:
            proc = await asyncio.create_subprocess_exec("docker", "ps", "--format", "{{.Names}}",
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await proc.communicate()
            running = set(out.decode().split())
            for name in [n for n, t in following.items() if t.done() and n not in running]:
                del following[name]  # a finished job's container: forget it
            for name in running:
                if name not in following or following[name].done():
                    tail = str(SEED) if first else "0"
                    following[name] = asyncio.create_task(follow_command(
                        feed, name, ["docker", "logs", "-f", "--tail", tail, name]))
        except OSError:
            return
        first = False
        await asyncio.sleep(60)


# ── vitals ───────────────────────────────────────────────────────
def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


class Vitals:
    def __init__(self):
        self._cpu = None
        self.host = socket.gethostname().split(".")[0]
        osr = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', _read("/etc/os-release"), re.M))
        self.os = osr.get("PRETTY_NAME") or (f"macOS {platform.mac_ver()[0]}" if platform.system() == "Darwin"
                                              else platform.system())

    def cpu_pct(self):
        line = _read("/proc/stat").split("\n", 1)[0].split()
        if not line:
            return None
        v = list(map(int, line[1:8]))
        idle, total = v[3] + v[4], sum(v)
        prev, self._cpu = self._cpu, (idle, total)
        if not prev or total == prev[1]:
            return None
        return round(100 * (1 - (idle - prev[0]) / (total - prev[1])), 1)

    @staticmethod
    def temp_c():
        """The processor's temperature: AMD's k10temp (Tctl), Intel's coretemp, else the hottest thermal zone."""
        for hw in Path("/sys/class/hwmon").glob("hwmon*"):
            if _read(f"{hw}/name").strip() in ("k10temp", "coretemp", "zenpower"):
                t = _read(f"{hw}/temp1_input").strip()
                if t:
                    return round(int(t) / 1000, 1)
        zones = [int(t) for z in Path("/sys/class/thermal").glob("thermal_zone*") if (t := _read(f"{z}/temp").strip())]
        return round(max(zones) / 1000, 1) if zones else None

    @staticmethod
    def memory():
        info = dict(re.findall(r"^(\w+):\s+(\d+)", _read("/proc/meminfo"), re.M))
        if "MemTotal" in info:
            total, avail = int(info["MemTotal"]) * 1024, int(info.get("MemAvailable", 0)) * 1024
            return total, total - avail
        return None, None

    @staticmethod
    def wifi_dbm():
        for line in _read("/proc/net/wireless").splitlines()[2:]:
            parts = line.split()
            if len(parts) > 3:
                try:
                    return round(float(parts[3].rstrip(".")))
                except ValueError:
                    pass
        return None

    @staticmethod
    def uptime_s():
        up = _read("/proc/uptime").split()
        if up:
            return int(float(up[0]))
        if shutil.which("sysctl"):  # macOS: kern.boottime { sec = 1700000000, usec = 0 }
            import subprocess
            try:
                out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=2).stdout
                m = re.search(r"sec = (\d+)", out)
                return int(time.time() - int(m[1])) if m else None
            except (OSError, subprocess.SubprocessError):
                return None
        return None

    def read(self) -> dict:
        total, used = self.memory()
        disk = shutil.disk_usage(ROOT)
        try:
            load = round(os.getloadavg()[0], 2)
        except OSError:
            load = None
        return {"cpu": self.cpu_pct(), "load": load, "cores": os.cpu_count(), "temp": self.temp_c(),
                "mem_total": total, "mem_used": used, "disk_total": disk.total, "disk_used": disk.used,
                "wifi_dbm": self.wifi_dbm(), "uptime": self.uptime_s()}


# ── the stream ───────────────────────────────────────────────────
async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("hostwatch")
    token = os.environ["TOKEN"]
    feed, vitals = Feed(), Vitals()
    asyncio.create_task(follow_files(feed))
    if shutil.which("docker"):
        asyncio.create_task(follow_docker(feed))
    if shutil.which("journalctl"):  # the system log (needs the systemd-journal group for more than this user's own)
        asyncio.create_task(follow_command(feed, "system", ["journalctl", "-f", "-n", str(SEED), "-o", "json",
                                                             "--output-fields=MESSAGE,PRIORITY,SYSLOG_IDENTIFIER,_SYSTEMD_UNIT"],
                                           journal_line))
    vitals.cpu_pct()  # the first reading only sets the baseline
    state = {"until": 0.0, "hello": False}
    jobs: dict[int, dict] = {}  # job id -> {"until", "hello", "log": JobLog}

    async def listen(ha: HA):
        async for event in ha.events():
            if event.get("event_type") == WATCH and (event.get("data") or {}).get("job") is not None:
                try:
                    jid = int(event["data"]["job"])
                except (TypeError, ValueError):
                    continue
                j = jobs.setdefault(jid, {"until": 0.0, "hello": True, "log": JobLog(jid)})
                j["until"] = time.time() + WATCH_FOR_S
                if event["data"].get("hello"):
                    j["hello"] = True
            elif event.get("event_type") == WATCH:
                was = time.time() < state["until"]
                state["until"] = time.time() + WATCH_FOR_S
                if (event.get("data") or {}).get("hello") or not was:
                    state["hello"] = True

    async def stream(ha: HA):
        last_vitals, v = 0.0, {}
        while True:
            await asyncio.sleep(SEND_EVERY_S)
            for jid, j in list(jobs.items()):  # job panels open in a Hub
                if time.time() > j["until"]:
                    del jobs[jid]
                    continue
                hello, j["hello"] = j["hello"], False
                lines, missing = await asyncio.to_thread(j["log"].read, hello)
                if lines or hello:
                    await ha.call(type="fire_event", event_type=EVENT, event_data={
                        "host": vitals.host, "job": jid, "lines": lines, "backlog": hello, "missing": missing})
            if time.time() > state["until"]:
                feed.take()  # nobody watching: the buffer keeps them for the backlog
                continue
            now = time.time()
            if now - last_vitals >= VITALS_EVERY_S:
                v, last_vitals = await asyncio.to_thread(vitals.read), now
            data = {"host": vitals.host, "os": vitals.os, "vitals": v, "t": round(now, 3)}
            if state["hello"]:
                state["hello"] = False
                feed.take()
                data.update(backlog=True, lines=feed.backlog())
            else:
                data["lines"] = feed.take()
            await ha.call(type="fire_event", event_type=EVENT, event_data=data)

    backoff = 1
    while True:
        try:
            ha = await HA.connect(token)
            pump = asyncio.create_task(listen(ha))
            await ha.call(type="subscribe_events", event_type=WATCH)
            sender = asyncio.create_task(stream(ha))
            log.info("ready on %s; streaming while a Hub watches", vitals.host)
            backoff = 1
            done, _ = await asyncio.wait({pump, sender}, return_when=asyncio.FIRST_COMPLETED)
            for task in (pump, sender):
                task.cancel()
            for task in done:
                task.result()
        except (OSError, RuntimeError, websockets.WebSocketException, asyncio.TimeoutError) as e:
            log.warning("Home Assistant connection lost (%s); retrying in %ds", e, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    asyncio.run(main())
