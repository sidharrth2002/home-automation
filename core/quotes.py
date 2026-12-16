"""The screensaver's quotes: the household's own list, kept here (document screen/quotes) rather than in the public
repo, so friends' in-jokes stay private and go into the backup with everything else.

GET/PUT /v1/quotes reads and replaces the list; the publisher mirrors it to sensor.screensaver_quotes {quotes:
[[text, by], ...]}, which the Hub's screensaver and the TV's read. An empty list means "the built-in ones": the Hub's
curated QUOTES (frontend/hub/app.js).
"""
from .db import DB, NotFound

COLLECTION, KEY = "screen", "quotes"
ENTITY = "sensor.screensaver_quotes"


def get(db: DB) -> list[dict]:
    try:
        return db.get_doc(COLLECTION, KEY)["data"].get("quotes", [])
    except NotFound:
        return []


def put(db: DB, quotes: list[dict], by: str) -> list[dict]:
    clean = [{"text": q["text"].strip(), "by": (q.get("by") or "").strip()} for q in quotes if q["text"].strip()]
    db.put_doc(COLLECTION, KEY, {"quotes": clean}, by)
    return clean


def attributes(quotes: list[dict]) -> dict:
    return {"friendly_name": "Screensaver quotes", "icon": "mdi:format-quote-close",
            "quotes": [[q["text"], q["by"]] for q in quotes]}
