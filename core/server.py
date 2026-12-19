"""The HTTP API (FastAPI). Interactive docs at /docs and the OpenAPI schema at /openapi.json, so a client (another
Claude session, a script) can read exactly what each call takes.

Every route but /v1/health needs "Authorization: Bearer <token>". Every token reads everything; writes are limited
to its scopes ("doc/<collection>/<key>" (the quotes: "doc/screen/quotes"), "portfolio/<source>", "price/<instrument>", "live/<entity>", "media/<source>", "torrent/*", or "*"). Document writes take
"If-Match: <version>" and fail with 409 if the document has moved on.
"""
import logging
from pathlib import Path
from datetime import date
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import finance, live, media, portfolio, quotes, tasks
from . import torrents as torrents_mod
from .db import DB, Conflict, Forbidden, NotFound, Principal

log = logging.getLogger("core.server")


class Status(BaseModel):
    status: str = Field(pattern="^(ok|paused)$")
    paused_reason: str | None = None


class NewTask(BaseModel):
    kind: str = Field(description="what runs it: 'agent' (a headless Claude Code session), or a built-in like 'revalue'")
    title: str = Field(min_length=1, max_length=200)
    input: dict[str, Any] | None = Field(None, description="for 'agent': {prompt, dirs?, tools?, model?, timeout_min?}")
    priority: int = 0
    delay_s: float = Field(0, ge=0)
    max_attempts: int = Field(1, ge=1, le=10)


class Claim(BaseModel):
    worker: str
    kinds: list[str]


class Beat(BaseModel):
    worker: str
    progress: float | None = Field(None, ge=0, le=1)
    message: str | None = None
    events: list[str] | None = None


class Finish(BaseModel):
    worker: str
    result: Any = None
    error: str | None = None
    cancelled: bool = False


class Schedule(BaseModel):
    kind: str
    title: str
    every_s: int = Field(ge=60)
    input: dict[str, Any] | None = None
    enabled: bool = True


class Price(BaseModel):
    day: date
    price_gbp: float = Field(gt=0)
    source: str = "manual"
    name: str | None = None


def _version(if_match: str | None) -> int | None:
    if if_match is None:
        return None
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise HTTPException(400, "If-Match must be a version number") from None


class LiveState(BaseModel):
    state: Any = Field(description="what Home Assistant shows as the entity's state (at most 255 characters there)")
    attributes: dict[str, Any] = {}


class MediaItem(BaseModel):
    id: str = Field(description="the item's id in its source")
    name: str
    folder: str | None = None
    taken_at: str | None = None
    camera: str | None = None
    focal_mm: float | None = None
    width: int | None = None
    height: int | None = None
    bytes: int | None = None


class Cursor(BaseModel):
    key: str
    value: str


class MediaBatch(BaseModel):
    items: list[MediaItem] = Field([], max_length=5000)
    deleted: list[str] = Field([], max_length=5000)
    cursor: Cursor | None = Field(None, description="where the source's listing got to, saved with the batch")


class Analysis(BaseModel):
    results: dict[str, dict[str, Any]] = Field(description="analyser result by item id", max_length=5000)


class Shown(BaseModel):
    ids: list[str] = Field(max_length=500)


class NewTorrent(BaseModel):
    url: str = Field(max_length=8000, description="a magnet link, an http(s) link to a .torrent file, or archive:<id> "
                                                  "(an Internet Archive item, from GET /v1/torrents/archive)")
    folder: str = Field("downloads", description="downloads (default), movies or shows: where it ends up")


class Quote(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    by: str = Field("", max_length=60, description="who said it")


class Quotes(BaseModel):
    quotes: list[Quote] = Field(max_length=500, description="an empty list brings back the built-in ones")


WORKSPACES = Path(__file__).resolve().parent.parent / "data" / "tasks"  # the worker's (core/worker.py)


def create_app(db: DB, admin_token: str, health=lambda: {}, on_live=lambda entity: None,
               workspaces: Path = WORKSPACES, torrents=None) -> FastAPI:
    app = FastAPI(title="Home core", version="1", description=__doc__)
    bearer = HTTPBearer(auto_error=False)

    def who(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
        p = db.authenticate(cred.credentials if cred else "", admin_token)
        if not p:
            raise HTTPException(401, "missing or unknown token")
        return p

    for exc, status in ((NotFound, 404), (Conflict, 409), (Forbidden, 403), (ValueError, 400)):
        def handler(request: Request, e: Exception, status=status):
            detail = f"not found: {e.args[0]}" if isinstance(e, NotFound) else str(e)
            return JSONResponse({"detail": detail}, status_code=status)
        app.add_exception_handler(exc, handler)

    @app.get("/v1/health", tags=["meta"])
    def get_health():
        return {"ok": True, "schema": db.schema_version, **health()}

    @app.get("/v1/me", tags=["meta"])
    def me(p: Principal = Depends(who)):
        return {"name": p.name, "writes": p.scopes}

    @app.get("/v1/changes", tags=["meta"], summary="The change feed; waits up to `wait` s for something new")
    def changes(since: int = 0, wait: float = Query(0, ge=0, le=60), p: Principal = Depends(who)):
        items = db.changes_since(since, wait=wait)
        return {"seq": items[-1]["seq"] if items else since, "changes": items}

    @app.get("/v1/audit", tags=["meta"], summary="Who changed what, newest first")
    def audit(entity: str | None = None, key: str | None = None, limit: int = Query(100, ge=1, le=1000),
              p: Principal = Depends(who)):
        return {"items": db.audit_trail(entity, key, limit)}

    # -- general app state ---------------------------------------------------------
    @app.get("/v1/state", tags=["state"])
    def collections(p: Principal = Depends(who)):
        return {"collections": db.collections()}

    @app.get("/v1/state/{collection}", tags=["state"])
    def list_docs(collection: str, p: Principal = Depends(who)):
        return {"items": db.list_docs(collection)}

    @app.get("/v1/state/{collection}/{key}", tags=["state"])
    def get_doc(collection: str, key: str, p: Principal = Depends(who)):
        return db.get_doc(collection, key)

    @app.get("/v1/state/{collection}/{key}/versions", tags=["state"])
    def doc_versions(collection: str, key: str, limit: int = Query(50, ge=1, le=500), p: Principal = Depends(who)):
        return {"items": db.doc_versions(collection, key, limit)}

    @app.put("/v1/state/{collection}/{key}", tags=["state"], summary="Replace a document (any JSON)")
    def put_doc(collection: str, key: str, body: Any = Body(...), if_match: str | None = Header(None),
                p: Principal = Depends(who)):
        p.check(f"doc/{collection}/{key}")
        return db.put_doc(collection, key, body, p.name, _version(if_match))

    @app.patch("/v1/state/{collection}/{key}", tags=["state"], summary="Merge top-level fields; null removes one")
    def patch_doc(collection: str, key: str, body: dict[str, Any] = Body(...), if_match: str | None = Header(None),
                  p: Principal = Depends(who)):
        p.check(f"doc/{collection}/{key}")
        try:
            cur = db.get_doc(collection, key)
        except NotFound:
            cur = {"data": {}, "version": 0}
        if not isinstance(cur["data"], dict):
            raise HTTPException(400, "PATCH only works on object documents")
        merged = {k: v for k, v in {**cur["data"], **body}.items() if v is not None}
        expected = _version(if_match)
        return db.put_doc(collection, key, merged, p.name, cur["version"] if expected is None else expected)

    @app.delete("/v1/state/{collection}/{key}", tags=["state"])
    def delete_doc(collection: str, key: str, if_match: str | None = Header(None), p: Principal = Depends(who)):
        p.check(f"doc/{collection}/{key}")
        db.delete_doc(collection, key, p.name, _version(if_match))
        return {"deleted": f"{collection}/{key}"}

    # -- torrents (core/torrents.py: qBittorrent, LAN-only, behind the core) ------------
    qbt = torrents or torrents_mod.Torrents()

    def qbt_do(fn, *a):
        try:
            return fn(*a)
        except torrents_mod.Unavailable as e:
            raise HTTPException(503, str(e))
        except KeyError as e:
            raise NotFound(f"torrent {e.args[0]}")

    @app.get("/v1/torrents", tags=["torrents"], summary="Every torrent: active first, then the finished ones")
    def list_torrents(p: Principal = Depends(who)):
        return {"items": qbt_do(qbt.list)}

    @app.get("/v1/torrents/archive", tags=["torrents"],
             summary="Search the Internet Archive; add a result with its link (archive:<id>)")
    def search_archive(q: str = Query(..., min_length=2, max_length=200), rows: int = Query(10, ge=1, le=50),
                       p: Principal = Depends(who)):
        try:
            return {"items": torrents_mod.archive_search(q, rows)}
        except OSError as e:
            raise HTTPException(503, f"the Internet Archive isn't answering ({e})")

    @app.get("/v1/torrents/{h}", tags=["torrents"])
    def get_torrent(h: str, p: Principal = Depends(who)):
        return qbt_do(qbt.get, h)

    @app.post("/v1/torrents", tags=["torrents"], summary="Start a download from a magnet or .torrent link")
    def add_torrent(body: NewTorrent, p: Principal = Depends(who)):
        p.check("torrent/add")
        out = qbt_do(qbt.add, body.url, body.folder)
        with db.tx():
            db.audit(p.name, "add", "torrent", out.get("hash") or "link", {"folder": body.folder})
        return out

    @app.post("/v1/torrents/{h}/pause", tags=["torrents"])
    def pause_torrent(h: str, p: Principal = Depends(who)):
        p.check(f"torrent/{h.lower()}")
        qbt_do(qbt.pause, h)
        return {"paused": h}

    @app.post("/v1/torrents/{h}/resume", tags=["torrents"])
    def resume_torrent(h: str, p: Principal = Depends(who)):
        p.check(f"torrent/{h.lower()}")
        qbt_do(qbt.resume, h)
        return {"resumed": h}

    @app.delete("/v1/torrents/{h}", tags=["torrents"], summary="Remove it; files=true deletes what it downloaded too")
    def remove_torrent(h: str, files: bool = False, p: Principal = Depends(who)):
        p.check(f"torrent/{h.lower()}")
        qbt_do(qbt.remove, h, files)
        with db.tx():
            db.audit(p.name, "delete", "torrent", h.lower(), {"files": files})
        return {"removed": h, "files_deleted": files}

    # -- the screensaver's quotes (core/quotes.py) -----------------------------------
    @app.get("/v1/quotes", tags=["screen"], summary="The screensaver's own quotes (the Hub and the TV show them)")
    def get_quotes(p: Principal = Depends(who)):
        return {"quotes": quotes.get(db)}

    @app.put("/v1/quotes", tags=["screen"], summary="Replace the screensaver's quotes; [] means the built-in ones")
    def put_quotes(body: Quotes, p: Principal = Depends(who)):
        p.check(f"doc/{quotes.COLLECTION}/{quotes.KEY}")
        return {"quotes": quotes.put(db, [q.model_dump() for q in body.quotes], p.name)}

    # -- portfolio -----------------------------------------------------------------
    @app.get("/v1/portfolio", tags=["portfolio"], summary="Every source now, plus the merged summary")
    def get_portfolio(p: Principal = Depends(who)):
        sources = finance.current(db)
        total, summary = (portfolio.merge(sources, finance.valuations(db), date.today().isoformat())
                          if sources else (0, {}))
        return {"total": total, "summary": summary, "sources": sources}

    @app.get("/v1/portfolio/priceable", tags=["portfolio"], summary="Manual holdings a price would revalue")
    def get_priceable(p: Principal = Depends(who)):
        return {"items": finance.priceable(db)}

    @app.get("/v1/portfolio/{source}", tags=["portfolio"])
    def get_source(source: str, p: Principal = Depends(who)):
        for s in finance.current(db):
            if s["id"] == source:
                return s
        raise NotFound(f"portfolio/{source}")

    @app.put("/v1/portfolio/{source}", tags=["portfolio"], summary="A source's full current state: a new snapshot")
    def put_source(source: str, body: portfolio.Source, p: Principal = Depends(who)):
        p.check(f"portfolio/{source}")
        return finance.write_snapshot(db, source, body, p.name)

    @app.patch("/v1/portfolio/{source}", tags=["portfolio"], summary="Pause or resume a source")
    def patch_source(source: str, body: Status, p: Principal = Depends(who)):
        p.check(f"portfolio/{source}")
        finance.set_status(db, source, body.status, body.paused_reason, p.name)
        return {"source": source, "status": body.status}

    @app.delete("/v1/portfolio/{source}", tags=["portfolio"], summary="Stop showing a source (snapshots are kept)")
    def delete_source(source: str, p: Principal = Depends(who)):
        p.check(f"portfolio/{source}")
        finance.delete_source(db, source, p.name)
        return {"deleted": f"portfolio/{source}"}

    @app.get("/v1/portfolio/{source}/snapshots", tags=["portfolio"])
    def list_snapshots(source: str, limit: int = Query(50, ge=1, le=1000), p: Principal = Depends(who)):
        return {"items": finance.snapshots(db, source, limit)}

    @app.get("/v1/portfolio/{source}/snapshots/{snapshot_id}", tags=["portfolio"])
    def get_snapshot(source: str, snapshot_id: int, p: Principal = Depends(who)):
        snap = finance.snapshot(db, snapshot_id)
        if snap["source_id"] != source:
            raise NotFound(f"snapshot {snapshot_id} of {source}")
        return snap

    @app.put("/v1/prices/{instrument}", tags=["portfolio"], summary="An instrument's price in GBP on a day")
    def put_price(instrument: str, body: Price, p: Principal = Depends(who)):
        key = instrument.lower()
        p.check(f"price/{key}")
        finance.record_price(db, key, body.name or key, body.day.isoformat(), body.price_gbp, body.source, p.name)
        return {"price": key, "day": body.day.isoformat()}

    @app.get("/v1/valuations", tags=["portfolio"], summary="Daily totals")
    def get_valuations(limit: int = Query(400, ge=1, le=5000), p: Principal = Depends(who)):
        return {"items": [[d, v] for d, v in finance.valuations(db, limit).items()]}

    # -- background tasks ---------------------------------------------------------------
    @app.post("/v1/tasks", tags=["tasks"], summary="Queue a background task")
    def create_task(body: NewTask, p: Principal = Depends(who)):
        p.check(f"task/{body.kind}")
        return tasks.create(db, body.kind, body.title, body.input, by=p.name, priority=body.priority,
                            delay_s=body.delay_s, max_attempts=body.max_attempts)

    @app.get("/v1/tasks", tags=["tasks"])
    def list_tasks(status: str | None = None, limit: int = Query(50, ge=1, le=500), p: Principal = Depends(who)):
        return {"items": tasks.listing(db, status, limit), **tasks.summary(db, 0)}

    @app.get("/v1/tasks/{task_id}", tags=["tasks"], summary="A task with its latest events")
    def get_task(task_id: int, events: int = Query(100, ge=0, le=500), p: Principal = Depends(who)):
        return tasks.get(db, task_id, events)

    # what an agent task wrote (result.md and any files), so a job sent from another machine can be fetched back;
    # only inside that task's own workspace (data/tasks/<id>/, where the worker runs it: the same machine as the core)
    def workspace(task_id: int) -> Path:
        tasks.get(db, task_id)  # 404 for an unknown task
        return (workspaces / str(task_id)).resolve()

    @app.get("/v1/tasks/{task_id}/files", tags=["tasks"], summary="The files an agent task wrote")
    def task_files(task_id: int, p: Principal = Depends(who)):
        work = workspace(task_id)
        files = sorted(str(f.relative_to(work)) for f in work.rglob("*") if f.is_file()) if work.is_dir() else []
        return {"items": [{"path": f, "bytes": (work / f).stat().st_size} for f in files]}

    @app.get("/v1/tasks/{task_id}/files/{path:path}", tags=["tasks"], summary="One file an agent task wrote")
    def task_file(task_id: int, path: str, p: Principal = Depends(who)):
        work = workspace(task_id)
        f = (work / path).resolve()
        if not f.is_relative_to(work) or not f.is_file():
            raise HTTPException(404, "no such file in this task's workspace")
        return FileResponse(f)

    @app.post("/v1/tasks/{task_id}/cancel", tags=["tasks"])
    def cancel_task(task_id: int, p: Principal = Depends(who)):
        p.check(f"task/{tasks.get(db, task_id)['kind']}")
        return tasks.cancel(db, task_id, p.name)

    @app.post("/v1/tasks/claim", tags=["workers"], summary="Workers: lease the next ready task")
    def claim_task(body: Claim, p: Principal = Depends(who)):
        p.check("worker")
        return {"task": tasks.claim(db, body.kinds, body.worker)}

    @app.post("/v1/tasks/{task_id}/heartbeat", tags=["workers"], summary="Workers: renew the lease, report progress")
    def beat(task_id: int, body: Beat, p: Principal = Depends(who)):
        p.check("worker")
        return tasks.heartbeat(db, task_id, body.worker, body.progress, body.message, body.events)

    @app.post("/v1/tasks/{task_id}/finish", tags=["workers"])
    def finish_task(task_id: int, body: Finish, p: Principal = Depends(who)):
        p.check("worker")
        tasks.finish(db, task_id, body.worker, body.result, body.error, body.cancelled)
        return tasks.get(db, task_id)

    @app.get("/v1/schedules", tags=["tasks"])
    def list_schedules(p: Principal = Depends(who)):
        return {"items": tasks.schedules(db)}

    @app.put("/v1/schedules/{name}", tags=["tasks"], summary="Create or change a recurring task")
    def put_schedule(name: str, body: Schedule, p: Principal = Depends(who)):
        p.check(f"schedule/{name}")
        return tasks.set_schedule(db, name, body.kind, body.title, body.every_s, body.input, body.enabled, p.name)

    # -- live entity state ----------------------------------------------------------
    @app.get("/v1/live", tags=["live"], summary="Every entity the services report (attributes with ?attributes=1)")
    def list_live(attributes: bool = False, p: Principal = Depends(who)):
        return {"entities": live.listing(db, attributes)}

    @app.get("/v1/live/{entity}", tags=["live"])
    def get_live(entity: str, p: Principal = Depends(who)):
        return live.get(db, entity)

    @app.put("/v1/live/{entity}", tags=["live"], summary="Report an entity's state; mirrored into Home Assistant")
    def put_live(entity: str, body: LiveState, p: Principal = Depends(who)):
        p.check(f"live/{entity}")
        changed = live.put(db, entity, body.state, body.attributes, p.name)
        if changed:
            on_live(entity)
        return {"entity": entity, "changed": changed}

    @app.delete("/v1/live/{entity}", tags=["live"], summary="Stop keeping an entity (Home Assistant keeps its last "
                                                                "state until it restarts)")
    def delete_live(entity: str, p: Principal = Depends(who)):
        p.check(f"live/{entity}")
        live.delete(db, entity)
        return {"deleted": entity}

    # -- media ------------------------------------------------------------------------
    @app.get("/v1/media/{source}", tags=["media"], summary="Counts, listing cursors and the set shown last")
    def media_summary(source: str, p: Principal = Depends(who)):
        return media.summary(db, source)

    @app.get("/v1/media/{source}/items", tags=["media"],
             summary="A page of items; with `analyser`, each carries its result (`analysed` filters on having one)")
    def media_items(source: str, analyser: str | None = None, analysed: bool | None = None, after: str = "",
                    limit: int = Query(media.PAGE, ge=1, le=media.PAGE), p: Principal = Depends(who)):
        page, nxt = media.items(db, source, analyser, analysed, after, limit)
        return {"items": page, "next": nxt}

    @app.put("/v1/media/{source}/items", tags=["media"], summary="Add, update and remove items (a listing's changes)")
    def media_upsert(source: str, body: MediaBatch, p: Principal = Depends(who)):
        p.check(f"media/{source}")
        return {"changed": media.upsert(db, source, [i.model_dump() for i in body.items], body.deleted,
                                        body.cursor.model_dump() if body.cursor else None, p.name)}

    @app.put("/v1/media/{source}/analysis/{analyser}", tags=["media"], summary="Record what an analyser found")
    def media_analysis(source: str, analyser: str, body: Analysis, p: Principal = Depends(who)):
        p.check(f"media/{source}")
        return {"recorded": media.record_analysis(db, source, analyser, body.results, p.name)}

    @app.post("/v1/media/{source}/shown", tags=["media"], summary="A set went on screen")
    def media_shown(source: str, body: Shown, p: Principal = Depends(who)):
        p.check(f"media/{source}")
        return {"recorded": media.record_shown(db, source, body.ids, p.name)}

    return app
