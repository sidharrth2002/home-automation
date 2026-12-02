import asyncio
import logging
import os
import sys
from pathlib import Path

import numpy as np

AUDIOTEE = Path(__file__).resolve().parent.parent / "bin" / "audiotee"
HAS_SYSTEM_AUDIO = sys.platform == "darwin" and AUDIOTEE.exists()  # the Mac's own sound; the server has none
SAMPLE_RATE = 44100
CHUNK_S = 0.02
MIC_TARGET_RMS = 0.05
MIC_MAX_GAIN = 40.0
MIC_AGC_TAU_S = 6.0
MIC_NOISE_RMS = 0.0004
# The TV's own far-field mic (tv-app TvMic.kt streams it here): it hears the TV's speakers at about -64 dBFS and
# silence at -89, so it needs more gain than a laptop mic and a lower floor.
TV_PORT = int(os.environ.get("MUSIC_SYNC_TV_PORT", "8797"))
TV_MAX_GAIN = 160.0
TV_NOISE_RMS = 0.00008
TV_GAP_S = 0.5  # no audio from the TV this long: feed silence, so the show settles and the loop goes on

log = logging.getLogger("music_sync")


async def hops(hop):
    """Yield float32 mono arrays of exactly `hop` samples of whatever macOS is playing."""
    proc = await asyncio.create_subprocess_exec(
        str(AUDIOTEE), "--sample-rate", str(SAMPLE_RATE), "--chunk-duration", str(CHUNK_S),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    buf = np.zeros(0, np.float32)
    leftover = b""
    try:
        while data := await proc.stdout.read(16384):
            data = leftover + data
            cut = len(data) - len(data) % 2
            leftover = data[cut:]
            buf = np.concatenate([buf, np.frombuffer(data[:cut], "<i2").astype(np.float32) / 32768])
            while len(buf) >= hop:
                yield buf[:hop]
                buf = buf[hop:]
    finally:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()


async def mic_hops(hop, hold=lambda: False):
    """Yield float32 mono arrays of `hop` samples from the default microphone (e.g. to hear the TV).

    Audio only ever lives in this process's memory; nothing is recorded or sent anywhere. While `hold()` is true
    (the TV is paused) the gain stays where it is, so it doesn't climb on room noise and blast the next song.
    """
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue(maxsize=64)

    def put(block):
        if queue.full():  # never let a stall build latency; drop the oldest block
            queue.get_nowait()
        queue.put_nowait(block)

    def callback(indata, frames, time_info, status):
        loop.call_soon_threadsafe(put, indata[:, 0].copy())

    async def blocks():
        while True:
            yield await queue.get()

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=hop, callback=callback):
        async for block in agc(blocks(), hop, hold, MIC_MAX_GAIN, MIC_NOISE_RMS):
            yield block


async def agc(blocks, hop, hold, max_gain, noise_rms):
    """A slow gain ride, so the room's loudness sits near MIC_TARGET_RMS whatever the input volume or TV volume is:
    a mic across the room hears the TV at ~-55 dBFS (the TV's own mic, ~-64), below the analyser's floor."""
    alpha = 1 - np.exp(-hop / SAMPLE_RATE / MIC_AGC_TAU_S)
    level = None
    async for block in blocks:
        rms = float(np.sqrt(np.mean(block ** 2)))
        if rms > noise_rms and not hold():  # don't let silence (or a pause) pump the gain up
            level = rms if level is None else level + alpha * (rms - level)
        gain = 1.0 if level is None else min(max_gain, max(1.0, MIC_TARGET_RMS / level))
        yield np.clip(block * gain, -1, 1)


class TVFeed:
    """The TV's microphone, streamed by the TV app while music sync is on: raw 16-bit mono PCM at SAMPLE_RATE over a
    plain TCP connection on the home network (TV_PORT). Audio only lives in memory here; nothing is recorded. A new
    connection replaces the old one (the TV app reconnects after a Wi-Fi blip)."""

    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        self.server = None
        self.writer = None

    async def start(self):
        if self.server is None:
            self.server = await asyncio.start_server(self._client, "0.0.0.0", TV_PORT)
            log.info("listening for the TV's microphone on port %d", TV_PORT)

    async def _client(self, reader, writer):
        if self.writer:
            self.writer.close()
        self.writer = writer
        log.info("the TV's microphone connected")
        leftover = b""
        try:
            while data := await reader.read(8192):
                data = leftover + data
                cut = len(data) - len(data) % 2
                leftover = data[cut:]
                if self.queue.full():  # never let a stall build latency: drop the oldest
                    self.queue.get_nowait()
                self.queue.put_nowait(np.frombuffer(data[:cut], "<i2").astype(np.float32) / 32768)
        except (ConnectionError, OSError):
            pass
        finally:
            if self.writer is writer:
                self.writer = None
            writer.close()
            log.info("the TV's microphone disconnected")

    async def hops(self, hop):
        """Exactly `hop` samples at a time; silence while the TV isn't sending."""
        await self.start()
        buf = np.zeros(0, np.float32)
        while True:
            try:
                buf = np.concatenate([buf, await asyncio.wait_for(self.queue.get(), TV_GAP_S)])
            except asyncio.TimeoutError:
                buf = np.zeros(hop, np.float32)
            while len(buf) >= hop:
                yield buf[:hop]
                buf = buf[hop:]


TV_FEED = TVFeed()


async def tv_hops(hop, hold=lambda: False):
    async for block in agc(TV_FEED.hops(hop), hop, hold, TV_MAX_GAIN, TV_NOISE_RMS):
        yield block


def room_hops(hop, hold=lambda: False):
    """What the room sounds like: the TV's own mic on the server (MUSIC_SYNC_MIC=tv), else this machine's mic."""
    return tv_hops(hop, hold) if os.environ.get("MUSIC_SYNC_MIC") == "tv" else mic_hops(hop, hold)
