"""Torrents through the core (core/torrents.py): against a pretend qBittorrent, no network beyond localhost.

Run: .venv/bin/python -m tests.test_torrents
"""
import json
import os
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from core import torrents
from core.db import DB
from core.server import create_app

ADMIN = "admin-token-for-tests-0123456789"
H1, H2 = "a" * 40, "b" * 40
GB = 1024 ** 3


class FakeQbt(BaseHTTPRequestHandler):
    """qBittorrent 5.3's Web API, the parts the core uses: sessions expire on demand (`expire`)."""
    password, sid, expire, calls = "pw", "s1", False, []
    store: dict = {}

    def log_message(self, *a):
        pass

    def _form(self):
        n = int(self.headers.get("Content-Length") or 0)
        return dict(urllib.parse.parse_qsl(self.rfile.read(n).decode())) if n else {}

    def _reply(self, code, body="", cookie=None):
        self.send_response(code)
        if cookie:
            self.send_header("Set-Cookie", f"SID={cookie}; path=/")
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def _authed(self):
        return not FakeQbt.expire and f"SID={FakeQbt.sid}" in (self.headers.get("Cookie") or "")

    def do_GET(self):
        path, _, query = self.path.partition("?")
        FakeQbt.calls.append(path)
        if not self._authed():
            return self._reply(403, "Forbidden")
        q = dict(urllib.parse.parse_qsl(query))
        items = [t for t in FakeQbt.store.values() if not q.get("hashes") or t["hash"] == q["hashes"]]
        self._reply(200, json.dumps(items))

    def do_POST(self):
        form, path = self._form(), self.path
        FakeQbt.calls.append(path)
        if path == "/api/v2/auth/login":
            FakeQbt.expire = False
            return self._reply(204, cookie=FakeQbt.sid) if form.get("password") == FakeQbt.password else self._reply(200, "Fails.")
        if not self._authed():
            return self._reply(403, "Forbidden")
        h = form.get("hashes", "")
        if path == "/api/v2/torrents/add":
            url = form["urls"]
            if "dup" in url:
                return self._reply(200, "Fails.")
            hh = torrents.btih(url) or "c" * 40
            FakeQbt.store[hh] = {"hash": hh, "name": "new", "state": "metaDL", "progress": 0, "size": 0,
                                 "dlspeed": 0, "eta": 8640000, "category": form.get("category", ""), "added_on": 3}
            return self._reply(200, "Ok.")
        if path == "/api/v2/app/setPreferences":
            FakeQbt.prefs = json.loads(form["json"])
            return self._reply(200)
        if path == "/api/v2/torrents/stop":
            FakeQbt.store[h]["state"] = "stoppedDL"
        elif path == "/api/v2/torrents/start":
            FakeQbt.store[h]["state"] = "downloading"
        elif path == "/api/v2/torrents/delete":
            FakeQbt.store.pop(h, None)
        else:
            return self._reply(404, "Not Found")
        self._reply(200)


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeQbt)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_parsing():
    assert torrents.btih(f"magnet:?xt=urn:btih:{H1.upper()}&dn=x") == H1
    b32 = "MFRGGZDFMZTWQ2LKNNWG23TPOBYXE43U"  # 20 bytes in base32
    assert torrents.btih(f"magnet:?xt=urn:btih:{b32}") == bytes.fromhex(torrents.btih(f"magnet:?xt=urn:btih:{b32}")).hex()
    assert len(torrents.btih(f"magnet:?xt=urn:btih:{b32}")) == 40
    for bad in ("magnet:?dn=nohash", "file:///etc/passwd", "ftp://x/y.torrent", "just words"):
        try:
            torrents.check_link(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert torrents.check_link(" https://archive.org/download/x/x_archive.torrent ").startswith("https://")
    s = torrents.summary({"hash": H1, "name": "n", "state": "stalledUP", "progress": 1, "size": 5, "eta": 8640000,
                          "category": "shows", "completion_on": -1})
    assert s["state"] == "done" and s["eta_s"] is None and s["folder"] == "shows" and s["finished"] is None
    assert torrents.summary({"hash": H1, "state": "stoppedDL", "progress": .5})["state"] == "paused"
    assert torrents.summary({"hash": H1, "state": "stalledDL", "progress": .5})["state"] == "stalled"
    assert torrents.live_message({"progress": .456, "size": 2 * GB, "speed": 3 * 1024 ** 2, "eta_s": 600}) == \
        "46% of 2.0 GB · 3 MB/s · 10 min left"
    # the Internet Archive: its own search, and archive:<id> as a link
    seen = []
    docs = {"response": {"docs": [{"identifier": "debian-12-live", "title": "Debian 12 live", "mediatype": "software",
                                   "year": "2023", "item_size": 3 * GB, "downloads": 900, "creator": ["Debian", "SPI"]}]}}
    found = torrents.archive_search("debian live", rows=500, get=lambda u: seen.append(u) or docs)
    assert found == [{"id": "debian-12-live", "title": "Debian 12 live", "type": "software", "year": "2023",
                      "size": 3 * GB, "downloads": 900, "by": "Debian, SPI",
                      "page": "https://archive.org/details/debian-12-live", "link": "archive:debian-12-live"}]
    assert "rows=50" in seen[0] and "access-restricted-item" in urllib.parse.unquote_plus(seen[0])
    assert torrents.check_link("archive:debian-12-live") == \
        "https://archive.org/download/debian-12-live/debian-12-live_archive.torrent"
    for bad in ("archive:../x", "archive:", "archive:a b"):
        try:
            torrents.check_link(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    print("parsing OK")


def test_client_and_api(tmp: Path):
    srv, url = serve()
    secret = tmp / "qbittorrent.json"
    secret.write_text(json.dumps({"user": "admin", "password": "pw"}))
    FakeQbt.store = {H1: {"hash": H1, "name": "ubuntu.iso", "state": "downloading", "progress": .5, "size": 6 * GB,
                          "dlspeed": 1024 ** 2, "eta": 300, "category": "", "added_on": 2},
                     H2: {"hash": H2, "name": "old", "state": "stalledUP", "progress": 1, "size": 10, "dlspeed": 0,
                          "eta": 8640000, "category": "", "added_on": 1, "completion_on": 5}}
    t = torrents.Torrents(torrents.Qbt(url, secret))
    assert [x["hash"] for x in t.list()] == [H1, H2]  # active first

    # an expired session signs in again by itself, once
    FakeQbt.expire, FakeQbt.calls = True, []
    assert t.get(H1)["name"] == "ubuntu.iso"
    assert FakeQbt.calls.count("/api/v2/auth/login") == 1

    db = DB(tmp / "core.db")
    api = TestClient(create_app(db, ADMIN, torrents=t))
    admin = {"Authorization": f"Bearer {ADMIN}"}
    assert len(api.get("/v1/torrents", headers=admin).json()["items"]) == 2
    r = api.post("/v1/torrents", headers=admin, json={"url": f"magnet:?xt=urn:btih:{'d' * 40}&dn=debian", "folder": "shows"})
    assert r.status_code == 200 and r.json()["hash"] == "d" * 40, r.text
    assert FakeQbt.store["d" * 40]["category"] == "shows"
    assert api.post("/v1/torrents", headers=admin, json={"url": "magnet:?xt=urn:btih:" + "e" * 40, "folder": "x"}).status_code == 400
    assert api.post("/v1/torrents", headers=admin, json={"url": "file:///etc/passwd"}).status_code == 400
    assert api.post("/v1/torrents", headers=admin, json={"url": "https://x/dup.torrent"}).status_code == 400
    assert api.post(f"/v1/torrents/{H1}/pause", headers=admin).status_code == 200 and FakeQbt.store[H1]["state"] == "stoppedDL"
    assert api.get(f"/v1/torrents/{H1}", headers=admin).json()["state"] == "paused"
    assert api.post(f"/v1/torrents/{H1}/resume", headers=admin).status_code == 200
    assert api.post(f"/v1/torrents/{'9' * 40}/pause", headers=admin).status_code == 404
    reader = {"Authorization": f"Bearer {db.add_principal('reader', ['doc/notes/*'])}"}
    assert api.get("/v1/torrents", headers=reader).status_code == 200
    assert api.post("/v1/torrents", headers=reader, json={"url": "https://x/a.torrent"}).status_code == 403
    assert api.delete(f"/v1/torrents/{H2}", headers=reader).status_code == 403
    assert api.delete(f"/v1/torrents/{H2}?files=true", headers=admin).json()["files_deleted"] is True
    assert H2 not in FakeQbt.store
    assert [a["action"] for a in db.audit_trail("torrent")] == ["delete", "add"]

    t.listen_on(51234)
    assert FakeQbt.prefs == {"listen_port": 51234, "random_port": False, "upnp": False,
                             "current_network_interface": "tun0"}

    # qBittorrent down: 503, not a crash
    srv.shutdown(), srv.server_close()
    assert api.get("/v1/torrents", headers=admin).status_code == 503
    print("client and API OK")


def test_watch():
    reported, sent = [], []
    clock = [0.0]
    items = [{"hash": H1, "name": "big.iso", "state": "downloading", "progress": .2, "size": 2 * GB, "speed": 1024 ** 2,
              "eta_s": 1200, "folder": "downloads", "added": 1, "finished": None},
             {"hash": H2, "name": "small.txt", "state": "downloading", "progress": .5, "size": 1024, "speed": 10,
              "eta_s": 5, "folder": "downloads", "added": 2, "finished": None}]

    class T:
        down = False

        def list(self):
            if T.down:
                raise torrents.Unavailable("down")
            return [dict(i) for i in items]

    scans = []
    w = torrents.Watch(lambda e, s, a: reported.append((e, s, a)), T(), fire=lambda e, d: sent.append((e, d)),
                       clock=lambda: clock[0], scan=lambda: scans.append(1))
    assert w.tick() is True
    assert reported[-1][0] == "sensor.torrents" and reported[-1][1] == 2
    assert [e for e, _ in sent] == ["home_live"] and sent[0][1]["progress"] == 20  # only the big one
    w.tick()
    assert len(sent) == 1  # nothing changed
    items[0]["progress"] = .3
    w.tick()
    assert len(sent) == 1  # changed, but within a minute
    clock[0] = 61
    w.tick()
    assert len(sent) == 2 and sent[-1][1]["progress"] == 30

    # both finish: the big one leaves the lock screen, each says it's done once
    for i in items:
        i.update(state="done", progress=1, finished=10 ** 10)
    assert w.tick() is False
    assert [e for e, _ in sent[2:]] == ["home_live", "home_notify", "home_notify"], sent[2:]
    assert sent[2][1] == {"tag": f"torrent-{H1[:8]}", "end": True}
    assert "big.iso" in sent[3][1]["message"] and "downloads/" in sent[3][1]["message"]
    assert scans == [1]  # Jellyfin told once for the two that finished together
    n = len(sent)
    w.tick()
    assert len(sent) == n and scans == [1]  # never twice

    # a restart doesn't announce what was already done
    w2 = torrents.Watch(lambda *a: None, T(), fire=lambda e, d: sent.append((e, d)), scan=lambda: scans.append(2))
    w2.tick()
    assert len(sent) == n

    # behind the VPN: qBittorrent follows gluetun's forwarded port, again after each reconnect
    with tempfile.TemporaryDirectory() as d:
        pf, ports = Path(d) / "forwarded_port", []
        T.listen_on = lambda self, p: ports.append(p)
        T.connection = lambda self: "firewalled"
        vpn = {"up": True, "country": "Switzerland"}
        w3 = torrents.Watch(lambda e, s, a: reported.append((e, s, a)), T(), fire=lambda *a: None,
                            port_file=Path(d) / "none" / "forwarded_port", vpn=lambda **k: vpn)
        w3.tick()
        assert reported[-1][2]["vpn"] is None  # no VPN here
        w3.port_file = pf
        w3.tick()
        assert ports == [] and reported[-1][2]["vpn"] == vpn
        pf.write_text("51234")
        w3.tick(), w3.tick()
        assert ports == [51234]
        os.utime(pf, (1, 1))  # gluetun wrote it again (reconnected), same number
        w3.tick()
        assert ports == [51234, 51234]

    # qBittorrent down: reported once as unavailable
    T.down, before = True, len(reported)
    w.tick(), w.tick()
    assert len(reported) == before + 1 and reported[-1][1] == "unavailable"
    print("watch OK")


def test_vpn_status():
    base = torrents.gluetun_url()
    answers = {f"{base}/v1/vpn/status": {"status": "running"},
               f"{base}/v1/publicip/ip": {"public_ip": "203.0.113.9", "country": "Switzerland"}}
    get = lambda url: answers[url]
    assert torrents.vpn_status(get, "connected") == {"up": True, "country": "Switzerland"}
    assert torrents.vpn_status(get, "disconnected")["up"] is False  # qBittorrent cut off: the tunnel dropped
    answers[f"{base}/v1/vpn/status"] = {"status": "stopped"}
    assert torrents.vpn_status(get) == {"up": False, "country": None}
    def refused(url):
        raise torrents.urllib.error.URLError("refused")
    assert torrents.vpn_status(refused) == {"up": False, "country": None}  # gluetun down
    print("vpn status OK")


def main():
    test_parsing()
    with tempfile.TemporaryDirectory() as d:
        test_client_and_api(Path(d))
    test_watch()
    test_vpn_status()


if __name__ == "__main__":
    main()
