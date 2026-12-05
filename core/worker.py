"""The task worker: claims background tasks from the core API and runs them (python -m core.worker).

It only talks to the API (never the database file), so a worker can run on another machine later. Handlers:

- agent: a headless Claude Code session (`claude -p`) in its own workspace, data/tasks/<id>/. It can read that
  workspace and any `dirs` the task names, search and fetch the web, and write only in its workspace; nothing else
  unless the task lists more `tools`. The final answer, the transcript and any files it wrote stay in the workspace.
- run: a Python script or shell command in a throwaway Docker container that sees only its own folder
  (core/jobs.py): the server as plain compute for jobs sent from anywhere (the home-state skill's `job`).
- revalue: today's FT prices for hand-written holdings (investments.revalue).
- photos-look: look at a batch of photos for faces (photos.look), results into /v1/media/onedrive.
- exposure: each held fund's asset allocation and regional weightings from the FT (investments.exposure).
- premium-bonds: has the holder number won? (investments.premium_bonds; asks NS&I only when a result is due).
"""
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import telemetry

from common.env import ha_http, load_env

from . import client, jobs

log = logging.getLogger("core.worker")
ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = ROOT / "data" / "tasks"
SLOTS = int(os.environ.get("CORE_WORKER_SLOTS", "2"))
BEAT_S = 20
POLL_S = 5
AGENT_TOOLS = ["Read(./**)", "Glob", "Grep", "WebSearch", "WebFetch", "Write(./**)", "Edit(./**)"]
# Never allowed, whatever a task asks for: OneDrive (the photo library) must not be changed. The sync folders under
# ~/Library/CloudStorage mirror deletions to the cloud, and the rclone sign-in (read-only scopes) stays unread.
AGENT_DENY = ["Bash(rclone:*)", "Bash(rm:*)", f"Edit(/{Path.home()}/Library/CloudStorage/**)",
              f"Write(/{Path.home()}/Library/CloudStorage/**)", f"Read(/{Path.home()}/.config/rclone/**)"]
AGENT_PROMPT = ("You are running as a background task for the user's home system, with nobody watching. Work in the "
                "current directory. Put the deliverable in result.md (clear, concise, with sources for anything from "
                "the web), and end with a short summary of what you did and found. Don't ask questions: make "
                "reasonable assumptions and state them.")


class Context:
    """What a handler gets: the task, a way to report progress, and whether it's been cancelled."""

    def __init__(self, task: dict, worker: str):
        self.task, self.worker = task, worker
        self.cancelled = threading.Event()
        self._lines: list[str] = []
        self._progress = self._message = None
        self._lock = threading.Lock()

    def log(self, line: str):
        with self._lock:
            self._lines.append(line)

    def progress(self, fraction: float | None = None, message: str | None = None):
        with self._lock:
            self._progress, self._message = fraction, message or self._message

    def beat(self):
        with self._lock:
            lines, self._lines = self._lines, []
            body = {"worker": self.worker, "progress": self._progress, "message": self._message, "events": lines}
        try:
            if client.call("POST", f"/v1/tasks/{self.task['id']}/heartbeat", body)["cancel"]:
                self.cancelled.set()
        except Exception as e:  # core restarting: keep working, the lease outlasts a short gap
            log.warning("heartbeat for task %s failed: %s", self.task["id"], e)
            with self._lock:
                self._lines = lines + self._lines


def run_agent(ctx: Context):
    inp = ctx.task["input"] or {}
    prompt = str(inp.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("an agent task needs input.prompt")
    claude = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
    work = WORKSPACES / str(ctx.task["id"])
    work.mkdir(parents=True, exist_ok=True)
    (work / "prompt.md").write_text(prompt + "\n")
    dirs = [str(Path(d).expanduser().resolve()) for d in inp.get("dirs") or []]
    missing = [d for d in dirs if not Path(d).is_dir()]
    if missing:
        raise ValueError(f"no such folder: {', '.join(missing)}")
    tools = AGENT_TOOLS + [f"Read(/{d}/**)" for d in dirs] + list(inp.get("tools") or [])
    cmd = [claude, "-p", prompt, "--output-format", "stream-json", "--verbose", "--append-system-prompt", AGENT_PROMPT,
           "--allowedTools", *tools, "--disallowedTools", *AGENT_DENY]
    for d in dirs:
        cmd += ["--add-dir", d]
    if inp.get("model"):
        cmd += ["--model", str(inp["model"])]
    timeout = min(float(inp.get("timeout_min") or 30), 180) * 60
    ctx.progress(0.05, "starting Claude")
    started, turns, final = time.monotonic(), 0, None
    with open(work / "transcript.jsonl", "w") as transcript:
        proc = subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                start_new_session=True, env=agent_env())
        killer = threading.Thread(target=_watch, args=(proc, ctx, started + timeout), daemon=True)
        killer.start()
        for line in proc.stdout:
            transcript.write(line)
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "assistant":
                turns += 1
                for part in ev.get("message", {}).get("content", []):
                    if part.get("type") == "tool_use":
                        ctx.log(f"{part.get('name')}: {_brief(part.get('input'))}")
                ctx.progress(min(0.9, 0.05 + turns * 0.03), f"working ({turns} steps)")
            elif ev.get("type") == "result":
                final = ev
        proc.wait()
    if ctx.cancelled.is_set():
        return None
    if time.monotonic() - started >= timeout:
        raise TimeoutError(f"stopped after {timeout / 60:.0f} minutes")
    if not final or final.get("is_error") or proc.returncode:
        raise RuntimeError((final or {}).get("result") or f"claude exited with {proc.returncode}")
    text = final.get("result") or ""
    if not (work / "result.md").exists():
        (work / "result.md").write_text(text + "\n")
    files = sorted(str(p.relative_to(work)) for p in work.rglob("*") if p.is_file()
                   and p.name not in ("prompt.md", "transcript.jsonl"))
    return {"summary": text[-4000:], "workspace": str(work), "files": files, "turns": final.get("num_turns"),
            "cost_usd": final.get("total_cost_usd"), "seconds": round(time.monotonic() - started)}


_image_lock = threading.Lock()


def ensure_image(ctx: Context):
    """Build the job image the first time (or after jobs/Dockerfile changes); later jobs reuse it."""
    with _image_lock:
        tag = jobs.image_tag()
        if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode == 0:
            return
        ctx.progress(0.02, "building the job image (first time only)")
        subprocess.run(["docker", "build", "--quiet", "-t", tag, str(jobs.IMAGE_DIR)], check=True, capture_output=True,
                       timeout=1200)


def run_job(ctx: Context):
    inp = ctx.task["input"] or {}
    work = WORKSPACES / str(ctx.task["id"])
    inner = jobs.prepare(work, inp)
    ensure_image(ctx)
    cmd = jobs.docker_run(ctx.task["id"], work, inp, inner)
    deadline = time.monotonic() + jobs.timeout_s(inp)
    ctx.progress(0.05, "running")
    started, lines, last_event = time.monotonic(), 0, 0.0
    with open(work / "output.log", "w") as out:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        stopper = threading.Thread(target=_stop_container, args=(proc, ctx, deadline), daemon=True)
        stopper.start()
        sent = 0
        for line in proc.stdout:
            out.write(line)
            out.flush()
            lines += 1
            note = jobs.notification(line)
            if note and sent < jobs.NOTIFY_PER_RUN:
                sent += notify_phone(ctx, *note)
            now = time.monotonic()
            if now - last_event >= 2:  # a taste of the output in the task's events, not every line
                ctx.log(line.rstrip()[:300])
                ctx.progress(None, f"running: {lines} lines of output")
                last_event = now
        code = proc.wait()
    if ctx.cancelled.is_set():
        return None
    seconds = round(time.monotonic() - started)
    if time.monotonic() > deadline:
        raise TimeoutError(f"stopped after {jobs.timeout_s(inp) / 60:.0f} minutes (output.log has what it printed)")
    tail = (work / "output.log").read_text(errors="replace")[-3000:]
    if code != 0:
        raise RuntimeError(f"exited with {code}:\n{tail}")
    files = sorted(str(p.relative_to(work)) for p in work.rglob("*") if p.is_file() and not p.name.startswith("."))
    return {"exit_code": code, "seconds": seconds, "files": files, "output_tail": tail}


def notify_phone(ctx: Context, key: str | None, message: str) -> int:
    """A job's NOTIFY line to the phone, through Home Assistant's home_notify event (the job has no token of its own).
    Keyed ones are remembered in the core (state/jobs/notified), so the same news isn't sent again for a while."""
    title = ctx.task["title"]
    try:
        sent = client.call("GET", "/v1/state/jobs/notified").get("data") or {}
    except client.CoreError:
        sent = {}
    if not jobs.should_send(sent, title, key, message):
        ctx.log(f"notification already sent: {message[:120]}")
        return 0
    try:
        fire("home_notify", {"title": title[:60], "message": message, "tag": f"job-{key or ctx.task['id']}"})
    except OSError as e:
        ctx.log(f"couldn't notify the phone: {e}")
        return 0
    ctx.log(f"notified the phone: {message[:120]}")
    if key:
        try:
            client.call("PATCH", "/v1/state/jobs/notified", {f"{title}/{key}": {"message": message, "at": time.time()}})
        except client.CoreError as e:
            log.warning("couldn't record the notification: %s", e)
    return 1


def fire(event: str, data: dict):
    """A Home Assistant event (the automations turn them into notifications on the phone)."""
    req = urllib.request.Request(f"{ha_http()}/api/events/{event}", data=json.dumps(data).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {os.environ.get('TOKEN', '')}", "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).close()


LIVE_KINDS = {"run", "agent"}  # the jobs people start; the built-in ones (revalue, photos-look...) stay off the lock screen
LIVE_AFTER_S = 20  # a quick job never shows: only one that's still running after this
LIVE_EVERY_S = 60  # at most one update a minute (iOS throttles more than that anyway)


class Live:
    """A job someone started, as a Live Activity on the iPhone's lock screen while it runs (home_live, turned into
    one by homeassistant/automations/live_activities.json), then one quiet "Done" or "Failed" notification in its place.
    Scheduled runs never show."""

    def __init__(self, task: dict, send=None, now=time.monotonic):
        self.on = task["kind"] in LIVE_KINDS and not str(task.get("created_by") or "").startswith("schedule:")
        self.tag, self.title = f"job-{task['id']}", task["title"][:60]
        self.send, self.now = send or fire, now
        self.started, self.at, self.last, self.shown = now(), 0.0, None, False

    def update(self, progress: float | None, message: str | None):
        if not self.on or self.now() - self.started < LIVE_AFTER_S:
            return
        body = {"tag": self.tag, "title": self.title, "message": (message or "Running")[:80],
                "progress": None if progress is None else max(0, min(100, round(progress * 100)))}
        if (body["message"], body["progress"]) == self.last or (self.shown and self.now() - self.at < LIVE_EVERY_S):
            return
        try:
            self.send("home_live", body)
            self.shown, self.at, self.last = True, self.now(), (body["message"], body["progress"])
        except OSError as e:
            log.debug("live activity for %s: %s", self.tag, e)

    def end(self, outcome: str, error: str | None = None):
        if not self.shown:
            return
        try:
            self.send("home_live", {"tag": self.tag, "end": True})
            self.send("home_notify", {"title": self.title, "tag": self.tag, "message": {
                "done": "Done.", "cancelled": "Cancelled."}.get(outcome, f"Failed: {(error or '')[:140]}")})
        except OSError as e:
            log.debug("ending the live activity for %s: %s", self.tag, e)


def _stop_container(proc: subprocess.Popen, ctx: Context, deadline: float):
    """Cancelled or out of time: kill the container (stopping `docker run` alone would leave it running)."""
    while proc.poll() is None:
        if ctx.cancelled.is_set() or time.monotonic() > deadline:
            subprocess.run(["docker", "kill", f"job-{ctx.task['id']}"], capture_output=True)
            return
        time.sleep(1)


def agent_env() -> dict:
    """The worker's environment without this repo's secrets (.env), so an agent given a shell can't read them."""
    secret = set()
    env_file = ROOT / ".env"
    for raw in env_file.read_text().splitlines() if env_file.exists() else []:
        if "=" in raw and not raw.lstrip().startswith("#"):
            secret.add(raw.split("=", 1)[0].strip())
    return {k: v for k, v in os.environ.items() if k not in secret and "TOKEN" not in k and "SECRET" not in k
            and "PASSWORD" not in k} | {"CLAUDE_CODE_ENTRYPOINT": "home-tasks"}


def _watch(proc: subprocess.Popen, ctx: Context, deadline: float):
    """Stop the agent if the task is cancelled or runs out of time."""
    while proc.poll() is None:
        if ctx.cancelled.is_set() or time.monotonic() > deadline:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                os.killpg(proc.pid, signal.SIGKILL)
            return
        time.sleep(1)


def _brief(value) -> str:
    if isinstance(value, dict):
        value = value.get("query") or value.get("url") or value.get("file_path") or value.get("pattern") or value
    return str(value)[:160]


def run_revalue(ctx: Context):
    from investments.__main__ import revalue
    from investments.prices import Prices
    ctx.progress(0.1, "fetching prices")
    return {"priced": revalue(Prices())}


def run_photos_look(ctx: Context):
    from photos.__main__ import look
    inp = ctx.task["input"] or {}
    return look(int(inp.get("budget") or 150), progress=ctx.progress, cancelled=ctx.cancelled.is_set)


def run_premium_bonds(ctx: Context):
    from investments.premium_bonds import check
    ctx.progress(0.1, "checking")
    return check()


def run_exposure(ctx: Context):
    from investments.exposure import refresh
    return refresh(progress=ctx.progress)


def run_backup(ctx: Context):
    """The nightly backup to Google Drive (backup/); a failed one tells the phone, as the house can't be rebuilt
    without it."""
    import backup.__main__ as backup
    try:
        return backup.run(progress=ctx.progress)
    except Exception as e:
        backup.report("failed", {"error": str(e)[:300]})
        try:
            fire("home_notify", {"title": "Backup", "tag": "backup", "message": f"Last night's backup failed: {str(e)[:140]}"})
        except OSError:
            pass
        raise


HANDLERS = {"agent": run_agent, "run": run_job, "revalue": run_revalue, "photos-look": run_photos_look,
            "premium-bonds": run_premium_bonds, "exposure": run_exposure, "backup": run_backup}
if not (shutil.which("claude") or (Path.home() / ".local" / "bin" / "claude").exists()):
    del HANDLERS["agent"]  # Claude Code isn't on this machine (the server): leave agent tasks to one where it is
FINISHED = telemetry.meter().create_counter("home.tasks.finished", description="tasks finished, by kind and outcome")
DURATION = telemetry.meter().create_histogram("home.task.duration", unit="s", description="how long tasks took")


def work_on(task: dict, worker: str):
    ctx = Context(task, worker)
    live = Live(task)
    stop, started = threading.Event(), time.monotonic()

    def beats():
        while not stop.wait(BEAT_S):
            ctx.beat()
            live.update(ctx._progress, ctx._message)
    threading.Thread(target=beats, daemon=True).start()
    result, error = None, None
    try:
        result = HANDLERS[task["kind"]](ctx)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        log.warning("task %s (%s) failed: %s", task["id"], task["kind"], error)
    finally:
        stop.set()
    ctx.beat()  # flush the last log lines
    body = {"worker": worker, "result": result, "error": error, "cancelled": ctx.cancelled.is_set()}
    for attempt in range(5):
        try:
            client.call("POST", f"/v1/tasks/{task['id']}/finish", body)
            break
        except Exception as e:
            log.warning("couldn't report task %s finished (%s); retrying", task["id"], e)
            time.sleep(2 ** attempt)
    outcome = "cancelled" if ctx.cancelled.is_set() else "failed" if error else "done"
    live.end(outcome, error)
    FINISHED.add(1, {"kind": task["kind"], "outcome": outcome})
    DURATION.record(time.monotonic() - started, {"kind": task["kind"], "outcome": outcome})
    log.info("task %s (%s) %s", task["id"], task["kind"], outcome)


def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("core.worker")
    worker = f"{socket.gethostname().split('.')[0]}-{os.getpid()}"
    running: list[threading.Thread] = []
    log.info("worker %s: %d slots, kinds %s", worker, SLOTS, ", ".join(HANDLERS))
    while True:
        running = [t for t in running if t.is_alive()]
        task = None
        if len(running) < SLOTS:
            try:
                task = client.call("POST", "/v1/tasks/claim", {"worker": worker, "kinds": list(HANDLERS)})["task"]
            except Exception as e:  # core not up yet
                log.debug("claim failed: %s", e)
        if task:
            log.info("task %s (%s): %s", task["id"], task["kind"], task["title"])
            t = threading.Thread(target=work_on, args=(task, worker), daemon=True, name=f"task-{task['id']}")
            t.start()
            running.append(t)
            continue  # there may be more ready
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
