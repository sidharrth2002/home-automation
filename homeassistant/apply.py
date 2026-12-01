"""Push the version-controlled HA config in this folder to Home Assistant: helpers, template sensors,
scripts, automations and the dashboard (in that order, so automations never reference missing entities).

Run: .venv/bin/python -m homeassistant.apply
"""
import asyncio
import hashlib
import json
import os
import shutil
import urllib.request
from pathlib import Path

from common.env import ha_http, load_env
from common.ha import HA

ROOT = Path(__file__).resolve().parent
DASHBOARD = "home-hub"
HUB = "hub"  # folder under /local/
HUB_DASH = "hub-live"  # sidebar URL (HA requires a hyphen)
HUB_SRC = ROOT.parent / "frontend" / "hub"
WWW = ROOT / "config" / "www"  # served by HA at /local/


def deploy_hub():
    """Copy the custom frontend into HA's www folder, stamping a content hash for cache-busting."""
    files = sorted(p for p in HUB_SRC.rglob("*") if p.is_file())
    version = hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()[:10]
    fresh_www = not WWW.exists()
    dest = WWW / HUB
    if dest.exists():
        shutil.rmtree(dest)
    for src in files:
        out = dest / src.relative_to(HUB_SRC)
        out.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in (".html", ".js", ".css"):
            out.write_text(src.read_text().replace("__VERSION__", version))
        else:
            shutil.copy2(src, out)
    (dest / "version.txt").write_text(version)  # index.html (never changes) reads it uncached and goes to hub.html?v=
    print(f"hub: deployed {len(files)} files (v{version})")
    if fresh_www:
        print("hub: created config/www — restart Home Assistant once so it starts serving /local/")
    return version


def rest(token, path, body=None, method="POST"):
    req = urllib.request.Request(f"{ha_http()}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


def apply_template(token, spec, existing_entries):
    """Create a template helper (a sensor, or another `kind` such as a light), or update its options if one with this
    name exists."""
    kind = spec.get("kind", "sensor")
    fields = {k: v for k, v in spec.items() if k not in ("name", "kind") and not k.startswith("_")}
    entry = existing_entries.get(spec["name"])
    if entry:
        flow = rest(token, "/api/config/config_entries/options/flow", {"handler": entry["entry_id"]})
        result = rest(token, f"/api/config/config_entries/options/flow/{flow['flow_id']}", fields)
        action = "updated"
    else:
        flow = rest(token, "/api/config/config_entries/flow", {"handler": "template"})
        flow = rest(token, f"/api/config/config_entries/flow/{flow['flow_id']}", {"next_step_id": kind})
        result = rest(token, f"/api/config/config_entries/flow/{flow['flow_id']}", {"name": spec["name"], **fields})
        action = "created"
    if result.get("type") != "create_entry":
        raise RuntimeError(f"template {spec['name']!r} not {action}: {result.get('errors') or result}")
    print(f"template: {spec['name']} ({action})")


def hub_link() -> str:
    """Where a tapped phone notification goes (automations write __HUB__): the Hub at its full public address, inside
    the web app's scope (manifest: /local/hub/), so iOS opens the Hub saved to the home screen rather than a page in the
    Home Assistant app. The address comes from .env (PUBLIC_URL), never the repo; without it, a path the app opens."""
    base = os.environ.get("PUBLIC_URL", "").rstrip("/")
    return f"{base}/local/hub/index.html?app"


def apply_widget_actions(token):
    """The iPhone widget's tap targets: one webhook automation whose ids are secrets, so it's built from a local key
    rather than stored in the repo."""
    from widget.__main__ import automation_config
    cfg = automation_config()
    rest(token, f"/api/config/automation/config/{cfg['id']}", cfg)
    print("automation: widget_actions")
    from readlater.__main__ import automation_config as read_later  # the share sheet's webhook, the same way
    cfg = read_later()
    rest(token, f"/api/config/automation/config/{cfg['id']}", cfg)
    print("automation: read_later_share")


def ensure_icloud_calendar(token):
    """Add iCloud calendars (CalDAV) once ICLOUD_USERNAME / ICLOUD_APP_PASSWORD are in .env."""
    user, password = os.environ.get("ICLOUD_USERNAME"), os.environ.get("ICLOUD_APP_PASSWORD")
    if not (user and password):
        print("calendar: skipped (set ICLOUD_USERNAME and ICLOUD_APP_PASSWORD in .env)")
        return
    if rest(token, "/api/config/config_entries/entry?domain=caldav", method="GET"):
        print("calendar: iCloud already connected")
        return
    flow = rest(token, "/api/config/config_entries/flow", {"handler": "caldav"})
    result = rest(token, f"/api/config/config_entries/flow/{flow['flow_id']}",
                  {"url": "https://caldav.icloud.com", "username": user, "password": password, "verify_ssl": True})
    if result.get("type") != "create_entry":
        raise RuntimeError(f"iCloud calendar not added: {result.get('errors') or result}")
    print("calendar: iCloud connected")


WYOMING = {"faster-whisper": 10300, "piper": 10200}  # docker-compose.yml's whisper and piper, on this machine


async def apply_pipeline(ha, token):
    """The local voice assistant, once the voice profile is on: Whisper and Piper through Wyoming, then the pipeline
    in voice_pipeline.json, preferred, so the phone's Assist (and any satellite) uses it."""
    if "voice" not in os.environ.get("COMPOSE_PROFILES", "").split(","):
        return
    have = {e["title"] for e in rest(token, "/api/config/config_entries/entry?domain=wyoming", method="GET")}
    for title, port in WYOMING.items():
        if title not in have:
            flow = rest(token, "/api/config/config_entries/flow", {"handler": "wyoming"})
            rest(token, f"/api/config/config_entries/flow/{flow['flow_id']}", {"host": "127.0.0.1", "port": port})
            print(f"voice: {title} added")
            await asyncio.sleep(3)  # its stt./tts. entity appears a moment later
    spec = {k: v for k, v in json.loads((ROOT / "voice_pipeline.json").read_text()).items() if not k.startswith("_")}
    ai = spec.pop("ai")
    if "ai" in os.environ.get("COMPOSE_PROFILES", "").split(","):
        await apply_ai(token, ai)
        spec["conversation_engine"] = ai["engine"]
    pipelines = (await ha.call(type="assist_pipeline/pipeline/list"))["pipelines"]
    mine = next((p for p in pipelines if p["name"] == spec["name"]), None)
    if mine:
        await ha.call(type="assist_pipeline/pipeline/update", pipeline_id=mine["id"], **spec)
    else:
        mine = await ha.call(type="assist_pipeline/pipeline/create", **spec)
    await ha.call(type="assist_pipeline/pipeline/set_preferred", pipeline_id=mine["id"])
    print(f"voice: pipeline \"{spec['name']}\" preferred ({spec['conversation_engine']})")


async def apply_ai(token, ai):
    """Ollama (docker-compose profile ai) and its conversation agent: created once, then left to the UI."""
    ollama = rest(token, "/api/config/config_entries/entry?domain=ollama", method="GET")
    if not ollama:  # docker-compose.yml's ollama, on this machine
        flow = rest(token, "/api/config/config_entries/flow", {"handler": "ollama"})
        rest(token, f"/api/config/config_entries/flow/{flow['flow_id']}", {"url": "http://127.0.0.1:11434"})
        ollama = rest(token, "/api/config/config_entries/entry?domain=ollama", method="GET")
        print("voice: Ollama added")
    if not ollama[0].get("num_subentries"):
        flow = rest(token, "/api/config/config_entries/subentries/flow", {"handler": [ollama[0]["entry_id"], "conversation"]})
        rest(token, f"/api/config/config_entries/subentries/flow/{flow['flow_id']}",
             {k: v for k, v in ai.items() if k != "engine"})
        print(f"voice: agent {ai['name']} ({ai['model']}) created")
        await asyncio.sleep(3)


async def apply_voice(ha):
    """Names, aliases and exposure for Assist and the MCP server (what Claude can control)."""
    spec = json.loads((ROOT / "voice.json").read_text())
    registry = {e["entity_id"] for e in await ha.call(type="config/entity_registry/list")}
    for eid, update in spec["names"].items():
        if eid in registry:
            await ha.call(type="config/entity_registry/update", entity_id=eid, **update)
    ids = [e for e in [*spec["names"], *spec["expose"]] if e in registry]
    await ha.call(type="homeassistant/expose_entity", assistants=["conversation"], entity_ids=ids, should_expose=True)
    print(f"voice: {len(ids)} entities exposed")


async def main():
    load_env()
    if os.environ.get("HOME_DOCKER") == "0":  # a Mac pointed at the server (server/use-server): HA's config lives there
        raise SystemExit("Home Assistant runs on the server, and so does its config folder: run this there\n"
                         "  ssh <user>@<server> 'cd home-automation && git pull && .venv/bin/python -m homeassistant.apply'")
    token = os.environ["TOKEN"]
    ha = await HA.connect(token)
    pump = asyncio.create_task(_drain(ha))

    states = {s["entity_id"] for s in await ha.call(type="get_states")}
    for helper in json.loads((ROOT / "helpers.json").read_text()):
        if helper["entity_id"] not in states:
            await ha.call(type=f"{helper['entity_id'].split('.')[0]}/create", **helper["create"])
            print(f"helper: {helper['entity_id']} (created)")

    entries = {e["title"]: e for e in rest(token, "/api/config/config_entries/entry?domain=template", method="GET")}
    for f in sorted((ROOT / "templates").glob("*.json")):
        apply_template(token, json.loads(f.read_text()), entries)

    ensure_icloud_calendar(token)

    for kind in ("script", "automation"):
        for f in sorted((ROOT / f"{kind}s").glob("*.json")):
            rest(token, f"/api/config/{kind}/config/{f.stem}", json.loads(f.read_text().replace("__HUB__", hub_link())))
            print(f"{kind}: {f.stem}")

    apply_widget_actions(token)
    await apply_voice(ha)
    await apply_pipeline(ha, token)

    existing = {d["url_path"] for d in await ha.call(type="lovelace/dashboards/list")}
    if DASHBOARD not in existing:
        await ha.call(type="lovelace/dashboards/create", url_path=DASHBOARD, title="Home",
                      icon="mdi:home-variant", show_in_sidebar=True, require_admin=False, mode="storage")
    await ha.call(type="lovelace/config/save", url_path=DASHBOARD,
                  config=json.loads((ROOT / "dashboards" / "home.json").read_text()))
    print(f"dashboard: {ha_http()}/{DASHBOARD}/home")

    version = deploy_hub()
    if HUB_DASH not in existing:
        await ha.call(type="lovelace/dashboards/create", url_path=HUB_DASH, title="Hub",
                      icon="mdi:creation", show_in_sidebar=True, require_admin=False, mode="storage")
    # A "Webpage" dashboard: HA renders the page full-bleed in its own frame, same origin as the login.
    await ha.call(type="lovelace/config/save", url_path=HUB_DASH,
                  config={"strategy": {"type": "iframe", "url": f"/local/{HUB}/hub.html?v={version}"}})
    print(f"hub: {ha_http()}/{HUB_DASH}  (or full-screen: {ha_http()}/local/{HUB}/index.html)")
    pump.cancel()
    await ha.ws.close()


async def _drain(ha):
    async for _ in ha.events():
        pass


if __name__ == "__main__":
    asyncio.run(main())
