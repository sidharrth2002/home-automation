"""Music sync hearing the TV: the TV app streams framed PCM to the server, its own sound ("p", playback capture) or
its microphone ("m"). The server cuts it into hops, lifts only the quiet microphone, passes the TV's own sound
through as it is, feeds silence when the TV stops sending, and takes a new connection over from an old one.

Run: .venv/bin/python -m tests.test_tv_mic
"""
import asyncio
import socket

import numpy as np

from music_sync import capture

HOP = 512
CHUNK = capture.SAMPLE_RATE // 50  # the TV sends 20 ms frames


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def frames(src: str, samples: np.ndarray) -> bytes:
    out = b""
    for i in range(0, len(samples), CHUNK):
        part = samples[i:i + CHUNK].astype("<i2")
        out += src.encode() + len(part).to_bytes(2, "little") + part.tobytes()
    return out


def tone(amplitude: float, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(capture.SAMPLE_RATE * seconds)) / capture.SAMPLE_RATE
    return np.sin(2 * np.pi * 440 * t) * amplitude * 32768


async def take(hops, n):
    return [await asyncio.wait_for(hops.__anext__(), capture.TV_GAP_S + 1) for _ in range(n)]


def rms(h):
    return float(np.sqrt(np.mean(h ** 2)))


async def scenario():
    capture.TV_PORT = free_port()
    feed = capture.TVFeed()
    hops = feed.hops(HOP)
    first = asyncio.ensure_future(hops.__anext__())
    await asyncio.sleep(0.1)  # the server is up once the first hop is asked for
    _, w = await asyncio.open_connection("127.0.0.1", capture.TV_PORT)

    # the microphone, hearing the TV at about -64 dBFS: lifted to the analyser's level
    data = frames("m", tone(0.0009))
    w.write(data[:1000]); await w.drain(); await asyncio.sleep(0.05)  # a frame split across reads
    w.write(data[1000:]); await w.drain()
    got = [await first] + await take(hops, 40)
    assert all(len(h) == HOP for h in got)
    assert all(abs(rms(h) - capture.MIC_TARGET_RMS) < 0.01 for h in got), [round(rms(h), 4) for h in got[:3]]
    assert feed.source == "m"

    # the TV's own sound: clean and loud already, so passed through untouched
    await take(hops, int(capture.SAMPLE_RATE / HOP) - 40)  # what's left of the mic second
    w.write(frames("p", tone(0.12))); await w.drain()
    loud = await take(hops, 20)
    assert all(abs(rms(h) - 0.12 * 0.707) < 0.01 for h in loud), [round(rms(h), 4) for h in loud[:3]]
    assert feed.source == "p"

    w.close()
    for h in await take(hops, int(capture.SAMPLE_RATE / HOP) + 5):  # drain, then the silence
        pass
    assert not h.any() and feed.source is None, "the TV stopped sending: silence, so the show settles"

    _, w2 = await asyncio.open_connection("127.0.0.1", capture.TV_PORT)  # it reconnects after a Wi-Fi blip
    w2.write(frames("p", tone(0.1, 0.2))); await w2.drain()
    heard = await take(hops, 10)
    assert any(h.any() for h in heard), "a new connection is heard"
    w2.close()
    await hops.aclose()
    feed.server.close()


def run():
    asyncio.run(scenario())
    print("tv mic ok")


if __name__ == "__main__":
    run()
