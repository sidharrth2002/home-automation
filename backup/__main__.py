"""The nightly backup: what can't be rebuilt, encrypted, to Google Drive. Run by the task worker (kind "backup", the
"backup" schedule, daily at 03:30), so each night shows in the Hub's tasks with its log; a failed one tells the phone.

What goes in (KEEP): the core's database (copied with SQLite's online backup, so a write mid-copy can't tear it),
Home Assistant's own state (.storage) and config files, the services' small state and sign-ins (data/investments,
secrets, tv, widget, photos' picks, Read later), .env and the rclone settings. What stays out: the films and
downloads (data/media), Jellyfin, torrents, the voice models, photo models, telemetry, old job folders, Home
Assistant's history database (it rebuilds itself) and every cache. A night's archive is tens of MB.

Where it goes: the rclone remote BACKUP_REMOTE (default "gbackup:"), a crypt remote over Google Drive (scope
drive.file: rclone sees only what it made), so Google only ever holds encrypted files with encrypted names. Its
password is in the server's rclone.conf and in the Mac's Keychain (service "home-backup"), so a dead server can
still be restored. KEEP_DAYS nights are kept.

  python -m backup            one now
  python -m backup list       what's in Google Drive
  python -m backup restore <name> <dir>   fetch and unpack one into <dir> (never over the live files)
"""
import datetime
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE = os.environ.get("BACKUP_REMOTE", "gbackup:")
KEEP_DAYS = 14
SQLITE = ["data/core/core.db"]  # copied with the online backup API, not as files
HA_STORAGE = "homeassistant/config/.storage"  # Home Assistant's own state: some of it (auth, http) only its container
HA_CONTAINER = "homeassistant"                 # can read, so it's copied out through Docker
KEEP = [  # relative to ROOT; what a restore needs
    ".env",  # (the core's database comes from its snapshot, SQLITE; its own local backups/ stay out)
    "data/investments", "data/secrets", "data/tv", "data/widget", "data/read_later.json",
    "data/photos/published.json", "data/photos/last_refresh", "data/photos/me.npy",
    "homeassistant/config/configuration.yaml", "homeassistant/config/secrets.yaml",
    "homeassistant/config/automations.yaml", "homeassistant/config/scripts.yaml", "homeassistant/config/scenes.yaml",
    "homeassistant/config/blueprints",
]
EXCLUDE = ["*.DS_Store", "*/__pycache__"]  # (tar applies these to every member, the snapshots too: no db names here)
RCLONE_CONF = Path.home() / ".config" / "rclone" / "rclone.conf"


def snapshot(db: Path, out: Path):
    """A consistent copy of a live SQLite database (WAL and all)."""
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(out)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()


def archive(out: Path, stage: Path) -> Path:
    """The tar.zst: KEEP from ROOT, the database snapshots from `stage` (under the same paths)."""
    present = [p for p in KEEP if (ROOT / p).exists()]
    cmd = ["tar", "--zstd", "-cf", str(out), *[f"--exclude={e}" for e in EXCLUDE], "-C", str(ROOT), *present,
           "-C", str(stage), *SQLITE, HA_STORAGE]
    if RCLONE_CONF.exists():
        cmd += ["-C", str(RCLONE_CONF.parent.parent.parent), str(RCLONE_CONF.relative_to(RCLONE_CONF.parent.parent.parent))]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"tar failed: {done.stderr.strip()[-400:]}")
    return out


def rclone(*args, timeout=1800) -> str:
    done = subprocess.run(["rclone", *args], capture_output=True, text=True, timeout=timeout)
    if done.returncode:
        raise RuntimeError(f"rclone {args[0]} failed: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout


def run(progress=lambda f, m=None: None, now=None) -> dict:
    now = now or datetime.datetime.now()
    name = f"home-{now:%Y-%m-%d}.tar.zst"
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="home-backup-") as tmp:
        tmp = Path(tmp)
        progress(0.1, "copying the databases")
        stage = tmp / "stage"
        for rel in SQLITE:
            (stage / rel).parent.mkdir(parents=True, exist_ok=True)
            snapshot(ROOT / rel, stage / rel)
        (stage / HA_STORAGE).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["docker", "cp", f"{HA_CONTAINER}:/config/.storage", str(stage / HA_STORAGE)], check=True,
                       capture_output=True, text=True)
        progress(0.3, "packing")
        out = archive(tmp / name, stage)
        size = out.stat().st_size
        progress(0.5, f"uploading {size / 1e6:.0f} MB")
        rclone("copyto", str(out), REMOTE + name)
        progress(0.85, "checking it arrived")
        if name not in rclone("lsf", REMOTE, timeout=120).split():
            raise RuntimeError(f"{name} isn't in {REMOTE} after the upload")
        rclone("delete", REMOTE, "--min-age", f"{KEEP_DAYS}d", timeout=300)  # older nights
        kept = [f for f in rclone("lsf", REMOTE, timeout=120).split() if f.startswith("home-")]
    result = {"name": name, "mb": round(size / 1e6, 1), "kept": len(kept), "seconds": round(time.monotonic() - started)}
    report("ok", result)
    print(f"backed up {name}: {result['mb']} MB, {len(kept)} kept in {REMOTE}")
    return result


def report(state: str, attrs: dict):
    """sensor.backup, through the core (the Hub's health card shows it)."""
    try:
        from core import client as core
        core.report("sensor.backup", state, {"friendly_name": "Backup", "icon": "mdi:cloud-lock",
                                             "at": datetime.datetime.now(datetime.timezone.utc).isoformat(), **attrs})
    except Exception as e:  # the backup itself is what matters
        print(f"couldn't report: {e}", file=sys.stderr)


def restore(name: str, into: str):
    target = Path(into).expanduser().resolve()
    if target == ROOT or ROOT in target.parents or target in ROOT.parents:
        raise SystemExit("restore into a separate folder, then copy back what you need (never over the live files)")
    target.mkdir(parents=True, exist_ok=True)
    rclone("copyto", REMOTE + name, str(target / name))
    subprocess.run(["tar", "--zstd", "-xf", str(target / name), "-C", str(target)], check=True)
    print(f"unpacked {name} into {target}")


if __name__ == "__main__":
    from common.env import load_env
    load_env()
    args = sys.argv[1:]
    if not args:
        run(lambda f, m=None: print(m) if m else None)
    elif args[0] == "list":
        print(rclone("lsl", REMOTE, timeout=120), end="")
    elif args[0] == "restore" and len(args) == 3:
        restore(args[1], args[2])
    else:
        raise SystemExit(__doc__)
