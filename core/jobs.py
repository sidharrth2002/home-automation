"""Background jobs on the server: a Python script or a shell command, sent from anywhere (the home-state skill, bin/task)
and run here in a throwaway Docker container (jobs/Dockerfile) that sees only the job's own folder, data/tasks/<id>/.

input: {script: "python code"} or {command: "shell"}, plus optional
  files      {name: text} or {name: {"base64": ...}}: written into the folder first (small inputs, a few MB at most)
  packages   ["playwright", ...]: pip-installed in the container before it runs, for that run only
  timeout_min  default 30, at most 180;  memory  "1g" (default) up to "4g";  cpus  default 2
The folder keeps what the job wrote, plus output.log (everything it printed); the core serves them at
/v1/tasks/<id>/files. The container has the internet (it's for scraping and the like) but no access to the repo,
its secrets or the home's data, runs as an unprivileged user with no extra capabilities, and is removed afterwards.
"""
import base64
import hashlib
import re
import shlex
from pathlib import Path

IMAGE_DIR = Path(__file__).resolve().parent.parent / "jobs"
MAX_TIMEOUT_MIN = 180
MEMORY = re.compile(r"^([1-9]\d{0,3})([mg])$")
PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~ ]{0,80}$")  # a pip requirement, nothing that's a flag


def image_tag() -> str:
    """The job image, named after its Dockerfile, so a change to it builds a new one."""
    return "home-jobs:" + hashlib.sha256((IMAGE_DIR / "Dockerfile").read_bytes()).hexdigest()[:12]


def memory_of(spec) -> str:
    m = MEMORY.match(str(spec or "1g").lower())
    if not m:
        raise ValueError(f"memory: like 512m or 2g, not {spec!r}")
    mb = int(m[1]) * (1024 if m[2] == "g" else 1)
    if not 64 <= mb <= 4096:
        raise ValueError("memory: between 64m and 4g")
    return f"{mb}m"


def prepare(work: Path, inp: dict) -> list[str]:
    """Write the job's files into its folder and return the command to run in the container."""
    script, command = inp.get("script"), inp.get("command")
    if bool(script) == bool(command):
        raise ValueError("a job needs input.script (Python) or input.command (shell), not both")
    work.mkdir(parents=True, exist_ok=True)
    for name, content in (inp.get("files") or {}).items():
        path = (work / name).resolve()
        if not path.is_relative_to(work.resolve()) or name.startswith("."):
            raise ValueError(f"files: {name!r} must stay inside the job's folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, dict) and "base64" in content:
            path.write_bytes(base64.b64decode(content["base64"]))
        else:
            path.write_text(str(content))
    packages = [str(p) for p in inp.get("packages") or []]
    bad = [p for p in packages if not PACKAGE.match(p) or p.startswith("-")]
    if bad:
        raise ValueError(f"packages: not pip requirements: {bad}")
    if script:
        (work / "main.py").write_text(str(script))
        run = "python main.py"
    else:
        (work / "run.sh").write_text(str(command) + "\n")
        run = "sh run.sh"
    if packages:
        run = f"pip install --quiet {' '.join(shlex.quote(p) for p in packages)} && {run}"
    return ["sh", "-c", run]


def docker_run(task_id: int, work: Path, inp: dict, inner: list[str]) -> list[str]:
    cpus = min(max(float(inp.get("cpus") or 2), 0.5), 4)
    return ["docker", "run", "--rm", "--name", f"job-{task_id}", "--init",
            "--memory", memory_of(inp.get("memory")), "--cpus", f"{cpus:g}", "--pids-limit", "256",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "-v", f"{work.resolve()}:/work", "-w", "/work", image_tag(), *inner]


def timeout_s(inp: dict) -> float:
    return min(float(inp.get("timeout_min") or 30), MAX_TIMEOUT_MIN) * 60
