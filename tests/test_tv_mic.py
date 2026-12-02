"""Music sync hearing the room through the TV's own microphone: the TV app streams raw PCM to the server, which cuts
it into hops, feeds silence when the TV stops sending, rides a gain strong enough for that quiet mic, and takes a
new connection over from an old one.

Run: .venv/bin/python -m tests.test_tv_mic
"""
import asyncio
import socket

import numpy as np

from music_sync import capture

HOP = 512


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def scenario():
    capture.TV_PORT = free_port()
    feed = capture.TVFeed()
    capture.TV_FEED = feed
    hops = capture.tv_hops(HOP)

    first = asyncio.ensure_future(hops.__anext__())
    await asyncio.sleep(0.1)  # the server is up once the first hop is asked for
    _, w = await asyncio.open_connection("127.0.0.1", capture.TV_PORT)
    # a 440 Hz tone at about -64 dBFS, as the TV's mic hears its own speakers
    t = np.arange(capture.SAMPLE_RATE) / capture.SAMPLE_RATE
    tone = (np.sin(2 * np.pi * 440 * t) * 0.0009 * 32768).astype("<i2")
    w.write(tone.tobytes()[:-1])  # an odd byte count: the half sample waits for the next read
    await w.drain()

    got = [await first]
    for _ in range(40):
        got.append(await hops.__anext__())
    assert all(len(h) == HOP for h in got)
    rms = [float(np.sqrt(np.mean(h ** 2))) for h in got]
    assert all(abs(r - capture.MIC_TARGET_RMS) < 0.01 for r in rms), f"lifted to the analyser's level: {rms[:3]}"
    assert 0.0009 * 0.707 * capture.MIC_MAX_GAIN < capture.MIC_TARGET_RMS * 0.6, "a laptop mic's cap couldn't have got there"

    w.close()
    for _ in range(int(capture.SAMPLE_RATE / HOP) + 5):  # drain what was sent, then the silence
        h = await asyncio.wait_for(hops.__anext__(), capture.TV_GAP_S + 1)
    assert not h.any(), "the TV stopped sending: silence, so the show settles"

    _, w2 = await asyncio.open_connection("127.0.0.1", capture.TV_PORT)  # it reconnects after a Wi-Fi blip
    w2.write((np.ones(HOP * 4) * 3000).astype("<i2").tobytes())
    await w2.drain()
    for _ in range(10):
        h = await hops.__anext__()
        if h.any():
            break
    assert h.any(), "a new connection is heard"
    w2.close()
    await hops.aclose()
    feed.server.close()


def run():
    asyncio.run(scenario())
    assert capture.room_hops.__doc__ and "MUSIC_SYNC_MIC" in capture.room_hops.__doc__
    print("tv mic ok")


if __name__ == "__main__":
    run()
