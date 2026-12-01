"""A running job on the iPhone's lock screen: only jobs someone started, only once they've run a while, at most once a
minute, and one quiet Done/Failed in its place at the end. Also checks the automation file's shape.

Run: .venv/bin/python -m tests.test_live_activities
"""
import json
from pathlib import Path

from core.worker import LIVE_AFTER_S, LIVE_EVERY_S, Live


def run():
    clock = [0.0]
    sent = []
    task = {"id": 7, "kind": "run", "title": "Check PS5 stock", "created_by": "claude"}
    live = Live(task, send=lambda e, d: sent.append((e, d)), now=lambda: clock[0])

    live.update(0.1, "checking 3 shops")
    assert sent == [], "a quick job never shows"
    live.end("done")
    assert sent == [], "and doesn't end with a notification either"

    clock[0] = LIVE_AFTER_S + 1
    live.update(0.1, "checking 3 shops")
    assert sent[-1] == ("home_live", {"tag": "job-7", "title": "Check PS5 stock", "message": "checking 3 shops", "progress": 10})
    clock[0] += 5
    live.update(0.5, "argos: not yet")
    assert len(sent) == 1, "not more than once a minute"
    clock[0] += LIVE_EVERY_S
    live.update(0.5, "argos: not yet")
    assert sent[-1][1]["progress"] == 50
    clock[0] += LIVE_EVERY_S
    live.update(0.5, "argos: not yet")
    assert len(sent) == 2, "nothing new: nothing sent"
    live.update(None, "running: 40 lines of output")
    assert sent[-1][1]["progress"] is None, "no fraction: no bar"

    live.end("failed", "RuntimeError: the site changed")
    assert sent[-2] == ("home_live", {"tag": "job-7", "end": True})
    assert sent[-1][0] == "home_notify" and sent[-1][1]["tag"] == "job-7" and sent[-1][1]["message"].startswith("Failed: RuntimeError")

    for t in ({**task, "created_by": "schedule:ps5"}, {**task, "kind": "photos-look"}):
        quiet = []
        other = Live(t, send=lambda e, d: quiet.append(e), now=lambda: 1000.0)
        other.started = 0
        other.update(0.5, "x")
        other.end("done")
        assert quiet == [], f"{t['kind']} by {t['created_by']} stays off the lock screen"

    broken = Live(task, send=lambda e, d: (_ for _ in ()).throw(OSError("HA restarting")), now=lambda: 100.0)
    broken.started = 0
    broken.update(0.2, "x")  # the phone is a nicety: a failure never reaches the job
    broken.end("done")

    auto = json.loads((Path(__file__).resolve().parent.parent / "homeassistant" / "automations" / "live_activities.json").read_text())
    branches = auto["actions"][0]["choose"]
    assert {t.get("id") for t in auto["triggers"]} == {"sleep", "job"}
    assert all(b["sequence"][0]["action"].startswith("notify.mobile_app_") for b in branches)
    assert sum(b["sequence"][0]["data"]["message"] == "clear_notification" for b in branches) == 2, "both kinds can end"
    print("live activities ok")


if __name__ == "__main__":
    run()
