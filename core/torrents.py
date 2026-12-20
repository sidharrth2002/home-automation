"""Torrents: the core's front for qBittorrent, so downloads are started and followed from chat, the Hub and the TV.

qBittorrent stays LAN-only (never on the tunnel): only the core talks to it, with the password `python -m media
setup` made (data/secrets/qbittorrent.json). GET/POST /v1/torrents (core/server.py) list and add; pause, resume and
remove by hash. `Watch` (a thread in `core serve`) follows them: sensor.torrents for the Hub and the TV, a lock-screen
Live Activity (home_live) for a big download, and a notification (home_notify) when one finishes.

You bring the link (a magnet or a .torrent URL), or pick an Internet Archive item (`archive_search`, and "archive:<id>"
as the link): its own search is the only one here. No piracy indexers and no automated grabbing: legitimate use only
(own media, public-domain / Creative Commons, Linux images and the like).
"""
import base64
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from common.env import ha_http

log = logging.getLogger("core.torrents")
ROOT = Path(__file__).resolve().parent.parent
SECRET = ROOT / "data" / "secrets" / "qbittorrent.json"
# The port Proton VPN forwards to us, written by gluetun (docker-compose.yml); qBittorrent must listen on it
PORT_FILE = ROOT / "data" / "gluetun" / "forwarded_port"
ENTITY = "sensor.torrents"
FOLDERS = {"downloads": "", "movies": "movies", "shows": "shows"}  # folder -> qBittorrent category ("" = downloads/)
BIG = 500 * 1024 ** 2  # a download this size or more gets a Live Activity
LIVE_EVERY_S = 60
INFINITE_ETA = 8_640_000  # qBittorrent's "never"


class Unavailable(Exception):
    """qBittorrent isn't answering, or won't sign in."""


def qbt_url() -> str:
    return os.environ.get("QBT_URL", "http://127.0.0.1:8090").rstrip("/")


def gluetun_url() -> str:
    return os.environ.get("GLUETUN_URL", "http://127.0.0.1:8000").rstrip("/")


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read() or b"{}")


def vpn_status(get=_get_json, qbt_connection: str | None = None) -> dict:
    """Is qBittorrent's tunnel up, and where does it come out? From gluetun's control server (read-only routes,
    media/gluetun-auth.toml). Up means gluetun's VPN is running, it has a public address through the tunnel, and
    qBittorrent itself isn't cut off (its connection_status "disconnected": the tunnel dropped, the firewall holds)."""
    try:
        running = get(f"{gluetun_url()}/v1/vpn/status").get("status") == "running"
        ip = get(f"{gluetun_url()}/v1/publicip/ip") if running else {}
    except (urllib.error.URLError, OSError, ValueError):
        return {"up": False, "country": None}
    up = running and bool(ip.get("public_ip")) and qbt_connection != "disconnected"
    return {"up": up, "country": ip.get("country") or None}


class Qbt:
    """A signed-in qBittorrent Web API session; signs in again when the cookie has gone stale."""

    def __init__(self, url: str | None = None, secret: Path = SECRET):
        self.url, self.secret = url or qbt_url(), secret
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.signed_in = False

    def _send(self, path: str, form: dict | None, get: bool) -> tuple[int, str]:
        if get:
            req = urllib.request.Request(f"{self.url}{path}?{urllib.parse.urlencode(form or {})}")
        else:
            req = urllib.request.Request(self.url + path, urllib.parse.urlencode(form or {}).encode())
        req.add_header("Referer", self.url)
        req.add_header("Origin", self.url)
        with self.http.open(req, timeout=15) as r:
            return r.status, r.read().decode()

    def _login(self):
        try:
            cred = json.loads(self.secret.read_text())
        except (OSError, ValueError):
            raise Unavailable("qBittorrent's password isn't set up (python -m media setup)")
        try:
            status, body = self._send("/api/v2/auth/login", {"username": cred["user"], "password": cred["password"]}, False)
        except (urllib.error.URLError, OSError) as e:
            raise Unavailable(f"qBittorrent isn't answering ({e})")
        if not (status == 204 or (status == 200 and body.strip() == "Ok.")):
            raise Unavailable("qBittorrent refused the saved password")
        self.signed_in = True

    def call(self, path: str, form: dict | None = None, get: bool = False) -> str:
        for attempt in (0, 1):
            if not self.signed_in:
                self._login()
            try:
                return self._send(path, form, get)[1]
            except urllib.error.HTTPError as e:
                if e.code == 403 and attempt == 0:  # the session expired
                    self.signed_in = False
                    continue
                raise
            except (urllib.error.URLError, OSError) as e:
                self.signed_in = False
                raise Unavailable(f"qBittorrent isn't answering ({e})")
        raise Unavailable("qBittorrent keeps refusing the session")


def _state(t: dict) -> str:
    s = t.get("state", "")
    if s in ("error", "missingFiles"):
        return "error"
    if s.startswith(("paused", "stopped")):
        return "done" if t.get("progress", 0) >= 1 else "paused"
    if t.get("progress", 0) >= 1:
        return "done"  # seeding, or finished
    if s.startswith(("checking", "moving")) or s == "metaDL":
        return "starting"
    if s.startswith("queued"):
        return "queued"
    if s == "stalledDL":
        return "stalled"
    return "downloading"


def summary(t: dict) -> dict:
    eta = t.get("eta")
    category = t.get("category") or ""
    return {"hash": t["hash"], "name": t.get("name") or t["hash"], "state": _state(t),
            "progress": round(t.get("progress", 0), 3), "size": t.get("size") or t.get("total_size") or 0,
            "speed": t.get("dlspeed", 0), "eta_s": eta if eta is not None and 0 <= eta < INFINITE_ETA else None,
            "seeds": t.get("num_seeds", 0),
            "folder": next((f for f, c in FOLDERS.items() if c == category), category or "downloads"),
            "added": t.get("added_on"), "finished": t.get("completion_on") if (t.get("completion_on") or 0) > 0 else None}


def btih(url: str) -> str | None:
    """A magnet link's info hash, as qBittorrent writes it (40 hex digits), or None."""
    m = re.search(r"xt=urn:btih:([0-9a-zA-Z]+)", url)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 40 and re.fullmatch(r"[0-9a-fA-F]+", h):
        return h.lower()
    if len(h) == 32:
        try:
            return base64.b32decode(h.upper()).hex()
        except ValueError:
            return None
    return None


ARCHIVE = "https://archive.org"
ARCHIVE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def archive_torrent(identifier: str) -> str:
    """The torrent the Internet Archive makes for every item."""
    if not ARCHIVE_ID.match(identifier):
        raise ValueError("that isn't an Internet Archive identifier")
    return f"{ARCHIVE}/download/{identifier}/{identifier}_archive.torrent"


def archive_search(query: str, rows: int = 10, get=None) -> list[dict]:
    """The Internet Archive's own search, most downloaded first; items you can't download freely are left out."""
    params = [("q", f"({query}) AND -access-restricted-item:true AND -collection:(stream_only)"),
              *[("fl[]", f) for f in ("identifier", "title", "mediatype", "year", "item_size", "downloads", "creator")],
              ("sort[]", "downloads desc"), ("rows", str(max(1, min(rows, 50)))), ("output", "json")]
    url = f"{ARCHIVE}/advancedsearch.php?{urllib.parse.urlencode(params)}"
    if get is None:
        req = urllib.request.Request(url, headers={"User-Agent": "home-automation (personal home server)"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.load(r)
    else:
        body = get(url)
    out = []
    for d in body.get("response", {}).get("docs", []):
        creator = d.get("creator")
        out.append({"id": d["identifier"], "title": d.get("title") or d["identifier"], "type": d.get("mediatype"),
                    "year": d.get("year"), "size": d.get("item_size"), "downloads": d.get("downloads"),
                    "by": ", ".join(creator) if isinstance(creator, list) else creator,
                    "page": f"{ARCHIVE}/details/{d['identifier']}", "link": f"archive:{d['identifier']}"})
    return out


def check_link(url: str) -> str:
    url = url.strip()
    if url.startswith("archive:"):
        return archive_torrent(url[len("archive:"):].strip())
    if url.startswith("magnet:?"):
        if not btih(url):
            raise ValueError("that magnet link has no info hash (xt=urn:btih:...)")
        return url
    p = urllib.parse.urlparse(url)
    if p.scheme in ("http", "https") and p.hostname:
        return url
    raise ValueError("give a magnet link or an http(s) link to a .torrent file")


class Torrents:
    def __init__(self, qbt: Qbt | None = None):
        self.qbt = qbt or Qbt()

    def list(self) -> list[dict]:
        items = [summary(t) for t in json.loads(self.qbt.call("/api/v2/torrents/info", get=True) or "[]")]
        return sorted(items, key=lambda t: (t["state"] == "done", -(t["added"] or 0)))

    def get(self, h: str) -> dict:
        found = json.loads(self.qbt.call("/api/v2/torrents/info", {"hashes": h.lower()}, get=True) or "[]")
        if not found:
            raise KeyError(h)
        return summary(found[0])

    def add(self, url: str, folder: str = "downloads") -> dict:
        url = check_link(url)
        if folder not in FOLDERS:
            raise ValueError(f"folder is one of {', '.join(FOLDERS)}")
        form = {"urls": url}
        if FOLDERS[folder]:
            form["category"] = FOLDERS[folder]
        if self.qbt.call("/api/v2/torrents/add", form).strip() == "Fails.":
            raise ValueError("qBittorrent wouldn't add it (already there, or not a torrent)")
        return {"added": True, "hash": btih(url), "folder": folder}

    def _hash_action(self, h: str, new: str, old: str):
        self.get(h)  # 404 if it isn't there
        try:
            self.qbt.call(f"/api/v2/torrents/{new}", {"hashes": h.lower()})
        except urllib.error.HTTPError as e:  # qBittorrent before 5.0: pause/resume
            if e.code != 404:
                raise
            self.qbt.call(f"/api/v2/torrents/{old}", {"hashes": h.lower()})

    def pause(self, h: str):
        self._hash_action(h, "stop", "pause")

    def resume(self, h: str):
        self._hash_action(h, "start", "resume")

    def connection(self) -> str:
        """qBittorrent's own view: connected, firewalled (no one has connected in yet) or disconnected."""
        return json.loads(self.qbt.call("/api/v2/transfer/info", get=True) or "{}").get("connection_status", "")

    def listen_on(self, port: int):
        """Listen on the VPN's forwarded port, on the VPN's interface only (so nothing leaks if it drops)."""
        self.qbt.call("/api/v2/app/setPreferences", {"json": json.dumps(
            {"listen_port": port, "random_port": False, "upnp": False, "current_network_interface": "tun0"})})

    def remove(self, h: str, files: bool = False):
        self.get(h)
        self.qbt.call("/api/v2/torrents/delete", {"hashes": h.lower(), "deleteFiles": "true" if files else "false"})


JELLYFIN_SECRET = ROOT / "data" / "secrets" / "jellyfin.json"


def jellyfin_scan():
    """Have Jellyfin look at its folders now. Its own folder watching skips a library that was empty when it started
    (Movies, before the first film), so a finished download could wait hours for the scheduled scan."""
    try:
        cred = json.loads(JELLYFIN_SECRET.read_text())
    except (OSError, ValueError):
        return  # no Jellyfin here
    base = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096").rstrip("/")
    auth = 'MediaBrowser Client="home-automation", Device="core", DeviceId="home-core", Version="1"'

    def post(path, body, token=None):
        h = {"Content-Type": "application/json", "Authorization": auth + (f', Token="{token}"' if token else "")}
        with urllib.request.urlopen(urllib.request.Request(base + path, json.dumps(body).encode(), h, method="POST"),
                                    timeout=15) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    token = post("/Users/AuthenticateByName", {"Username": cred["user"], "Pw": cred["password"]})["AccessToken"]
    post("/Library/Refresh", {}, token)


def fire(event: str, data: dict):
    req = urllib.request.Request(f"{ha_http()}/api/events/{event}", data=json.dumps(data).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {os.environ.get('TOKEN', '')}",
                                          "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).close()


def _coarse(bps: float) -> int:
    """A speed to the nearest 100 KB/s (10 KB/s below that)."""
    step = 100 * 1024 if bps >= 100 * 1024 else 10 * 1024
    return int(round(bps / step) * step)


def _mb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


def _left(s: int | None) -> str:
    if s is None:
        return "waiting for peers"
    if s < 90:
        return "under 2 min left"
    if s < 5400:
        return f"{round(s / 60)} min left"
    return f"{s / 3600:.1f} h left"


def live_message(t: dict) -> str:
    return f"{round(t['progress'] * 100)}% of {_mb(t['size'])} · {_mb(t['speed'])}/s · {_left(t['eta_s'])}"


class Watch:
    """Follows qBittorrent: reports sensor.torrents, keeps big downloads on the lock screen, says when one is done."""

    def __init__(self, report, torrents: Torrents | None = None, fire=fire, clock=time.monotonic,
                 port_file: Path = PORT_FILE, vpn=vpn_status, scan=jellyfin_scan):
        self.report, self.t, self.fire, self.clock = report, torrents or Torrents(), fire, clock
        self.port_file, self.port_seen = port_file, None  # (port, mtime) last given to qBittorrent
        self.vpn_check, self.vpn = vpn, None  # None: no VPN here (docker-compose.vpn.yml isn't in use)
        self.scan = scan  # tells Jellyfin when a download has finished
        self.unfinished: set[str] = set()  # seen downloading since the core started (so a restart doesn't re-announce)
        self.live: dict[str, tuple[float, str]] = {}  # hash -> (last sent, message)
        self.down = False

    def attributes(self, items: list[dict]) -> dict:
        now = time.time()
        active = [t for t in items if t["state"] != "done"]
        recent = [t for t in items if t["state"] == "done" and (t["finished"] or 0) > now - 86400]
        return {"friendly_name": "Downloads", "icon": "mdi:download", "available": True,
                # rounded, so the sensor (and so Home Assistant and the screens) changes a few times a minute at most
                "items": [{**{k: t[k] for k in ("hash", "name", "state", "size", "folder")},
                           "progress": round(t["progress"], 2), "speed": _coarse(t["speed"]),
                           "eta_s": None if t["eta_s"] is None else round(t["eta_s"], -1)}
                          for t in (active + recent)[:10]],
                "speed": _coarse(sum(t["speed"] for t in active)), "done_today": len(recent),
                "vpn": self.vpn}  # {up, country} behind the VPN, else None

    def sync_port(self):
        """Proton gives a new forwarded port on each (re)connect; gluetun writes it down. qBittorrent needs it set
        again even when it's the same number (it stops listening after a drop), so follow the file's time too."""
        try:
            st = self.port_file.stat()
            seen = (int(self.port_file.read_text().split(",")[0]), st.st_mtime)
        except (OSError, ValueError):
            return
        if seen != self.port_seen:
            self.t.listen_on(seen[0])
            log.info("listening on the VPN's forwarded port %s", seen[0])
            self.port_seen = seen

    def tick(self) -> bool:
        """One look. Returns whether anything is downloading (the caller looks again sooner)."""
        try:
            items = self.t.list()
        except Unavailable as e:
            if not self.down:
                log.warning("%s", e)
                self.report(ENTITY, "unavailable", {"friendly_name": "Downloads", "icon": "mdi:download",
                                                    "available": False, "items": []})
            self.down = True
            return False
        self.down = False
        self.sync_port()
        if self.port_file.parent.exists():  # gluetun's folder: qBittorrent is behind the VPN
            self.vpn = self.vpn_check(qbt_connection=self.t.connection())
        active = [t for t in items if t["state"] != "done"]
        self.report(ENTITY, len(active), self.attributes(items))
        finished = False
        for t in items:
            h, tag = t["hash"], f"torrent-{t['hash'][:8]}"
            if t["state"] != "done":
                self.unfinished.add(h)
                if t["size"] >= BIG and t["state"] in ("downloading", "stalled"):
                    msg = live_message(t)
                    last, sent = self.live.get(h, (None, ""))
                    if msg != sent and (last is None or self.clock() - last >= LIVE_EVERY_S):
                        self._send("home_live", {"tag": tag, "title": t["name"][:60], "message": msg,
                                                 "progress": round(t["progress"] * 100)})
                        self.live[h] = (self.clock(), msg)
            elif h in self.unfinished:
                self.unfinished.discard(h)
                if self.live.pop(h, None):
                    self._send("home_live", {"tag": tag, "end": True})
                self._send("home_notify", {"title": "Downloaded", "tag": tag,
                                           "message": f"{t['name'][:120]} ({_mb(t['size'])}) is in {t['folder']}/"})
                finished = True
        if finished:
            try:
                self.scan()
            except Exception as e:
                log.warning("couldn't ask Jellyfin to scan (%s)", e)
        gone = set(self.live) - {t["hash"] for t in items}
        for h in gone:  # removed while on the lock screen
            self.live.pop(h, None)
            self._send("home_live", {"tag": f"torrent-{h[:8]}", "end": True})
        self.unfinished &= {t["hash"] for t in items}
        return bool(active)

    def _send(self, event: str, data: dict):
        try:
            self.fire(event, data)
        except Exception as e:
            log.warning("couldn't send %s (%s)", event, e)

    def run(self):
        while True:
            try:
                busy = self.tick()
            except Exception:
                log.exception("torrent watch failed")
                busy = False
            time.sleep(10 if busy else 60)
