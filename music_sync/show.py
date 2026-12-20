"""Turns analysis frames into per-bulb colours.

Bulbs alternate roles: even ones follow the beat/kicks, odd ones also catch snares and hats. When the
tempo is locked the show fires on *predicted* beats, `latency_ms` early, so the light lands on the beat
instead of ~100 ms after it; otherwise it reacts to detected kicks/snares. Brightness is a fast-attack,
tempo-scaled decay over a loudness-following floor, and drops get a white flash, a colour jump and a
temporary boost. Predicted beats stop after SILENT_S of silence, so pausing the music doesn't leave
the lights beating to a song that isn't playing. Colour comes from the album-art palette when one is set (bulbs take different swatches
and rotate through them on the beat), otherwise from the music's harmony.
"""
import colorsys
import math

from .analysis import Frame, TempoTracker

PROFILES = {
    "calm": dict(floor=0.3, floor_gain=0.35, depth=0.35, decay=1.2, spread=0.04, hue_tau=5.0, sat=0.85,
                 beat_step=0.0, bar_step=0.0, accent=0.0, flash=False, chase=False, drop_jump=0.15),
    "auto": dict(floor=0.12, floor_gain=0.3, depth=0.85, decay=0.45, spread=0.1, hue_tau=2.0, sat=1.0,
                 beat_step=0.0, bar_step=0.04, accent=0.35, flash=True, chase=False, drop_jump=0.4),
    "party": dict(floor=0.02, floor_gain=0.12, depth=1.0, decay=0.3, spread=0.5, hue_tau=1.0, sat=1.0,
                  beat_step=0.03, bar_step=0.08, accent=0.5, flash=True, chase=True, drop_jump=0.5),
}
PROFILES["calm"]["palette_every"] = 8  # beats between palette rotations
PROFILES["auto"]["palette_every"] = 4
PROFILES["party"]["palette_every"] = 1
PROFILES["tv"] = dict(PROFILES["calm"], hue_tau=5.0)
FLASH_S = 0.12
SILENT_RMS = 0.005  # below this for SILENT_S (a pause, not a quiet bar) the show stops beating and settles
SILENT_S = 0.5

# TV mode is bias lighting, not a show: warm white, dim, and it only ever drifts.
TV_BASE_DIM = 15  # percent, after dark
# In daylight the room needs no help: the side lamps go off and the strips sit at their dimmest. The lamps have a
# gap between going off and coming back on, so clouds passing at dusk don't flick them.
TV_DAY_STRIP_DIM = 10  # percent, the strips in full daylight (WiZ's lowest)
TV_LAMPS_OFF_AT = 0.5  # daylight at or above this: side lamps off (about 1,900 lux outside)
TV_LAMPS_ON_AT = 0.3  # and back on at or below this (about 1,450 lux), as the light goes
TV_DAY_TAU_S = 20.0  # daylight steps (sun updates, cloud cover) fade in instead of jumping
DARK_LUX, LIGHT_LUX = 800, 3000  # outside: below DARK_LUX it's evening (daylight 0), from LIGHT_LUX it's day (1)
TV_SWELL_DIM = 8  # loud scenes add at most this much
TV_TEMP_K = (2200, 2700)  # warmer when the soundtrack is bass-heavy (explosions, score swells)
TV_FADE_IN_S = 4.0
TV_AGC_HALF_LIFE_S = 60.0  # slow, so a quiet scene stays dim instead of being re-normalised up


def daylight(elevation: float | None, clouds: float | None = None, lux: float | None = None) -> float:
    """How bright it is outside, 0 (evening) to 1 (day). From the measured-by-model light outside (lux,
    sensor.outdoor_light: clouds included) when there is one; otherwise a guess from the sun, from civil dusk (-6°)
    to 10° up, halved by full cloud."""
    if lux is not None:
        return min(1.0, max(0.0, (lux - DARK_LUX) / (LIGHT_LUX - DARK_LUX)))
    if elevation is None:
        return 0.0  # unknown: stay at the night level, the subtle one
    sun = min(1.0, max(0.0, (elevation + 6) / 16))
    return sun * (1 - 0.5 * min(100.0, max(0.0, clouds or 0.0)) / 100)


def _decay(dt, tau):
    return math.exp(-dt / max(tau, 1e-3))


class Show:
    def __init__(self, n_bulbs):
        self.n = max(1, n_bulbs)
        self.mode = "auto"
        self.latency_ms = 60.0
        self.env = [0.0] * self.n
        self.sparkle = [0.0] * self.n
        self.hue_offset = 0.0
        self.boost = 0.0
        self.flash_until = 0.0
        self.beats = 0
        self.pending = []  # (fire_time, kind, strength) for negative-latency delays
        self.last_t = None
        self.last_kick = 0.0
        self.quiet_since = None
        self.tv_since = None
        self.tv_peak = 1e-4
        self.tv_level = 0.0
        self.tv_bass = 0.0
        self.daylight = 0.0  # set by the service from sun.sun and the weather
        self.tv_day = None
        self.tv_lamps: set[int] = set()  # outputs that are side lamps (off in daylight); the rest are strips
        self.tv_lamps_off = False
        self.palette = []  # palette.Swatch list from album art; empty = use harmony hue
        self.palette_idx = 0

    @property
    def profile(self):
        return PROFILES.get(self.mode, PROFILES["auto"])

    def update(self, f: Frame, tempo: TempoTracker, now: float):
        p = self.profile
        dt = 0.0 if self.last_t is None else now - self.last_t
        self.last_t = now
        if self.mode == "tv":
            self.pending.clear()
            return self._render_tv(f, dt, now)
        self.tv_since = None
        lead = self.latency_ms / 1000
        delay = max(0.0, -lead)

        kicks = [o for o in f.onsets if o.band == "bass"]
        if kicks:
            self.last_kick = max(o.strength for o in kicks)

        if f.rms >= SILENT_RMS:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now
        silent = self.quiet_since is not None and now - self.quiet_since >= SILENT_S
        if silent:
            self.pending.clear()

        beat_times = tempo.due(now, max(lead, 0.0))
        if silent:
            pass
        elif tempo.locked:
            for bt in beat_times:
                self.pending.append((bt + delay if delay else now, "beat", max(0.6, self.last_kick)))
        else:
            for o in f.onsets:
                if o.band in ("bass", "mid") and (o.band == "bass" or not kicks):
                    self.pending.append((o.t + delay, "beat", o.strength))
        for o in f.onsets:
            if o.band in ("mid", "high"):
                self.pending.append((o.t + delay, "accent", o.strength))
        if f.drop:
            self.pending.append((now + delay, "drop", 1.0))

        due = [e for e in self.pending if e[0] <= now]
        self.pending = [e for e in self.pending if e[0] > now]

        tau = p["decay"] * (tempo.period or 0.5)
        self.env = [e * _decay(dt, min(max(tau, 0.06), 1.5)) for e in self.env]
        self.sparkle = [s * _decay(dt, 0.08) for s in self.sparkle]
        self.boost *= _decay(dt, 6.0)

        for _, kind, strength in due:
            getattr(self, "_" + kind)(strength, now)

        return self._render(f, now)

    def _beat(self, strength, now):
        p = self.profile
        self.beats += 1
        if self.palette:
            if self.beats % p["palette_every"] == 0:
                self.palette_idx += 1
        else:
            self.hue_offset += p["beat_step"] + (p["bar_step"] if self.beats % 4 == 0 else 0.0)
        if p["chase"] and self.n > 1:
            self.env[self.beats % self.n] = 1.0
            return
        for i in range(self.n):
            role = 1.0 if i % 2 == 0 or self.n == 1 else 0.6
            self.env[i] = max(self.env[i], strength * role)

    def _accent(self, strength, now):
        p = self.profile
        if not p["accent"]:
            return
        for i in range(self.n):
            if i % 2 == 1 or self.n == 1:
                self.sparkle[i] = max(self.sparkle[i], p["accent"] * strength)
                self.env[i] = max(self.env[i], 0.5 * strength)

    def _drop(self, strength, now):
        p = self.profile
        if self.palette:
            self.palette_idx += 1
        else:
            self.hue_offset += p["drop_jump"]
        self.boost = 1.0
        if p["flash"]:
            self.flash_until = now + FLASH_S
        self.env = [1.0] * self.n

    def _render_tv(self, f: Frame, dt, now):
        if self.tv_since is None:
            self.tv_since = now
        self.tv_peak = max(f.rms, self.tv_peak * 0.5 ** (dt / TV_AGC_HALF_LIFE_S))
        level = min(1.0, f.rms / self.tv_peak)
        # Rise over ~3s, settle over ~8s: a scene getting loud is felt, a single bang isn't.
        tau = 3.0 if level > self.tv_level else 8.0
        self.tv_level += (1 - math.exp(-dt / tau)) * (level - self.tv_level)
        self.tv_bass += (1 - math.exp(-dt / 4.0)) * (f.bands["bass"] - self.tv_bass)

        if self.tv_day is None:
            self.tv_day = self.daylight
        self.tv_day += (1 - math.exp(-dt / TV_DAY_TAU_S)) * (self.daylight - self.tv_day)

        if self.tv_lamps_off and self.tv_day <= TV_LAMPS_ON_AT:
            self.tv_lamps_off = False
        elif not self.tv_lamps_off and self.tv_day >= TV_LAMPS_OFF_AT:
            self.tv_lamps_off = True
        swell = TV_SWELL_DIM * self.tv_level
        fade = min(1.0, (now - self.tv_since) / TV_FADE_IN_S)
        warm, cool = TV_TEMP_K
        temp = round((cool - (cool - warm) * min(1.0, self.tv_bass)) / 50) * 50

        def glow(target):
            return {"state": True, "temp": temp, "dimming": max(10, round(100 + (target - 100) * fade))}  # eases down

        lamp = {"state": False} if self.tv_lamps_off else glow(TV_BASE_DIM + swell)
        strip = glow(TV_BASE_DIM + (TV_DAY_STRIP_DIM - TV_BASE_DIM) * self.tv_day + swell)
        return [lamp if i in self.tv_lamps else strip for i in range(self.n)]

    def _render(self, f: Frame, now):
        p = self.profile
        if now < self.flash_until:
            return [{"state": True, "temp": 6500, "dimming": 100}] * self.n
        frames = []
        floor = min(0.6, p["floor"] + p["floor_gain"] * f.loudness)
        depth = min(1.0, p["depth"] + 0.3 * self.boost)
        for i in range(self.n):
            level = floor + (1 - floor) * depth * self.env[i]
            if self.palette:
                swatch = self.palette[(self.palette_idx + i) % len(self.palette)]
                hue, sat = swatch.h, swatch.light_sat * p["sat"]
            else:
                offset = p["spread"] * (i - (self.n - 1) / 2) if self.n > 1 else 0.0
                hue, sat = (f.hue + self.hue_offset + offset) % 1.0, p["sat"]
            sat *= 1 - 0.7 * self.sparkle[i]
            r, g, b = colorsys.hsv_to_rgb(hue, sat, 1.0)
            frames.append({"state": True, "r": round(r * 255), "g": round(g * 255), "b": round(b * 255),
                           "dimming": max(10, min(100, round(level * 100)))})
        return frames
