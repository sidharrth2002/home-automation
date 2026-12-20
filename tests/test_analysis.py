"""Offline checks of the analysis + show pipeline on a synthetic track with known answers.

Run: .venv/bin/python -m tests.test_analysis
"""
import numpy as np

from music_sync.analysis import HOP, SR, Analyzer
from music_sync.show import Show, daylight

BPM = 128
BEAT = 60 / BPM
DURATION = 30.0
BREAK = (12.0, 18.0)  # breakdown: kicks/hats stop, chord gets quiet; drop lands at 18s


def synth(seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(DURATION * SR)) / SR
    out = np.zeros_like(t)
    kicks = []
    for k in np.arange(0.5, DURATION, BEAT):
        if BREAK[0] <= k < BREAK[1]:
            continue
        kicks.append(k)
        i = int(k * SR)
        n = min(int(0.8 * SR), len(out) - i)  # long enough that the decay never truncates into a click
        tt = np.arange(n) / SR
        f = 50 + 70 * np.exp(-tt / 0.03)  # pitch-dropping kick
        out[i:i + n] += 0.8 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.12)
        j = int((k + BEAT / 2) * SR)  # off-beat hat
        m = int(0.04 * SR)
        hat = np.diff(rng.standard_normal(m + 1)) * np.exp(-np.arange(m) / SR / 0.01)
        out[j:j + m] += 0.15 * hat[: len(out[j:j + m])]
    chord = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 261.63, 329.63, 440.0, 523.25))
    level = np.where((t >= BREAK[0]) & (t < BREAK[1]), 0.02, 0.06)
    out += level * chord
    return (out / np.max(np.abs(out)) * 0.7).astype(np.float32), np.array(kicks)


def run():
    audio, kicks = synth()
    a, show = Analyzer(), Show(2)
    show.latency_ms = 0  # compare predicted beats against the true kick times
    beats, onsets, drops, frames, bpms = [], {"bass": [], "mid": [], "high": []}, [], [], []
    for i in range(len(audio) // HOP):
        now = (i + 1) * HOP / SR
        f = a.process(audio[i * HOP:(i + 1) * HOP], now)
        for o in f.onsets:
            onsets[o.band].append(o.t)
        if f.drop:
            drops.append(now)
        if a.tempo.locked:
            beats.extend(a.tempo.due(now, 0.0))
            bpms.append((now, a.tempo.bpm))
        frames.append((f, show.update(f, a.tempo, now)))
    return a, kicks, beats, onsets, drops, frames, bpms


def main():
    a, kicks, beats, onsets, drops, frames, bpms = run()
    late = [b for t, b in bpms if t > 8 and not (BREAK[0] < t < BREAK[1] + 4)]
    bpm = float(np.median(late))
    print(f"tempo: {bpm:.1f} BPM (true {BPM}), confidence {a.tempo.confidence:.2f}")
    assert abs(bpm - BPM) < 2, bpm

    hop_s = HOP / SR
    def matched(times, refs, tol):
        return np.mean([np.min(np.abs(refs - x)) < tol for x in times]) if len(times) else 0.0

    bass_hit = matched(kicks, np.array(onsets["bass"]), 2 * hop_s)
    print(f"kick recall: {bass_hit:.0%} of {len(kicks)} kicks, {len(onsets['bass'])} bass onsets")
    assert bass_hit > 0.9

    steady = np.array([b for b in beats if 8 < b < BREAK[0] or b > BREAK[1] + 4])
    err = np.array([np.min(np.abs(kicks - b)) for b in steady])
    print(f"predicted-beat error: median {np.median(err) * 1000:.0f} ms, p90 {np.percentile(err, 90) * 1000:.0f} ms "
          f"over {len(steady)} beats")
    assert np.median(err) < 0.03

    print(f"drops at: {[round(d, 2) for d in drops]} (true {BREAK[1]})")
    first_kick = kicks[kicks >= BREAK[1]][0]
    assert len(drops) == 1 and abs(drops[0] - first_kick) < 0.1, (drops, first_kick)

    hues = [f.hue for f, _ in frames if f.t > 6]
    print(f"hue (A minor): {np.mean(hues):.3f} ± {np.std(hues):.3f}, clarity {frames[-1][0].clarity:.2f}")
    assert np.std(hues) < 0.05

    dims = np.array([[p["dimming"] for p in out if "dimming" in p] for _, out in frames if len(out) == 2 and "r" in out[0]])
    print(f"dimming range: {dims.min()}..{dims.max()}, both bulbs differ in hue: "
          f"{frames[-1][1][0]['r'], frames[-1][1][0]['g'], frames[-1][1][0]['b']} vs "
          f"{frames[-1][1][1]['r'], frames[-1][1][1]['g'], frames[-1][1][1]['b']}")
    assert dims.min() >= 10 and dims.max() >= 85
    print("OK")


def test_tv():
    """TV mode must stay dim, warm white and slow: no RGB colour, no flashes, no visible steps."""
    audio, _ = synth()
    a, show = Analyzer(), Show(2)
    show.mode = "tv"
    dims, temps, prev, max_step = [], [], None, 0
    for i in range(len(audio) // HOP):
        now = (i + 1) * HOP / SR
        out = show.update(a.process(audio[i * HOP:(i + 1) * HOP], now), a.tempo, now)
        assert all("r" not in p for p in out), "TV mode must never send RGB colour"
        if now > 5:  # after the fade-in
            d = out[0]["dimming"]
            dims.append(d)
            temps.append(out[0]["temp"])
            max_step = max(max_step, abs(d - prev)) if prev is not None else 0
            prev = d
    print(f"TV: dimming {min(dims)}..{max(dims)}%, {min(temps)}..{max(temps)}K, max step {max_step}% per hop")
    assert min(dims) >= 10 and max(dims) <= 23 and max_step <= 1
    print("TV OK")


def test_tv_daylight():
    """By day the side lamps are off and the strips at their dimmest; after dark it's the usual subtle glow; the
    change fades, and the lamps don't flick on and off when the light hovers at dusk."""
    assert daylight(-18) == 0 and daylight(None) == 0 and daylight(30) == 1
    assert daylight(30, 100) == 0.5 and 0 < daylight(0) < 1
    assert daylight(30, 0, lux=100) == 0 and daylight(-10, 0, lux=20000) == 1  # the light outside wins
    assert 0 < daylight(None, None, lux=1900) < 1
    audio, _ = synth()

    def run(level, changes=()):
        """Two lamps (outputs 0, 1) and a strip (2). Returns per-hop (lamp frame, strip dimming) after 5 s."""
        a, show = Analyzer(), Show(3)
        show.mode, show.daylight, show.tv_lamps = "tv", level, {0, 1}
        out = []
        for i in range(len(audio) // HOP):
            now = (i + 1) * HOP / SR
            for at, to in changes:
                if now >= at:
                    show.daylight = to
            frames = show.update(a.process(audio[i * HOP:(i + 1) * HOP], now), a.tempo, now)
            assert frames[0] == frames[1]
            if now > 5:
                out.append((frames[0], frames[2]["dimming"]))
        return out

    night = run(0.0)
    assert all(l["state"] and l["dimming"] <= 23 for l, _ in night) and max(d for _, d in night) <= 23
    day = run(1.0)
    assert all(l == {"state": False} for l, _ in day), "lamps off by day"
    assert max(d for _, d in day) <= 18, "strip dim by day"
    import music_sync.show as show_mod
    tau, show_mod.TV_DAY_TAU_S = show_mod.TV_DAY_TAU_S, 2.0  # the real fade takes ~a minute; the clip is shorter
    try:
        dusk = run(1.0, [(10, 0.0)])
        hover = run(1.0, [(8, 0.45), (12, 0.55), (16, 0.4), (20, 0.5)])
    finally:
        show_mod.TV_DAY_TAU_S = tau
    assert dusk[0][0] == {"state": False} and dusk[-1][0]["state"] is True, "lamps come back as it gets dark"
    steps = [abs(b[1] - a[1]) for a, b in zip(dusk, dusk[1:])]
    assert max(steps) <= 1, "a daylight change fades, never jumps"
    # light hovering around the switch point (between on at 0.3 and off at 0.5): no flicking
    switches = sum(1 for a, b in zip(hover, hover[1:]) if (a[0]["state"]) != (b[0]["state"]))
    assert switches == 0, f"lamps flicked {switches} times"
    print(f"TV daylight: night strip {min(d for _, d in night)}..{max(d for _, d in night)}%, "
          f"day strip {min(d for _, d in day)}..{max(d for _, d in day)}%, lamps off by day")
    print("TV daylight OK")


def _png(fill):
    import io
    from PIL import Image
    a = np.zeros((200, 200, 3), np.uint8)
    fill(a)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, "PNG")
    return buf.getvalue()


def test_palette():
    """Vivid colours are kept, black/grey dropped, a split background merged, a grey cover gives nothing."""
    import colorsys
    from music_sync import palette

    def cover(a):
        a[:] = (20, 40, 200)
        a[:, 140:] = (250, 140, 20)
        a[:30] = (5, 5, 5)
    hues = [round(s.h, 2) for s in palette.extract(_png(cover))]
    print(f"palette blue/orange/black: {hues}")
    assert len(hues) == 2 and abs(hues[0] - 0.65) < 0.03 and abs(hues[1] - 0.09) < 0.03

    def muted(a):  # a sage background in slightly different shades, plus a small red box
        for i, shade in enumerate((200, 180, 160, 140, 120)):
            a[i * 40:(i + 1) * 40] = (shade - 15, shade, shade - 30)
        a[:40, 150:] = (170, 40, 40)
    sw = palette.extract(_png(muted))
    print(f"palette muted sage + red: {[(s.hex, round(s.share, 2)) for s in sw]}")
    assert len(sw) == 2 and sw[0].share > 0.8 and 0.15 < sw[0].h < 0.3

    assert palette.extract(_png(lambda a: a.__setitem__(slice(None), (128, 128, 128)))) == []

    show = Show(2)
    show.palette = palette.extract(_png(cover))
    tempo = type("T", (), {"period": 0.5, "locked": False, "due": lambda self, now, lead: []})()
    frame = lambda t: type("F", (), {"onsets": [], "drop": False, "loudness": 0.5, "hue": 0.0, "rms": 0.1,
                                     "bands": {"bass": 0.5}})()
    hue_of = lambda p: round(colorsys.rgb_to_hsv(p["r"] / 255, p["g"] / 255, p["b"] / 255)[0], 2)
    first = [hue_of(p) for p in show.update(frame(0), tempo, 0.0)]
    for i in range(4):
        show._beat(1.0, 0.1 * i)
    rotated = [hue_of(p) for p in show.update(frame(1), tempo, 1.0)]
    print(f"bulb hues before/after a bar: {first} -> {rotated}")
    assert first[0] != first[1] and rotated == first[::-1]
    print("palette OK")


def test_pause():
    """Pausing mid-song: once the tempo is locked the show beats on predictions, which must stop with the music."""
    audio, _ = synth()
    a, show = Analyzer(), Show(2)
    show.mode = "party"
    now = 0.0
    for i in range(len(audio) // HOP):
        now = (i + 1) * HOP / SR
        show.update(a.process(audio[i * HOP:(i + 1) * HOP], now), a.tempo, now)
    assert a.tempo.locked
    dims = []
    for i in range(int(4 * SR / HOP)):
        now += HOP / SR
        out = show.update(a.process(np.zeros(HOP, np.float32), now), a.tempo, now)
        if i * HOP / SR > 1.5:
            dims.append(max(p["dimming"] for p in out))
    print(f"paused: dimming {min(dims)}..{max(dims)}% after 1.5 s")
    assert max(dims) <= 15, "the lights settle when the music stops"
    print("pause OK")


if __name__ == "__main__":
    main()
    test_tv()
    test_tv_daylight()
    test_palette()
    test_pause()
