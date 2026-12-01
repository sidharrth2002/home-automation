"""Read later on the TV: send an article from the phone, then read it (or listen to it) on the TV or in the Hub.

The phone's share sheet runs the "Read later" shortcut (`python -m readlater shortcut`), which posts the page's URL to
a Home Assistant webhook (its id a secret, like the widget's); the webhook automation fires `home_read_later`
{action: add, url}, as does script.read_later from the Hub. This service then:

- fetches the page and keeps only the article (trafilatura), written to HA's www/read/ under a random name as JSON
  {title, site, url, paragraphs}: the TV app and the Hub show it as a calm reader;
- reads it aloud with the voice assistant's Piper (Wyoming, on this machine) into an MP3 next to it (lame), so
  Listen works on the TV and the phone;
- reports sensor.read_later (state: how many; items: newest first) through core, and tells the phone when it's
  ready (the home_notify event).

{action: done, id} removes an article and its files. Only public http(s) pages are fetched: never an address on the
home network, whatever the link says (anyone holding the webhook could otherwise make this box fetch LAN pages).
Run by ./home up, on the server (it needs Piper).

  python -m readlater                     the service
  python -m readlater add <url>           read one now (prints what it found; nothing is saved)
  python -m readlater shortcut            the signed share-sheet shortcut, into data/widget/shortcuts/ (macOS)
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import plistlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

import requests

import telemetry

import websockets

from core import client as core
from common.env import load_env
from common.ha import HA

log = logging.getLogger("readlater")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "homeassistant" / "config" / "www" / "read"  # served at /local/read/
INDEX = ROOT / "data" / "read_later.json"
EVENT = "home_read_later"
SENSOR = "sensor.read_later"
KEEP = 25  # articles kept; the oldest go when there are more
MAX_BYTES = 5_000_000  # a page bigger than this isn't an article
MAX_CHARS = 60_000  # about an hour read aloud
CHUNK = 1200  # characters per call to Piper: progress as it goes, and no one call takes long
WPM = 220  # reading speed, for "8 min"
PIPER = ("127.0.0.1", 10200)  # the voice assistant's Piper (docker-compose profile voice)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"


class Refused(Exception):
    """A link this won't fetch, or a page with no article in it: said to the person as it is."""


# ── fetching ──

def public_url(url: str) -> str:
    """The URL, if it's an http(s) page on the public internet; Refused if not (a LAN address, localhost, a file)."""
    url = (url or "").strip()
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Refused("That isn't a web link.")
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        raise Refused(f"Couldn't find {u.hostname}.")
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not ip.is_global:
            raise Refused("That link points inside the home network.")
    return url


def fetch(url: str) -> tuple[bytes, str]:
    """The page's HTML (bytes: the extractor works out the encoding) and where it ended up. Each redirect is checked
    again (a public link can redirect inward)."""
    for _ in range(6):
        r = requests.get(public_url(url), headers={"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"},
                         timeout=20, allow_redirects=False, stream=True)
        if r.is_redirect:
            url = urllib.parse.urljoin(url, r.headers["location"])
            continue
        if r.status_code >= 400:
            raise Refused(f"The page answered {r.status_code}.")
        body = r.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(body) > MAX_BYTES:
            raise Refused("That page is too big to be an article.")
        return body, url
    raise Refused("Too many redirects.")


def extract(html: bytes | str, url: str) -> dict:
    """The article: {title, site, image, paragraphs}. Refused when there's no article to speak of (a paywall, an app
    that draws its page with JavaScript)."""
    import trafilatura
    for kw in ({}, {"favor_recall": True}):  # then more generously, for pages laid out the old way
        raw = trafilatura.extract(html, url=url, output_format="json", with_metadata=True, include_comments=False,
                                  include_tables=False, **kw)
        found = json.loads(raw) if raw else {}
        paragraphs = [p for p in (" ".join(p.split()) for p in (found.get("text") or "").split("\n")) if p]
        if sum(len(p.split()) for p in paragraphs) >= 80:
            break
    else:
        raise Refused("Couldn't find an article on that page (paywalled, or drawn by JavaScript?).")
    site = found.get("sitename") or (urllib.parse.urlparse(url).hostname or "").removeprefix("www.")
    title = (found.get("title") or site or "Untitled").strip()
    if paragraphs[0].casefold() == title.casefold():  # the headline, again: shown and said once
        paragraphs = paragraphs[1:]
    return {"title": title, "site": site, "image": found.get("image"), "paragraphs": trim(paragraphs)}


def trim(paragraphs: list[str], limit: int = MAX_CHARS) -> list[str]:
    out, n = [], 0
    for p in paragraphs:
        if n + len(p) > limit:
            break
        out.append(p)
        n += len(p)
    return out


# ── reading aloud ──

def chunks(paragraphs: list[str], size: int = CHUNK) -> list[str]:
    """Paragraphs grouped into calls of about `size` characters (a long paragraph is split at its sentences)."""
    out, cur = [], ""
    for p in paragraphs:
        parts = [p] if len(p) <= size else re.split(r"(?<=[.!?])\s+", p)
        for part in parts:
            if cur and len(cur) + len(part) > size:
                out.append(cur)
                cur = ""
            cur = f"{cur}\n{part}" if cur else part
    return out + ([cur] if cur else [])


async def piper(text: str) -> tuple[bytes, int]:
    """One piece of text read by Piper over Wyoming: 16-bit mono PCM and its sample rate."""
    reader, writer = await asyncio.open_connection(*PIPER)
    try:
        writer.write((json.dumps({"type": "synthesize", "data": {"text": text}}) + "\n").encode())
        await writer.drain()
        pcm, rate = bytearray(), 22050
        while True:
            head = json.loads(await asyncio.wait_for(reader.readline(), 120))
            data = head.get("data") or {}
            if head.get("data_length"):
                data.update(json.loads(await reader.readexactly(head["data_length"])))
            payload = await reader.readexactly(head["payload_length"]) if head.get("payload_length") else b""
            if head["type"] in ("audio-start", "audio-chunk"):
                rate = data.get("rate", rate)
            if head["type"] == "audio-chunk":
                pcm += payload
            elif head["type"] == "audio-stop":
                return bytes(pcm), rate
    finally:
        writer.close()


async def record(pieces: list[str], path: Path, speak=piper, progress=lambda done: None) -> float:
    """Every piece read aloud, one after another, into an MP3 at `path` (a WAV where lame isn't installed).
    Returns its length in seconds."""
    import wave
    tmp, frames, out = path.with_suffix(".part"), 0, None
    try:
        for i, piece in enumerate(pieces):
            audio, rate = await speak(piece)
            audio += bytes(int(rate * 0.45) * 2)  # a breath between paragraphs
            if out is None:  # the rate is Piper's, known once it has spoken: start the file then, and stream into it
                if shutil.which("lame"):
                    out = await asyncio.create_subprocess_exec(
                        "lame", "--quiet", "-r", "-s", f"{rate / 1000:g}", "--bitwidth", "16", "--signed",
                        "--little-endian", "-m", "m", "-b", "48", "-", str(tmp), stdin=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL)  # its warning that raw stdin may not seek: it doesn't need to
                else:
                    out = wave.open(str(tmp), "wb")
                    out.setnchannels(1), out.setsampwidth(2), out.setframerate(rate)
            if isinstance(out, wave.Wave_write):
                out.writeframes(audio)
            else:
                out.stdin.write(audio)
                await out.stdin.drain()
            frames += len(audio) // 2
            progress((i + 1) / len(pieces))
    finally:
        if isinstance(out, wave.Wave_write):
            out.close()
        elif out is not None:
            out.stdin.close()
            if await out.wait():
                raise RuntimeError("lame failed")
    tmp.replace(path)
    return frames / rate


def spoken(article: dict) -> list[str]:
    """What's read aloud: the title and where it's from, then the article."""
    intro = f"{article['title']}." + (f" From {article['site']}." if article.get("site") else "")
    return [intro, *article["paragraphs"]]


# ── the list ──

class Library:
    """The articles (data/read_later.json), their files, and sensor.read_later. The outside world comes in as
    callables, so tests can fake it."""

    def __init__(self, report, notify, out: Path = OUT, index: Path = INDEX, get=fetch, speak=piper, now=time.time):
        self.report, self.notify, self.out, self.index, self.get, self.speak, self.now = \
            report, notify, out, index, get, speak, now
        try:
            self.items: list[dict] = json.loads(index.read_text())
        except (OSError, ValueError):
            self.items = []
        self.work: asyncio.Queue = asyncio.Queue()

    def publish(self):
        shown = [{k: it.get(k) for k in ("id", "title", "site", "image", "minutes", "added", "status", "text", "audio",
                                         "audio_s", "error", "url")} for it in self.items]
        self.report(SENSOR, str(sum(it["status"] != "failed" for it in self.items)),
                    {"friendly_name": "Read later", "icon": "mdi:book-open-variant", "items": shown})

    def save(self):
        self.index.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items))
        tmp.replace(self.index)

    def find(self, id_: str) -> dict | None:
        return next((it for it in self.items if it["id"] == id_), None)

    def add(self, url: str, title: str | None = None):
        url = (url or "").strip()
        if not url:
            return
        same = next((it for it in self.items if it.get("url") == url and it["status"] != "failed"), None)
        if same:  # sent twice: to the top again, not done twice
            self.items.remove(same)
            self.items.insert(0, same)
        else:
            it = {"id": secrets.token_hex(4), "url": url, "title": title or url, "site": urllib.parse.urlparse(url).hostname,
                  "added": int(self.now()), "status": "fetching", "file": secrets.token_urlsafe(18)}
            self.items.insert(0, it)
            for old in self.items[KEEP:]:
                self.remove(old)
            self.work.put_nowait(it["id"])
        self.save()
        self.publish()

    def remove(self, it: dict):
        if it in self.items:
            self.items.remove(it)
        for ext in (".json", ".mp3", ".wav", ".part"):
            (self.out / f"{it['file']}{ext}").unlink(missing_ok=True)

    def done(self, id_: str):
        it = self.find(id_)
        if it:
            self.remove(it)
            self.save()
            self.publish()

    def resume(self):
        """After a restart: carry on with whatever wasn't finished."""
        for it in self.items:
            if it["status"] == "fetching" or (it["status"] == "ready" and not it.get("audio")):
                self.work.put_nowait(it["id"])

    async def process(self, id_: str):
        it = self.find(id_)
        if not it:
            return
        try:
            if it["status"] == "fetching":
                html, final = await asyncio.to_thread(self.get, it["url"])
                article = await asyncio.to_thread(extract, html, final)
                self.out.mkdir(parents=True, exist_ok=True)
                (self.out / f"{it['file']}.json").write_text(json.dumps({**article, "url": final}))
                words = sum(len(p.split()) for p in article["paragraphs"])
                it.update(title=article["title"], site=article["site"], image=article.get("image"), status="ready",
                          minutes=max(1, round(words / WPM)), text=f"/local/read/{it['file']}.json")
                self.save()
                self.publish()
            else:
                article = json.loads((self.out / f"{it['file']}.json").read_text())
            mp3 = self.out / f"{it['file']}{'.mp3' if shutil.which('lame') else '.wav'}"
            seconds = await record(chunks(spoken(article)), mp3, self.speak)
            if not self.find(id_):  # removed while it was being read aloud
                return mp3.unlink(missing_ok=True)
            it.update(audio=f"/local/read/{mp3.name}", audio_s=round(seconds))
            self.save()
            self.publish()
            self.notify("Read later", f"Ready: {it['title']} · {it['minutes']} min to read, {round(seconds / 60)} to listen")
        except Refused as e:
            self.fail(it, str(e))
        except Exception as e:
            log.exception("couldn't read %s", it["url"])
            if it["status"] == "ready":  # the text is there; only the voice failed
                it["error"] = "Couldn't read it aloud."
                self.save()
                self.publish()
            else:
                self.fail(it, f"Couldn't fetch it ({type(e).__name__}).")

    def fail(self, it: dict, why: str):
        it.update(status="failed", error=why)
        self.save()
        self.publish()
        self.notify("Read later", f"{why} {it['url']}")

    async def handle(self, data: dict):
        if data.get("action") == "done":
            self.done(str(data.get("id") or ""))
        elif data.get("action", "add") == "add":
            self.add(str(data.get("url") or ""), data.get("title") or None)

    async def run(self):
        while True:
            await self.process(await self.work.get())


# ── the phone's shortcut ──

def webhook_id() -> str:
    """The share sheet's webhook: unguessable, from the widget's key (so it's the same wherever apply runs)."""
    from widget.__main__ import key
    return "readlater-" + hmac.new(key().encode(), b"action:read_later", hashlib.sha256).hexdigest()[:32]


def automation_config() -> dict:
    """The webhook automation, built here rather than stored in the repo because its id is a secret (apply pushes it).
    Not LAN-only: the phone shares from anywhere."""
    return {
        "id": "read_later_share", "alias": "Read later: from the phone's share sheet", "mode": "queued", "max": 10,
        "description": "The iPhone's Read later shortcut posts {url} here; the readlater service fetches it and reads it aloud.",
        "triggers": [{"trigger": "webhook", "webhook_id": webhook_id(), "allowed_methods": ["POST"], "local_only": False}],
        "actions": [{"event": EVENT, "event_data": {"action": "add", "url": "{{ trigger.json.url | default('') }}"}}],
    }


def shortcut_plist(base: str) -> dict:
    """Share sheet → POST {"url": the shared link} to the webhook → a quiet "Saved" notification."""
    token = lambda: {"Value": {"string": "￼", "attachmentsByRange": {"{0, 1}": {"Type": "ExtensionInput"}}},
                     "WFSerializationType": "WFTextTokenString"}
    text = lambda s: {"Value": {"string": s}, "WFSerializationType": "WFTextTokenString"}
    return {
        "WFWorkflowActions": [
            {"WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
             "WFWorkflowActionParameters": {
                 "WFURL": f"{base}/api/webhook/{webhook_id()}", "WFHTTPMethod": "POST", "WFHTTPBodyType": "JSON",
                 "Advanced": True, "ShowHeaders": False,
                 "WFJSONValues": {"Value": {"WFDictionaryFieldValueItems": [
                     {"WFItemType": 0, "WFKey": text("url"), "WFValue": token()}]},
                     "WFSerializationType": "WFDictionaryFieldValue"}}},
            {"WFWorkflowActionIdentifier": "is.workflow.actions.notification",
             "WFWorkflowActionParameters": {"WFNotificationActionTitle": "Read later",
                                            "WFNotificationActionBody": "Saved for the TV", "WFNotificationActionSound": False}},
        ],
        "WFWorkflowClientVersion": "2700.0.1",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 463140863, "WFWorkflowIconGlyphNumber": 59511},
        "WFWorkflowImportQuestions": [],
        "WFWorkflowInputContentItemClasses": ["WFURLContentItem", "WFSafariWebPageContentItem"],
        "WFWorkflowTypes": ["ActionExtension"],
    }


def make_shortcut() -> Path:
    """Signed, into the git-ignored data/widget/shortcuts/ (it holds the secret webhook address)."""
    from widget.__main__ import SHORTCUT_OUT
    base = os.environ.get("PUBLIC_URL", "").rstrip("/")
    if not base:
        raise SystemExit("PUBLIC_URL isn't set in .env: the shortcut needs the address the phone reaches from anywhere")
    SHORTCUT_OUT.mkdir(parents=True, exist_ok=True)
    signed = SHORTCUT_OUT / "Read later.shortcut"
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "Read later.shortcut"
        raw.write_bytes(plistlib.dumps(shortcut_plist(base), fmt=plistlib.FMT_BINARY))
        done = subprocess.run(["shortcuts", "sign", "--mode", "anyone", "--input", str(raw), "--output", str(signed)],
                              capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(f"couldn't sign it: {(done.stderr or done.stdout).strip()}")
    signed.chmod(0o600)
    return signed


# ── the service ──

async def main():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    telemetry.setup("readlater")
    token = os.environ["TOKEN"]
    await asyncio.to_thread(core.ready, 120)  # started alongside the core
    ha_ref: dict = {}

    def report_now(entity, state, attrs):
        try:
            core.report(entity, state, attrs)
        except OSError as e:
            log.warning("couldn't report %s: %s", entity, e)

    def report(entity, state, attrs):  # from async code: off the event loop, never blocking it
        asyncio.get_running_loop().run_in_executor(None, report_now, entity, state, attrs)

    def notify(title, message):
        if ha_ref.get("ha"):
            asyncio.create_task(ha_ref["ha"].call(type="fire_event", event_type="home_notify",
                                                  event_data={"title": title, "message": message, "tag": "read_later"}))

    lib = Library(report, notify)
    lib.resume()
    lib.publish()
    asyncio.create_task(lib.run())
    backoff = 1
    while True:
        try:
            ha = await HA.connect(token)
            ha_ref["ha"] = ha
            pump = asyncio.create_task(listen(ha, lib))
            await ha.call(type="subscribe_events", event_type=EVENT)
            log.info("listening for %s", EVENT)
            backoff = 1
            await pump
        except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
            log.warning("Home Assistant connection lost (%s); retrying in %ds", e, backoff)
        except Exception:
            log.exception("readlater error; reconnecting in %ds", backoff)
        ha_ref.pop("ha", None)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


async def listen(ha: HA, lib: Library):
    async for event in ha.events():
        if event.get("event_type") == EVENT:
            await lib.handle(event.get("data") or {})


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        asyncio.run(main())
    elif args[0] == "add" and len(args) == 2:
        load_env()
        a = extract(*fetch(args[1]))
        print(f"{a['title']} ({a['site']}): {len(a['paragraphs'])} paragraphs, "
              f"{sum(len(p.split()) for p in a['paragraphs'])} words\n\n" + "\n\n".join(a["paragraphs"][:3]))
    elif args[0] == "shortcut":
        load_env()
        print(f"made {make_shortcut()}\nAirDrop it to the iPhone and tap Add Shortcut; it's then under Share in Safari and other apps.")
    else:
        raise SystemExit(__doc__)
