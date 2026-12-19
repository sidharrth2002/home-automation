#!/usr/bin/env python3
"""Tiny client for the home core API (standard library only).

    home_state.py me | schema
    home_state.py get <path>                       e.g. portfolio, portfolio/hsbc, state/finance/plan, 'audit?entity=portfolio'
    home_state.py put <path> <file.json | ->       replace (a portfolio source: a new snapshot)
    home_state.py patch <path> '<json>'            merge fields
    home_state.py delete <path>
    options: --if-match <version>

Background jobs on the home server (plain compute: a Python script or shell command in a sandbox there):
    home_state.py job <script.py> [--file <path>]... [--package <pip req>]... [--minutes N] [--memory 2g] [--title T]
    home_state.py job --sh '<shell command>' [same options]
    home_state.py jobs                             the latest jobs and where they are
    home_state.py status <id>                      progress, recent output, the result
    home_state.py logs <id>                        everything it has printed so far
    home_state.py fetch <id> [<file>...]           what it wrote, into ./job-<id>/ (all of it by default)
    home_state.py cancel <id>
    home_state.py job <script.py> --every 30m --name ps5 [...]   run it again and again (m or h; 1m at least)
    home_state.py schedules                        the repeating jobs
    home_state.py unschedule <name>                stop one
  In a job, print `NOTIFY: <message>` to push it to the user's phone, or `NOTIFY[<key>]: <message>` so the same
  message isn't sent again for 12 hours (a repeating check pings once, not every run).

Token: $HOME_CORE_TOKEN, else ~/.config/home-core/token. URL: $HOME_CORE_URL, else ~/.config/home-core/url (written
by server/use-server when the core moves to the home server), else http://127.0.0.1:8790.
"""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def token() -> str:
    t = os.environ.get("HOME_CORE_TOKEN")
    if t:
        return t.strip()
    path = Path.home() / ".config" / "home-core" / "token"
    if not path.exists():
        sys.exit(f"no token: put the one from `python -m core token add ...` in {path} (chmod 600)")
    return path.read_text().strip()


def base_url() -> str:
    url_file = Path.home() / ".config" / "home-core" / "url"
    saved = url_file.read_text().strip() if url_file.exists() else ""
    return (os.environ.get("HOME_CORE_URL") or saved or "http://127.0.0.1:8790").rstrip("/")


def call(method: str, path: str, body=None, if_match: str | None = None):
    base = base_url()
    url = f"{base}/{path.lstrip('/')}" if path.startswith("openapi") else f"{base}/v1/{path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token()}", "Content-Type": "application/json"}
    if if_match:
        headers["If-Match"] = if_match
    req = urllib.request.Request(url, method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail", e.reason)
        except ValueError:
            detail = e.reason
        sys.exit(f"{e.code}: {json.dumps(detail) if not isinstance(detail, str) else detail}")
    except urllib.error.URLError as e:
        sys.exit(f"can't reach the core API at {base} ({e.reason}); is the home system running?")


def raw(path: str) -> bytes:
    req = urllib.request.Request(f"{base_url()}/v1/{path.lstrip('/')}", headers={"Authorization": f"Bearer {token()}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"{e.code}: {e.reason}")


def take(args: list[str], flag: str) -> tuple[list[str], list[str]]:
    """Every value of a repeatable --flag, and the rest of the arguments."""
    vals, rest, i = [], [], 0
    while i < len(args):
        if args[i] == flag and i + 1 < len(args):
            vals.append(args[i + 1])
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return vals, rest


def job(args: list[str]):
    files, args = take(args, "--file")
    packages, args = take(args, "--package")
    minutes, args = take(args, "--minutes")
    memory, args = take(args, "--memory")
    title, args = take(args, "--title")
    shell, args = take(args, "--sh")
    every, args = take(args, "--every")
    sched, args = take(args, "--name")
    inp: dict = {}
    if shell:
        inp["command"] = shell[0]
    elif len(args) == 1 and Path(args[0]).is_file():
        inp["script"] = Path(args[0]).read_text()
    else:
        sys.exit("job <script.py> or job --sh '<command>'")
    if files:
        inp["files"] = {Path(f).name: {"base64": base64.b64encode(Path(f).read_bytes()).decode()} for f in files}
    if packages:
        inp["packages"] = packages
    if minutes:
        inp["timeout_min"] = float(minutes[0])
    if memory:
        inp["memory"] = memory[0]
    name = title[0] if title else (Path(args[0]).name if args else shell[0][:60])
    if every:
        m = re.fullmatch(r"(\d+)\s*([mh])", every[0].strip().lower())
        if not m or not sched:
            sys.exit("--every needs a time like 30m or 2h, and --name <a-short-name> for the schedule")
        every_s = int(m[1]) * (60 if m[2] == "m" else 3600)
        s = call("PUT", f"schedules/{sched[0]}", {"kind": "run", "title": name, "every_s": every_s, "input": inp})
        print(json.dumps({"schedule": s.get("name"), "every_s": s.get("every_s"), "next_run": s.get("next_run"),
                          "stop": f"home_state.py unschedule {sched[0]}"}, indent=2))
        return
    t = call("POST", "tasks", {"kind": "run", "title": name, "input": inp})
    print(json.dumps({"id": t["id"], "status": t["status"], "title": t["title"],
                      "next": f"home_state.py status {t['id']}"}, indent=2))


def status(task_id: str):
    t = call("GET", f"tasks/{task_id}?events=15")
    out = {k: t.get(k) for k in ("id", "title", "status", "progress", "message", "error", "created_at", "finished_at")}
    out["recent"] = [e.get("message") or e.get("event") for e in t.get("events", [])][-15:]
    if t.get("result"):
        out["result"] = t["result"]
    print(json.dumps(out, indent=2, default=str))


def fetch(task_id: str, names: list[str]):
    names = names or [f["path"] for f in call("GET", f"tasks/{task_id}/files")["items"]]
    dest = Path(f"job-{task_id}")
    for name in names:
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw(f"tasks/{task_id}/files/{name}"))
        print(path)


def main(argv):
    if_match = None
    if "--if-match" in argv:
        i = argv.index("--if-match")
        if_match = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    if not argv:
        sys.exit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "me":
        out = call("GET", "me")
    elif cmd == "schema":
        out = call("GET", "openapi.json")
    elif cmd == "get" and len(args) == 1:
        out = call("GET", args[0])
    elif cmd == "put" and len(args) == 2:
        text = sys.stdin.read() if args[1] == "-" else Path(args[1]).read_text()
        out = call("PUT", args[0], json.loads(text), if_match)
    elif cmd == "post" and len(args) in (1, 2):
        text = "" if len(args) == 1 else sys.stdin.read() if args[1] == "-" else Path(args[1]).read_text()
        out = call("POST", args[0], json.loads(text) if text.strip() else None)
    elif cmd == "patch" and len(args) == 2:
        out = call("PATCH", args[0], json.loads(args[1]), if_match)
    elif cmd == "delete" and len(args) == 1:
        out = call("DELETE", args[0], None, if_match)
    elif cmd == "job":
        return job(args)
    elif cmd == "jobs":
        items = call("GET", "tasks?limit=10")["items"]
        out = [{k: t.get(k) for k in ("id", "kind", "title", "status", "message")} for t in items]
    elif cmd == "status" and len(args) == 1:
        return status(args[0])
    elif cmd == "logs" and len(args) == 1:
        return sys.stdout.write(raw(f"tasks/{args[0]}/files/output.log").decode(errors="replace"))
    elif cmd == "fetch" and args:
        return fetch(args[0], args[1:])
    elif cmd == "schedules":
        out = [{k: s.get(k) for k in ("name", "kind", "title", "every_s", "enabled", "next_run")}
               for s in call("GET", "schedules")["items"] if s.get("kind") == "run"]
    elif cmd == "unschedule" and len(args) == 1:
        s = next((s for s in call("GET", "schedules")["items"] if s["name"] == args[0]), None)
        if not s:
            sys.exit(f"no schedule called {args[0]}")
        out = call("PUT", f"schedules/{args[0]}", {"kind": s["kind"], "title": s["title"], "every_s": s["every_s"],
                                                     "input": s.get("input"), "enabled": False})
    elif cmd == "cancel" and len(args) == 1:
        out = call("POST", f"tasks/{args[0]}/cancel")
    else:
        sys.exit(__doc__)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
