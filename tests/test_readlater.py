"""Read later: what's fetched (never the home network), how an article is split for the voice, and an article's life
from the share sheet to Done, against a fake web page and a fake Piper.

Run: .venv/bin/python -m tests.test_readlater
"""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest import mock

import readlater.__main__ as rl

PAGE = "<html><head><title>Slow mornings</title><meta property='og:site_name' content='The Quiet'></head><body>" \
       "<nav>Home | News | Sport</nav><article><h1>Slow mornings</h1>" + \
       "".join(f"<p>Paragraph {i}: the kettle ticks as it cools, and the street outside is not awake yet. "
               f"Nothing needs doing for another hour, which is the whole point of getting up early.</p>" for i in range(8)) + \
       "</article><footer>Cookies</footer></body></html>"


def run():
    for bad in ("http://192.168.0.1/", "http://localhost:8123/api", "http://10.0.0.5/x", "file:///etc/passwd",
                "ftp://example.org/", "http://[::1]/", "not a link"):
        try:
            rl.public_url(bad)
        except rl.Refused:
            continue
        raise AssertionError(f"fetched {bad}")
    with mock.patch("socket.getaddrinfo", return_value=[(None, None, None, None, ("93.184.215.14", 443))]):
        assert rl.public_url(" https://example.org/a ") == "https://example.org/a"
    with mock.patch("socket.getaddrinfo", return_value=[(None, None, None, None, ("192.168.0.88", 80))]):
        try:
            rl.public_url("http://looks-public.example/")  # a public name that resolves inward
            raise AssertionError("followed a name to the LAN")
        except rl.Refused:
            pass

    a = rl.extract(PAGE, "https://quiet.example/slow")
    assert a["title"] == "Slow mornings" and len(a["paragraphs"]) == 8, a
    assert not any("Cookies" in p or "Sport" in p for p in a["paragraphs"]), "only the article"
    try:
        rl.extract("<html><body><p>Subscribe to read.</p></body></html>", "https://x.example/")
        raise AssertionError("an empty page made an article")
    except rl.Refused:
        pass

    long = "One sentence here. " * 200
    pieces = rl.chunks(["Short.", long, "Last."], size=300)
    assert all(len(p) <= 300 for p in pieces) and pieces[0].startswith("Short.") and pieces[-1].endswith("Last.")
    assert " ".join(pieces).replace("\n", " ").split() == ("Short. " + long + " Last.").split(), "nothing lost or reordered"
    assert rl.trim(["a" * 10, "b" * 10, "c" * 10], limit=25) == ["a" * 10, "b" * 10]
    assert rl.spoken({"title": "T", "site": "S", "paragraphs": ["p"]}) == ["T. From S.", "p"]

    asyncio.run(scenario())
    print("read later ok")


async def scenario():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        reports, notes, said = [], [], []

        async def speak(text):
            said.append(text)
            return b"\x01\x00" * 2205, 22050  # 0.1 s

        lib = rl.Library(lambda e, s, a: reports.append((e, s, a)), lambda t, m: notes.append(m),
                         out=tmp / "www", index=tmp / "index.json", get=lambda url: (PAGE, url), speak=speak, now=lambda: 1000)
        with mock.patch("shutil.which", return_value=None):  # no lame here: a WAV
            await lib.handle({"action": "add", "url": "https://quiet.example/slow"})
            it = lib.items[0]
            assert reports[-1][1] == "1" and reports[-1][2]["items"][0]["status"] == "fetching", "listed at once"
            await lib.process(lib.work.get_nowait())
            assert it["status"] == "ready" and it["title"] == "Slow mornings" and it["minutes"] == 1
            assert said[0].startswith("Slow mornings. From ") and any("Paragraph 7" in s for s in said)
            text = json.loads((tmp / "www" / f"{it['file']}.json").read_text())
            assert text["paragraphs"][0].startswith("Paragraph 0") and text["url"] == "https://quiet.example/slow"
            assert it["audio"] == f"/local/read/{it['file']}.wav" and (tmp / "www" / f"{it['file']}.wav").exists()
            assert it["audio_s"] >= 0 and "Ready: Slow mornings" in notes[-1]
            shown = reports[-1][2]["items"][0]
            assert "file" not in shown and shown["text"].endswith(".json"), "the sensor names the files by their URLs"

            await lib.handle({"action": "add", "url": "https://quiet.example/slow"})
            assert len(lib.items) == 1 and lib.work.empty(), "sent twice: not read twice"

            lib.get = lambda url: (_ for _ in ()).throw(rl.Refused("The page answered 404."))
            await lib.handle({"action": "add", "url": "https://quiet.example/gone"})
            await lib.process(lib.work.get_nowait())
            assert lib.items[0]["status"] == "failed" and "404" in notes[-1]
            assert reports[-1][1] == "1", "a failed one isn't counted"

            again = rl.Library(lambda *a: None, lambda *a: None, out=tmp / "www", index=tmp / "index.json")
            assert [i["id"] for i in again.items] == [i["id"] for i in lib.items], "kept across a restart"

            await lib.handle({"action": "done", "id": it["id"]})
            assert lib.find(it["id"]) is None and not list((tmp / "www").glob(f"{it['file']}*")), "Done removes its files"

            lib.get = lambda url: (PAGE, url)
            for i in range(rl.KEEP + 2):
                lib.add(f"https://quiet.example/{i}")
            assert len(lib.items) == rl.KEEP


if __name__ == "__main__":
    run()
