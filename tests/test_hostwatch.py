"""The Server tab's feed: secrets masked before a line leaves, levels, times, the journal, the backlog.

Run: .venv/bin/python -m tests.test_hostwatch
"""
import json
from datetime import datetime

from hostwatch.__main__ import BACKLOG, Feed, journal_line, level_of, make_line, redact, stamp_of


def run():
    fake_key = "Ab3" * 12  # made up: letters of both cases and digits, like a real key
    assert "Ab3Ab3" not in redact(f"loaded key {fake_key}")
    assert redact("Authorization: Bearer abc.def-123456") == "Authorization: Bearer •••"
    assert redact("POST /hook?token=s3cr3tvalue&x=1") == "POST /hook?token=•••&x=1"
    assert redact('{"password": "hunter22", "user": "sid"}') == '{"password": "•••", "user": "sid"}'
    assert "notmyreal" not in redact("psk=notmyrealpassword")
    assert "•••jwt•••" in redact("got eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV")
    assert redact("deadbeef" * 5) == "•••", "long hex (API keys, ids) is masked"
    path = "/usr/lib/python3/dist-packages/homeassistant/components/websocket_api/commands_and_more"
    assert redact(f"File {path}, line 12") == f"File {path}, line 12", "paths and words survive"
    assert redact("monkey: banana") == "monkey: banana"

    assert level_of("2026-11-29 21:04:05 ERROR core: boom") == "error"
    assert level_of("Traceback (most recent call last):") == "error"
    assert level_of("WARNING (MainThread) [x] slow") == "warn"
    assert level_of("INFO all fine") == "info"
    assert level_of("connected") == "info"
    assert level_of("WARNING core.worker: task 118 failed; retrying") == "warn", "the stated level wins"
    assert level_of("INFO core.worker: task 118 failed for good") == "info"
    assert level_of("upload failed") == "error"

    t = stamp_of("2026-11-29 21:04:05,123 INFO x", 0)
    assert t == datetime(2026, 11, 29, 21, 4, 5).timestamp()
    assert stamp_of("no time here", 42.0) == 42.0
    line = make_line("core", "\x1b[32mINFO\x1b[0m hello " + "x" * 1000)
    assert line[1] == "core" and line[2] == "info" and line[3].startswith("INFO hello") and len(line[3]) == 400

    rec = {"MESSAGE": "Started foo.service", "PRIORITY": "6", "SYSLOG_IDENTIFIER": "systemd",
           "__REALTIME_TIMESTAMP": "1764450000000000"}
    assert journal_line(json.dumps(rec)) == [1764450000.0, "systemd", "info", "Started foo.service"]
    assert journal_line(json.dumps({**rec, "PRIORITY": "3"}))[2] == "error"
    assert journal_line(json.dumps({**rec, "MESSAGE": [1, 2]})) is None, "binary messages come as byte lists"
    assert journal_line("not json") is None

    f = Feed()
    f.seed([[2, "a", "info", "second"], [1, "a", "info", "first"]])
    assert [l[3] for l in f.backlog()] == ["first", "second"] and f.take() == [], "seeded lines are backlog only"
    f.add([3, "a", "info", "third"])
    f.add([4, "a", "info", ""])
    assert [l[3] for l in f.take()] == ["third"] and f.take() == []
    for i in range(1000):
        f.add([i, "a", "info", str(i)])
    assert len(f.backlog()) == BACKLOG and f.backlog()[-1][3] == "999"
    # a job's log for the Hub's panel: the end of it on open, then only what's new; only that job's own folder
    import tempfile
    from pathlib import Path
    import hostwatch.__main__ as hw
    with tempfile.TemporaryDirectory() as d:
        hw.TASKS = Path(d)
        j = hw.JobLog("7")
        assert j.read(True) == ([], True), "no output yet"
        (Path(d) / "7").mkdir()
        log = Path(d) / "7" / "output.log"
        log.write_text("checking shop\nnot yet\n")
        lines, missing = j.read(True)
        assert not missing and [l[3] for l in lines] == ["checking shop", "not yet"] and lines[0][1] == "job"
        assert j.read(False) == ([], False)
        with log.open("a") as f:
            f.write("ERROR timeout\n")
        lines, _ = j.read(False)
        assert [l[3] for l in lines] == ["ERROR timeout"] and lines[0][2] == "error"
        log.write_text("x" * (hw.JOB_BACKLOG_BYTES + 50) + "\nlast line\n")
        lines, _ = j.read(True)
        assert [l[3] for l in lines] == ["last line"], "a long log: its end, from a whole line"
        try:
            hw.JobLog("../../etc")
            raise AssertionError("a path got through")
        except ValueError:
            pass
    # a removed container (a finished job, docker run --rm): followed once, then left alone, and its error not shown
    import asyncio
    import time as _t
    feed, runs = Feed(), []
    gone = ["sh", "-c", "echo x >> /dev/null; echo 'Error response from daemon: No such container: job-1'"]
    started = _t.monotonic()
    asyncio.run(asyncio.wait_for(hw.follow_command(feed, "job-1", gone), 5))  # returns: no 10 s retry loop
    assert _t.monotonic() - started < 3 and not feed.take(), "a gone container ends quietly"
    print("hostwatch ok")


if __name__ == "__main__":
    run()
