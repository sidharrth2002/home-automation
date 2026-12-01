"""Photo picking, on made-up records (no photos, no network): people first, never a solo selfie, variety."""
import random
from datetime import date

from photos import __main__ as ph


def rec(name, faces=0, me=False, largest=0.02, focal=6.8, day="2024-11-03", sharp=500, bright=120, landscape=True,
        make="Apple", w=4032, h=3024):
    return {"name": name, "folder": "/drive/root:/Pictures/Camera Roll/2024/11", "taken": f"{day}T12:00:00Z", "make": make,
            "focal": focal, "w": w, "h": h, "size": 1,
            "look": {"ok": True, "faces": faces, "me": me, "largest_face": largest, "sharpness": sharp,
                     "brightness": bright, "landscape": landscape}}


def run():
    today = date(2026, 11, 2)
    # metadata filter: screenshots, saved images (no camera) and small images are never looked at
    assert ph.worth_a_look(rec("IMG_1.HEIC"))
    assert not ph.worth_a_look(rec("Screenshot 2024.png"))
    assert not ph.worth_a_look(rec("IMG-2024-WA0001.jpg", make=None))
    assert not ph.worth_a_look(rec("small.jpg", w=800, h=600))
    assert ph.worth_a_look(rec("selfie.HEIC", focal=2.2)), "selfies are looked at; whether they're kept depends on who's in them"

    # scoring: you with people > people > a plain good photo; solo selfies and close-ups never
    with_me = ph.score(rec("a", faces=3, me=True))
    people = ph.score(rec("b", faces=3))
    plain = ph.score(rec("c", faces=0))
    assert with_me > people > plain > 0
    assert ph.score(rec("solo selfie", faces=1, focal=2.2, largest=0.2)) == 0
    assert ph.score(rec("group selfie", faces=4, focal=2.2, largest=0.08, me=True)) >= with_me - 0.01
    assert ph.score(rec("close-up", faces=1, largest=0.15)) == 0
    assert ph.score(rec("blurry", faces=3, sharp=20)) == 0
    assert ph.score(rec("dark", faces=3, bright=10)) == 0
    assert ph.score(rec("portrait", faces=4, me=True, landscape=False)) == 0, "landscape only"
    assert ph.score({"name": "unlooked", "look": None}) == 0

    # picking: at most two from one day, a share from this month in past years, nothing that scored zero
    index = {"items": {}}
    for i in range(30):
        index["items"][f"party{i}"] = rec(f"p{i}", faces=4, me=True, day="2024-11-03")  # one big night out
    for i in range(30):
        index["items"][f"trip{i}"] = rec(f"t{i}", faces=3, day=f"2023-0{1 + i % 9}-{10 + i % 18}")
    for i in range(10):
        index["items"][f"selfie{i}"] = rec(f"s{i}", faces=1, focal=2.2, largest=0.2, day=f"2025-11-{10 + i}")
    chosen = ph.pick(index, today, n=12, rng=random.Random(1))
    assert len(chosen) == 12
    assert sum(1 for c in chosen if c.startswith("party")) <= ph.MAX_PER_DAY, "one event mustn't take over the frame"
    assert not any(c.startswith("selfie") for c in chosen), "solo selfies are never picked"
    index["shown"] = chosen
    again = ph.pick(index, today, n=12, rng=random.Random(2))
    fresh = [c for c in again if c not in chosen]
    assert len(fresh) >= min(12, sum(1 for i in index["items"] if ph.score(index["items"][i]) > 0) - 12), \
        "a new set prefers photos that weren't just showing"

    assert ph.label(date(2024, 11, 3), today) == "November 2024 · 2 years ago"
    assert ph.label(date(2023, 5, 1), today) == "May 2023"
    print("photo picking OK")

    # the core's media columns and back
    r = rec("IMG_9.HEIC", faces=2)
    sent = ph.to_core("abc", r)
    assert sent["id"] == "abc" and sent["camera"] == "Apple" and sent["width"] == 4032 and "look" not in sent
    back = ph.from_core({**sent, "analysis": r["look"]})
    assert back == r

    # looking: saves as it goes (in batches), reports progress, stops when cancelled
    class Graph:
        def thumbnail(self, item_id, size):
            return b"jpeg"

    class Faces:
        def analyse(self, jpeg):
            return {"ok": True, "faces": 2}

    index = {"items": {f"p{i}": {**rec(f"p{i}"), "look": None} for i in range(60)}}
    saved, seen = [], []
    n = ph.look_at_batch(Graph(), Faces(), index, today, budget=55, save=lambda looks: saved.append(dict(looks)),
                         progress=lambda f, m: seen.append(f))
    assert n == 55 and [len(s) for s in saved] == [25, 25, 5] and seen[-1] == 1.0
    assert sum(1 for r in index["items"].values() if r["look"]) == 55
    stop = iter([False] * 10 + [True] * 100)
    saved.clear()
    assert ph.look_at_batch(Graph(), Faces(), index, today, save=lambda looks: saved.append(looks),
                            cancelled=lambda: next(stop)) == 5 and [len(s) for s in saved] == [5]
    print("photo looking OK")

    # guest mode: an unknown switch (HA restarting) is "don't know", never "off"
    real = ph._state
    try:
        for state, want in (({"state": "on"}, True), ({"state": "off"}, False), (None, False)):
            ph._state = lambda e, s=state: s
            assert ph.guest_switch() is want
        for state in ({"state": "unavailable"}, {"state": "unknown"}):
            ph._state = lambda e, s=state: s
            try:
                ph.guest_switch()
                raise AssertionError("an unknown switch must not read as off")
            except OSError:
                pass
            assert ph.guest_on() is False  # publishing still falls back to showing mine
    finally:
        ph._state = real
    print("guest switch OK")
    read_only()


def read_only():
    """The OneDrive library must never be changed: guard the code paths that could."""
    import ast
    from pathlib import Path
    root = Path(ph.__file__).parent
    for f in root.glob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "Request" and f.name == "graph.py":
                kws = {k.arg for k in node.keywords}
                assert not {"method", "data"} & kws and len(node.args) == 1, f"graph.py may only make GET requests ({kws})"
            if isinstance(node, ast.List) and node.elts and getattr(node.elts[0], "value", None) == "rclone":
                cmd = [getattr(e, "value", "?") for e in node.elts[1:3]]
                assert cmd[0] == "about" or cmd == ["config", "dump"] or cmd == ["config", "show"], \
                    f"{f.name}: rclone {' '.join(map(str, cmd))} isn't on the read-only list"
        assert "CloudStorage" not in f.read_text(), f"{f.name} mustn't touch the OneDrive sync folder"
    from core import worker
    assert {"Bash(rclone:*)", "Bash(rm:*)"} <= set(worker.AGENT_DENY)
    assert any("CloudStorage" in d and d.startswith("Write(") for d in worker.AGENT_DENY)
    print("OneDrive read-only guards OK")

    # OneDrive once a day: at REFRESH_HOUR, and a restart doesn't pull again
    import tempfile
    from datetime import datetime
    from pathlib import Path
    saved = ph.LAST_REFRESH
    with tempfile.TemporaryDirectory() as d:
        ph.LAST_REFRESH = Path(d) / "last_refresh"
        assert ph.refresh_due(datetime(2026, 11, 30, 1)), "never pulled: now"
        ph.LAST_REFRESH.write_text("2026-11-29")
        assert not ph.refresh_due(datetime(2026, 11, 30, ph.REFRESH_HOUR - 1, 59)), "not before the hour"
        assert ph.refresh_due(datetime(2026, 11, 30, ph.REFRESH_HOUR)), "the next day, at the hour"
        ph.LAST_REFRESH.write_text("2026-11-30")
        assert not ph.refresh_due(datetime(2026, 11, 30, 23)), "already today (a restart): no second pull"
    ph.LAST_REFRESH = saved
    print("once a day OK")

    # on this day: photos from today's date in past years come first, captioned so
    import random
    day = date(2026, 12, 1)
    idx = {"items": {}}
    for i in range(40):
        idx["items"][f"other{i}"] = rec(f"o{i}.HEIC", faces=3, day=f"2025-0{1 + i % 8}-{10 + i % 15}")
    idx["items"]["otd1"] = rec("otd1.HEIC", faces=0, day="2023-12-01")       # exactly this day, 3 years ago
    idx["items"]["otd2"] = rec("otd2.HEIC", faces=3, day="2024-11-30")       # a day either side
    idx["items"]["thisyear"] = rec("now.HEIC", faces=3, day="2026-12-01")    # today itself isn't a memory
    chosen = ph.pick(idx, day, n=20, rng=random.Random(3))
    assert set(chosen[:2]) == {"otd1", "otd2"}, f"on this day first: {chosen[:3]}"
    assert ph.label(date(2023, 12, 1), day) == "On this day · 2023 · 3 years ago"
    assert ph.label(date(2025, 12, 1), day) == "On this day · 2025 · 1 year ago"
    assert ph.label(date(2024, 12, 15), day) == "December 2024 · 2 years ago", "the same month, another day"
    assert ph.near_date(date(2024, 2, 29), date(2026, 2, 28)) and not ph.near_date(date(2024, 12, 5), day)
    print("on this day OK")


if __name__ == "__main__":
    run()
