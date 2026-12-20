// Home hub: a live view over Home Assistant's websocket API.
// Reuses the HA frontend's login (same origin, `hassTokens` in localStorage); falls back to HA's OAuth.
import { callService, createConnection, getAuth, subscribeEntities } from "./vendor/haws.js";

const LIGHTS = [
  { id: "light.wiz_rgbw_tunable_624d4e", name: "TV lamp", tag: "TV · 1" },
  { id: "light.desk_lamp", name: "Desk lamp", tag: "Desk" },
  { id: "light.wiz_rgbw_tunable_4b472c", name: "TV lamp", tag: "TV · 2" },
  { id: "light.tv_backlight", name: "Cabinet", tag: "Strip" },
  { id: "light.tv_strip", name: "TV strip", tag: "Behind TV" },
];
const DESK = "light.desk_lamp";
const STRIP = "light.tv_backlight"; // the cabinet LED strip: one colour, so the Room card gets colour controls for it
// A few calm presets; anything else is under "Custom" so the card stays quiet.
const STRIP_COLOURS = [["Candle", 30, 55], ["Amber", 28, 85], ["Rose", 345, 45], ["Lavender", 265, 40],
  ["Ocean", 205, 55], ["Sage", 140, 30]];
let stripCustom = false;
const SYNC = "input_boolean.music_sync";
const MODE = "input_select.music_sync_mode";
const COLOURS = "input_select.music_sync_colours";
const SENS = "input_number.music_sync_sensitivity";
const LAT = "input_number.music_sync_latency";
const TEMPO = "sensor.music_sync_tempo";
const NOW = "sensor.music_sync_now_playing";
const HOME = "binary_sensor.someone_home";
const WEATHER = "weather.forecast_home";
const SUN = "sun.sun";
const OUTDOOR = "sensor.outdoor_daylight";
const T_K = "sensor.desk_lamp_target_colour";
const T_B = "sensor.desk_lamp_target_brightness";
const ADAPT = "input_boolean.desk_lamp_adaptive";
const HOLD = "timer.desk_lamp_manual";
const MAXB = "input_number.desk_lamp_max_brightness";
const TV = "media_player.smart_tv_pro";
const TV_AUTO = "automation.tv_bias_lighting";
const TV_REMOTE = "remote.smart_tv_pro";
const HEALTH = "sensor.system_health";
const HEALTH_MAC = "sensor.system_health_mac"; // a Mac pointed at the server reports its own (music sync, voice) here
const MAC_SERVICES = new Set(["music_sync", "announce"]);
const INVEST = "sensor.investments";
const PHOTOS = "sensor.photo_frame";
const GUEST = "input_boolean.guest_photos";
const SUNRISE = "input_boolean.sunrise_alarm"; // a 20-minute sunrise on the TV lamps and strip, ending at SUNRISE_AT
const SUNRISE_AT = "input_datetime.sunrise_time"; // guest mode: landscapes instead of my photos (the photos service swaps the set)
// TV mode: inside the Android TV app (its user agent says HomeHubTV), or ?tv=1 to try it in a browser.
const TV_MODE = /HomeHubTV/.test(navigator.userAgent) || new URLSearchParams(location.search).has("tv");
// Ambient mode: the TV's screensaver (?ambient=1). A quiet, glanceable screen, never finances.
const AMBIENT = new URLSearchParams(location.search).has("ambient");
const DEMO = new URLSearchParams(location.search).has("demo"); // made-up data, no Home Assistant (demo.js)
if (AMBIENT) document.documentElement.classList.add("ambient-mode");
if (TV_MODE) {
  document.documentElement.classList.add("tv-mode");
  // A desktop-sized canvas scaled up to the screen, so the full layout fits and reads from the sofa.
  document.querySelector('meta[name="viewport"]')?.setAttribute("content", "width=1280");
}
const T212 = "sensor.trading212";
const TASKS = "sensor.core_tasks"; // background tasks: counts and the latest few, from core
const BONDS = "sensor.premium_bonds"; // NS&I prize checks (daily task) and the holding from portfolio/nsandi
const LIBRARY = "sensor.photo_library"; // how much of the photo library has been looked at (hourly task)

const APPS = {
  "com.netflix.ninja": ["Netflix", "229,9,20"],
  "com.google.android.youtube.tv": ["YouTube", "255,40,60"],
  "com.google.android.youtube.tvkids": ["YouTube Kids", "255,40,60"],
  "com.spotify.tv.android": ["Spotify", "30,215,96"],
  "org.jellyfin.androidtv": ["Jellyfin", "170,92,195"],
  "com.amazon.amazonvideo.livingroom": ["Prime Video", "0,168,225"],
  "com.disney.disneyplus": ["Disney+", "60,110,255"],
  "uk.co.bbc.iplayer": ["BBC iPlayer", "255,79,163"],
  "com.apple.atve.androidtv.appletv": ["Apple TV", "220,220,230"],
  "com.google.android.apps.tv.launcherx": ["Home screen", "150,150,190"],
  "com.google.android.tvlauncher": ["Home screen", "150,150,190"],
};

// ── icons (24px, stroked) ─────────────────────────────────────────
const svg = (body, extra = "") =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}>${body}</svg>`;
const CLOUD = `<path d="M7 17h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.1 8.5 4.25 4.25 0 0 0 7 17z"/>`;
const I = {
  sun: svg(`<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>`),
  moon: svg(`<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>`),
  cloud: svg(CLOUD),
  partly: svg(`<path d="M8 3.5v1M3.5 8h1M4.8 4.8l.7.7M11.2 4.8l-.7.7"/><path d="M5.6 10.4A3 3 0 1 1 10.7 7"/>` + `<path d="M9 19h8a3.5 3.5 0 0 0 .5-6.96A5 5 0 0 0 8 11.2 3.9 3.9 0 0 0 9 19z"/>`),
  rain: svg(`<g transform="translate(0 -2)">${CLOUD}</g><path d="M9 18.5l-1 2.5M13 18.5l-1 2.5M17 18.5l-1 2.5"/>`),
  fog: svg(`<path d="M4 9h16M3 13h18M5 17h14"/>`),
  snow: svg(`<g transform="translate(0 -2)">${CLOUD}</g><path d="M9 20h.01M13 21h.01M17 20h.01"/>`),
  storm: svg(`<g transform="translate(0 -2)">${CLOUD}</g><path d="M12 15l-2 4h3l-2 4"/>`),
  tv: svg(`<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>`),
  music: svg(`<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>`),
  power: svg(`<path d="M12 3v9"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/>`),
  party: svg(`<path d="M11 3l1.8 4.7 4.7 1.8-4.7 1.8L11 16l-1.8-4.7L4.5 9.5l4.7-1.8z"/><path d="M18.5 14l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>`),
  chill: svg(`<path d="M2 12c2.5-3 5-3 7.5 0s5 3 7.5 0 3.5-3 5 0"/><path d="M2 17c2.5-3 5-3 7.5 0s5 3 7.5 0 3.5-3 5 0"/><path d="M2 7c2.5-3 5-3 7.5 0s5 3 7.5 0 3.5-3 5 0"/>`),
  film: svg(`<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>`),
  home: svg(`<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>`),
  away: svg(`<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-5h4v5"/>`),
  lamp: svg(`<path d="M8 3h8l3 8H5z"/><path d="M12 11v8M8 21h8"/>`),
  prev: svg(`<path d="M18 6v12L9 12z" fill="currentColor"/><path d="M6 6v12"/>`),
  next: svg(`<path d="M6 6v12l9-6z" fill="currentColor"/><path d="M18 6v12"/>`),
  play: svg(`<path d="M8 5.5v13l11-6.5z" fill="currentColor"/>`),
  pause: svg(`<rect x="7" y="5.5" width="3.2" height="13" rx="1" fill="currentColor"/><rect x="13.8" y="5.5" width="3.2" height="13" rx="1" fill="currentColor"/>`),
  pin: svg(`<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>`),
  repeat: svg(`<path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/>`),
  notes: svg(`<path d="M5 4h14v16H5z"/><path d="M8.5 8.5h7M8.5 12h7M8.5 15.5h4"/>`),
  up: svg(`<path d="M6 15l6-6 6 6"/>`), down: svg(`<path d="M6 9l6 6 6-6"/>`),
  left: svg(`<path d="M15 6l-6 6 6 6"/>`), right: svg(`<path d="M9 6l6 6-6 6"/>`),
  back: svg(`<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>`),
  plus: svg(`<path d="M12 5v14M5 12h14"/>`), minus: svg(`<path d="M5 12h14"/>`),
  mute: svg(`<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M16 9l5 6M21 9l-5 6"/>`),
  speaker: svg(`<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>`),
  pulse: svg(`<path d="M3 12h4l2-6 4 12 2-6h6"/>`),
  reactor: svg(`<circle cx="12" cy="12" r="9.2"/><circle cx="12" cy="12" r="5.2"/><circle cx="12" cy="12" r="1.9" fill="currentColor"/><path d="M12 2.8v3.2M12 18v3.2M4 7.4l2.8 1.6M17.2 15l2.8 1.6M4 16.6l2.8-1.6M17.2 9l2.8-1.6"/>`),
  chart: svg(`<path d="M3 17l5-5 4 3 8-8"/><path d="M15 7h5v5"/>`),
  eye: svg(`<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>`),
  eyeOff: svg(`<path d="M3 3l18 18"/><path d="M10.6 5.1A10.6 10.6 0 0 1 12 5c6.4 0 10 7 10 7a17.7 17.7 0 0 1-3.2 4.2M6.6 6.6C3.8 8.4 2 12 2 12s3.6 7 10 7a9.8 9.8 0 0 0 5.4-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>`),
  cal: svg(`<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>`),
  book: svg(`<path d="M3 5.5c2.5-1.5 6-1.5 9 .5 3-2 6.5-2 9-.5V19c-2.5-1.5-6-1.5-9 .5-3-2-6.5-2-9-.5z"/><path d="M12 6v13.5"/>`),
  x: svg(`<path d="M6 6l12 12M18 6L6 18"/>`),
  server: svg(`<rect x="3.5" y="4" width="17" height="7" rx="2"/><rect x="3.5" y="13" width="17" height="7" rx="2"/><path d="M7.5 7.5h.01M7.5 16.5h.01M11 7.5h5.5M11 16.5h5.5"/>`),
  bulb: svg(`<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>`),
};
const WEATHER_ICON = {
  "sunny": [I.sun, "Sunny"], "clear-night": [I.moon, "Clear"], "partlycloudy": [I.partly, "Partly cloudy"],
  "cloudy": [I.cloud, "Cloudy"], "fog": [I.fog, "Fog"], "rainy": [I.rain, "Rain"], "pouring": [I.rain, "Heavy rain"],
  "snowy": [I.snow, "Snow"], "snowy-rainy": [I.snow, "Sleet"], "lightning": [I.storm, "Thunder"],
  "lightning-rainy": [I.storm, "Thunderstorms"], "hail": [I.snow, "Hail"], "windy": [I.fog, "Windy"],
  "windy-variant": [I.cloud, "Windy"], "exceptional": [I.storm, "Severe"],
};

// ── state + helpers ───────────────────────────────────────────────
let S = {};
let conn;
const $ = (sel) => document.querySelector(sel);
const st = (id) => S[id]?.state;
const at = (id, k) => S[id]?.attributes?.[k];
const is = (id, v) => st(id) === v;
const num = (id, d = NaN) => (Number.isFinite(parseFloat(st(id))) ? parseFloat(st(id)) : d);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const pctOf = (e) => Math.round(((e?.attributes?.brightness ?? 0) / 255) * 100);

function kelvinToRgb(k) {
  const t = clamp(k, 1000, 40000) / 100;
  const r = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
  const g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return [r, g, b].map((v) => Math.round(clamp(v, 0, 255)));
}
const rgbOf = (e) => e?.attributes?.rgb_color ?? (e?.attributes?.color_temp_kelvin ? kelvinToRgb(e.attributes.color_temp_kelvin) : [255, 196, 140]);
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const hexToRgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const hueOf = (s) => [...String(s)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

async function call(domain, service, data) {
  if (DEMO) return toast("Demo: nothing here is connected");
  try {
    await callService(conn, domain, service, data);
  } catch (err) {
    toast(`Couldn't ${service.replace(/_/g, " ")}: ${err?.message || err?.code || "error"}`);
  }
}
let toastTimer;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}

// ── sections: re-render only when their entities change, never mid-drag ──
const busy = new Set();
const lastSig = {};
const sections = [];
// `sig`, when given, is what the section actually shows: it redraws only when that changes, not on every change of
// its entities' attributes (during music sync the lamps change many times a second)
function section(sel, deps, render, sig = null) {
  sections.push({ sel, deps, render, sig });
}
function renderAll(force = false) {
  const keep = TV_MODE ? focusKey(document.activeElement) : null; // live updates replace buttons; keep the focus
  for (const { sel, deps, render, sig: shows } of sections) {
    if (busy.has(sel)) continue;
    const sig = JSON.stringify(shows ? shows() : deps().map((id) => (S[id] ? [S[id].state, S[id].attributes] : null)));
    if (!force && sig === lastSig[sel]) continue;
    lastSig[sel] = sig;
    const typing = document.activeElement?.matches?.("input[type=search]") && $(sel).contains(document.activeElement)
      ? { name: document.activeElement.name, at: document.activeElement.selectionStart } : null;
    $(sel).innerHTML = render();
    if (typing) { // a live update mid-typing: same box, same place
      const box = $(sel).querySelector(`input[name="${typing.name}"]`);
      box?.focus({ preventScroll: true });
      box?.setSelectionRange(typing.at, typing.at);
    }
    if (sel === "#invest") renderHolding(); // keep an open holding in step with fresh data
  }
  if (keep && (!document.activeElement || document.activeElement === document.body)) {
    focusables().find((el) => focusKey(el) === keep)?.focus({ preventScroll: true });
  }
  ambient();
  tick();
  jobHead(); // an open job panel keeps up with its status
}

// the sunrise alarm: a time and an on/off, under the room's lamps
function sunriseRow() {
  if (!S[SUNRISE] || !S[SUNRISE_AT]) return "";
  const on = is(SUNRISE, "on");
  const time = (st(SUNRISE_AT) ?? "07:30:00").slice(0, 5);
  const now = is("script.sunrise", "on");
  return `<div class="sunrise-ctl">
      <span class="label">${I.sun} Sunrise</span>
      <input type="time" value="${esc(time)}" data-act="sunrise-time" aria-label="Wake at" ${on ? "" : "class=\"off\""}>
      <span class="sunrise-note">${now ? "Rising now…" : on ? "Lamps glow up over 20 min before" : "Off"}</span>
      <button class="sunrise-switch" data-act="toggle" data-id="${SUNRISE}" aria-pressed="${on}" aria-label="Sunrise alarm ${on ? "on" : "off"}"><i></i></button>
    </div>`;
}
document.addEventListener("change", (ev) => {
  const el = ev.target.closest?.('[data-act="sunrise-time"]');
  if (el && el.value) call("input_datetime", "set_datetime", { entity_id: SUNRISE_AT, time: `${el.value}:00` });
});

// header chips
section("#chips", () => [HOME, WEATHER, OUTDOOR], () => {
  const home = st(HOME);
  const presence = home === "on" ? `<span class="chip"><span class="dot ok"></span><b>Home</b></span>`
    : home === "off" ? `<span class="chip"><span class="dot bad"></span><b>Away</b> · all off</span>`
    : `<span class="chip"><span class="dot"></span>Presence off</span>`;
  const [icon, label] = WEATHER_ICON[st(WEATHER)] ?? [I.cloud, st(WEATHER) ?? "—"];
  const temp = at(WEATHER, "temperature");
  const weather = S[WEATHER] ? `<span class="chip">${icon}<b>${Math.round(temp)}°</b> ${esc(label)}</span>` : "";
  const out = S[OUTDOOR] ? `<span class="chip">${I.sun}Outside <b>${st(OUTDOOR)}%</b></span>` : "";
  return presence + weather + out;
});

// room: one glowing orb per bulb
section("#room", () => [...LIGHTS.map((l) => l.id), SYNC, MODE, SUNRISE, SUNRISE_AT, "script.sunrise"], () => {
  const on = LIGHTS.filter((l) => is(l.id, "on")).length;
  const sync = is(SYNC, "on");
  const orbs = LIGHTS.map((l) => {
    const e = S[l.id];
    const lit = e?.state === "on";
    const rgb = lit ? rgbOf(e) : [255, 255, 255];
    const pct = lit ? pctOf(e) : 0;
    const k = e?.attributes?.color_mode === "color_temp" ? `${e.attributes.color_temp_kelvin}K` : "colour";
    const meta = !e ? "Unavailable" : lit ? `${pct}% · ${k}` : "Off";
    const syncing = lit && sync && l.id !== DESK;
    return `
      <div class="light ${lit ? "on" : "off"} ${syncing ? "syncing" : ""}" style="--c:${rgb.join(",")};--b:${(pct / 100).toFixed(2)}">
        <span class="light-tag">${l.tag}${syncing ? " · live" : ""}</span>
        <button class="orb" data-act="light" data-id="${l.id}" aria-label="Toggle ${l.name}" aria-pressed="${lit}">
          <span class="halo"></span><span class="ring"></span><span class="core"></span>
        </button>
        <div><div class="light-name">${l.name}</div><div class="light-meta">${meta}</div></div>
        <input class="slider" type="range" min="1" max="100" value="${pct || 1}" ${lit ? "" : "disabled"}
               data-act="bri" data-id="${l.id}" aria-label="${l.name} brightness"
               style="--p:${pct}%;--fill:rgb(${rgb.join(",")})">
      </div>`;
  }).join("");
  const [h, s] = at(STRIP, "hs_color") ?? [30, 70];
  const near = (a, b) => Math.abs(((a - b + 540) % 360) - 180) < 4;
  const strip = !S[STRIP] ? "" : `
    <div class="strip-ctl">
      <span class="label">Cabinet</span>
      <div class="strip-swatches">${STRIP_COLOURS.map(([n, sh, ss]) => `<button class="swatch" data-act="strip-hs" data-v="${sh},${ss}"
        aria-label="${n}" title="${n}" aria-pressed="${is(STRIP, "on") && near(h, sh) && Math.abs(s - ss) < 6}" style="--h:${sh};--s:${ss}%"></button>`).join("")}</div>
      <details class="strip-more" ${stripCustom ? "open" : ""}><summary>Custom</summary>
        <input class="slider hue" type="range" min="0" max="359" value="${Math.round(h)}" data-act="strip-hue" aria-label="Cabinet hue">
        <input class="slider sat" type="range" min="0" max="100" value="${Math.round(s)}" data-act="strip-sat" aria-label="Cabinet white to colour" style="--h:${Math.round(h)}">
      </details>
    </div>`;
  return `
    <div class="card-head"><div class="card-title">${I.bulb} Room</div>
      <span class="kicker">${on ? `${on} of ${LIGHTS.length} on` : "All dark"}${sync ? ` · ${esc(st(MODE))} sync` : ""}</span></div>
    <div class="orbs" style="--n:${LIGHTS.length}">${orbs}</div>${strip}${sunriseRow()}`;
});

// scenes
const SLEEP = "script.sleep_mode";
section("#scenes", () => [SYNC, MODE, SLEEP, ...LIGHTS.map((l) => l.id)], () => {
  const sync = is(SYNC, "on");
  const mode = st(MODE);
  const dark = LIGHTS.every((l) => !is(l.id, "on"));
  return [
    ["welcome_home", "Welcome home", "Lights, TV, hello", I.reactor, "linear-gradient(135deg,#00e5ff,#0077ff 55%,#001b4d)", "#00d4ff", false, "hero"],
    ["party_mode", "Party", "Beat-locked colour", I.party, "linear-gradient(135deg,#ff3cac,#784ba0 55%,#2b86c5)", "#ff3cac", sync && mode === "party"],
    ["chill_mode", "Chill", "Gentle music glow", I.chill, "linear-gradient(135deg,#2af598,#009efd)", "#2af598", sync && mode === "calm"],
    ["movie_mode", "Movie", "Subtle TV glow", I.film, "linear-gradient(135deg,#f6d365,#fda085)", "#fda085", sync && mode === "tv"],
    ["sleep_mode", "Sleep", is(SLEEP, "on") ? "Winding down…" : "Glow, then dark", I.moon, "linear-gradient(135deg,#ff9a5a,#6a3093 55%,#120a2a)", "#b07cff", is(SLEEP, "on")],
    ["all_off", "All off", "Everything dark", I.power, "linear-gradient(135deg,#3a3a48,#08080c)", "#9a9ab0", dark && !is(SLEEP, "on")],
  ].map(([id, name, sub, icon, g, glow, active, cls = ""]) => `
    <button class="scene ${cls}" data-act="script" data-id="script.${id}" aria-pressed="${active}" style="--g:${g};--glow:${glow}">
      ${icon}<div><b>${name}</b><small>${sub}</small></div>
    </button>`).join("");
}, () => [st(SYNC), st(MODE), st(SLEEP), LIGHTS.every((l) => !is(l.id, "on"))]);

// music sync + now playing
let tuneOpen = false;
// TEMPO isn't a dependency: it updates every couple of seconds during sync, and rebuilding the card that often
// restarted the progress bar. ambient() keeps the BPM readout current in place instead.
// Spotify's queue (the spotify_queue service): Up next, press one to jump to it; search to add a song
const QUEUE = "sensor.spotify_queue";
const SEARCH = "sensor.spotify_search";
const QUEUE_SHOWN = 5;
let queueAll = false;
let queueQuery = ""; // what's typed in the search box
let queueSearched = ""; // the last search sent (its results show while they match)
const qRow = (t, act, v, label) => `
  <li><button class="q-row" data-act="${act}" data-v="${esc(v)}" title="${esc(label)}">
    <span class="q-art" ${t.image ? `style="background-image:url('${esc(t.image)}')"` : ""}></span>
    <span class="q-txt"><b>${esc(t.name)}</b><small>${esc(t.artist ?? "")}</small></span>
    <span class="q-go">${act === "q-add" ? I.plus : ""}</span></button></li>`;
function queueCard(nothing) {
  const up = at(QUEUE, "queue") ?? [];
  if (nothing || !S[QUEUE]) return "";
  const results = queueSearched && st(SEARCH) === queueSearched ? at(SEARCH, "results") ?? [] : null;
  const list = up.slice(0, queueAll ? up.length : QUEUE_SHOWN);
  return `
    <div class="queue">
      <div class="row"><span class="kicker">Up next</span>
        ${up.length > QUEUE_SHOWN ? `<button class="q-more" data-act="q-more">${queueAll ? "Fewer" : `All ${up.length}`}</button>` : ""}</div>
      ${list.length ? `<ol class="q-list">${list.map((t, i) => qRow(t, "q-skip", i, `Play ${t.name} now`)).join("")}</ol>`
        : `<p class="q-note">Nothing queued</p>`}
      <form class="q-search" data-form="q-search" role="search">
        <input type="search" name="q" placeholder="Add a song to the queue…" value="${esc(queueQuery)}" enterkeyhint="search" autocomplete="off" aria-label="Search Spotify">
      </form>
      ${results ? `<div class="row"><span class="kicker">Results</span><button class="q-more" data-act="q-clear">Close</button></div>
        ${results.length ? `<ol class="q-list">${results.map((t) => qRow(t, "q-add", t.uri, `Add ${t.name} to the queue`)).join("")}</ol>`
          : `<p class="q-note">No songs found</p>`}` : queueSearched ? `<p class="q-note">Searching…</p>` : ""}
    </div>`;
}

section("#music", () => [SYNC, MODE, COLOURS, SENS, LAT, NOW, TV, QUEUE, SEARCH], () => {
  const sync = is(SYNC, "on");
  const mode = st(MODE);
  const [title, artist] = String(st(NOW) ?? "").split(" — ");
  const playing = at(NOW, "player_state") === "playing";
  const art = at(NOW, "entity_picture");
  const palette = at(NOW, "palette") ?? [];
  const modes = at(MODE, "options") ?? ["auto", "calm", "party", "tv", "classic"];
  // Only there while there's music: Spotify playing or paused (so play is still there to press), or a show running
  // off the room's sound. Scenes start it.
  const paused = at(NOW, "player_state") === "paused" && !!title && title !== "Nothing playing";
  const shown = playing || paused || (sync && mode !== "tv");
  $("#music").hidden = !shown;
  document.documentElement.classList.toggle("no-music", !shown);
  if (!shown) return "";
  // the music's own colours first: they're the default (as on the TV)
  const colours = [...(at(COLOURS, "options") ?? ["Album art", "Music key"])].sort((a, b) => (b === "Music key") - (a === "Music key"));
  const nothing = !title || title === "Nothing playing";
  const sens = num(SENS, 1.35);
  const lat = num(LAT, 60);
  const sub = nothing ? "Spotify isn't playing" : `${esc(artist ?? "")}${playing ? "" : " · paused"}`;
  const dur = Number(at(NOW, "media_duration")) || 0;
  // Start a rebuilt bar where the song actually is, so it only ever glides forward rather than redrawing from zero.
  const pos0 = clamp((Number(at(NOW, "media_position")) || 0)
    + (playing ? Date.now() / 1000 - (Number(at(NOW, "media_position_updated_at")) || 0) : 0), 0, dur || 1);
  // Transport goes to the Mac's Spotify, or the TV when Spotify isn't open (see the music_command script).
  const controls = !nothing || is(TV, "on");
  const progress = !nothing && dur > 0 ? `
    <div class="progress" data-pos="${Number(at(NOW, "media_position")) || 0}" data-at="${Number(at(NOW, "media_position_updated_at")) || 0}"
         data-dur="${dur}" data-playing="${playing}" style="--p:${dur ? (pos0 / dur) * 100 : 0}%">
      <div class="bar"><i></i></div>
      <div class="times"><span class="t-pos">${fmtTime(pos0)}</span><span class="t-left">-${fmtTime(dur)}</span></div></div>` : "";
  const transport = controls ? `
    <div class="transport">
      <button data-act="music" data-v="previous" aria-label="Previous track">${I.prev}</button>
      <button class="pp" data-act="music" data-v="play_pause" aria-label="${playing ? "Pause" : "Play"}">${playing ? I.pause : I.play}</button>
      <button data-act="music" data-v="next" aria-label="Next track">${I.next}</button>
    </div>` : "";
  return `
    ${art ? `<div class="backdrop" style="background-image:url('${esc(art)}')"></div>` : ""}
    <div class="card-head"><div class="card-title">${I.music} Music sync</div>
      <button class="switch" role="switch" aria-checked="${sync}" data-act="toggle" data-id="${SYNC}" aria-label="Music sync"></button></div>
    <div class="art-wrap"><i class="pulse"></i><i class="pulse p2"></i>
      <div class="art ${art ? "" : "empty"}" ${art ? `style="background-image:url('${esc(art)}')"` : ""}>${art ? "" : I.music}</div></div>
    <div class="track"><h2>${esc(nothing ? "Nothing playing" : title)}</h2><p>${sub}</p>
      <div class="swatches">${palette.map((h) => `<i style="background:${esc(h)};color:${esc(h)}" title="${esc(h)}"></i>`).join("")}</div></div>
    ${progress}${transport}${queueCard(nothing)}
    <div class="row"><span class="kicker">Mode</span>
      <span class="bpm" id="music-bpm"></span></div>
    <div class="seg">${modes.map((m) => `<button data-act="select" data-id="${MODE}" data-v="${esc(m)}" aria-pressed="${m === mode}">${m === "tv" ? "TV" : esc(m)}</button>`).join("")}</div>
    <div class="row"><span class="kicker">Colours</span>
      <div class="seg" style="flex:1;max-width:260px">${colours.map((c) => `<button data-act="select" data-id="${COLOURS}" data-v="${esc(c)}" aria-pressed="${c === st(COLOURS)}">${esc(c)}</button>`).join("")}</div></div>
    <details class="tune" ${tuneOpen ? "open" : ""}><summary>Fine-tune</summary>
      <div class="row"><span class="label">Sensitivity</span>
        <input class="slider" type="range" min="1" max="2.5" step="0.05" value="${sens}" data-act="number" data-id="${SENS}" data-unit="" style="--p:${((sens - 1) / 1.5) * 100}%">
        <span class="value">${sens.toFixed(2)}</span></div>
      <div class="row"><span class="label">Latency</span>
        <input class="slider" type="range" min="-200" max="300" step="10" value="${lat}" data-act="number" data-id="${LAT}" data-unit=" ms" style="--p:${((lat + 200) / 500) * 100}%">
        <span class="value">${lat} ms</span></div>
    </details>`;
});

// sleep timer: fall asleep to a Spotify playlist on the TV (the sleep service runs it; see sleep/__main__.py)
const BACKUP = "sensor.backup"; // the nightly encrypted backup to Google Drive (backup/)
const TORRENTS = "sensor.torrents"; // qBittorrent's downloads, through the core (core/torrents.py)
const DIAL = "sensor.bedside_dial"; // the bedside box's dial: unavailable while the board is offline
const SLEEP_T = "sensor.sleep_timer";
const PLAYLISTS = "sensor.spotify_playlists";
const SLEEP_LENGTHS = [30, 45, 60, 90];
let sleepMins = 45;
let sleepPick = null; // the chosen playlist's uri, until Start
let plFilter = ""; // the playlist search box: narrows the list as you type, no Spotify call
const plMatch = (name) => !plFilter.trim() || name.toLowerCase().includes(plFilter.trim().toLowerCase());
// the time left, counting down: 29:41, or 1:12:05 past an hour
const sleepLeft = (ends) => {
  const s = Math.max(0, Math.ceil((Date.parse(ends) - Date.now()) / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
};
section("#sleep", () => [SLEEP_T, PLAYLISTS], () => {
  const lists = at(PLAYLISTS, "playlists") ?? [];
  const running = is(SLEEP_T, "on");
  $("#sleep").hidden = !running && !lists.length;
  if ($("#sleep").hidden) return "";
  const head = `<div class="card-head"><div class="card-title">${I.moon} Sleep timer</div>
    <span class="kicker">${running ? "Winding down" : "Fall asleep to music"}</span></div>`;
  if (running) {
    const img = at(SLEEP_T, "image");
    return `${head}
      <div class="sleep-now">
        <div class="pl-art" ${img ? `style="background-image:url('${esc(img)}')"` : ""}>${img ? "" : I.music}</div>
        <div><b class="sleep-left" id="sleep-left" data-ends="${esc(at(SLEEP_T, "ends_at"))}">${sleepLeft(at(SLEEP_T, "ends_at"))}</b>
          <small>${at(SLEEP_T, "starting") ? "Starting on the TV… (it can take up to a minute)" : `${esc(at(SLEEP_T, "playlist") ?? "Spotify")} on the TV · fades out at the end`}</small></div>
        <div class="sleep-acts"><button class="ghost" data-act="sleep-extend">+15 min</button>
          <button class="ghost" data-act="sleep-cancel">Cancel</button></div>
      </div>`;
  }
  const picked = lists.find((p) => p.uri === sleepPick);
  const error = at(SLEEP_T, "error");
  return `${head}
    <div class="seg">${SLEEP_LENGTHS.map((m) => `<button data-act="sleep-mins" data-v="${m}" aria-pressed="${m === sleepMins}">${m} min</button>`).join("")}</div>
    ${lists.length > 8 ? `<div class="pl-search"><input type="search" name="pl" placeholder="Search your playlists…" value="${esc(plFilter)}"
      enterkeyhint="search" autocomplete="off" aria-label="Search your playlists"></div>` : ""}
    <p class="sleep-note pl-none" ${lists.some((p) => plMatch(p.name)) ? "hidden" : ""}>No playlist called that.</p>
    <div class="pl-row">${lists.map((p) => `
      <button class="pl" data-act="sleep-pick" data-v="${esc(p.uri)}" aria-pressed="${p.uri === sleepPick}" title="${esc(p.name)}" ${plMatch(p.name) ? "" : "hidden"}>
        <span class="pl-art" ${p.image ? `style="background-image:url('${esc(p.image)}')"` : ""}>${p.image ? "" : I.music}</span>
        <span class="pl-name">${esc(p.name)}</span></button>`).join("")}</div>
    <button class="sleep-go" data-act="sleep-start" ${picked ? "" : "disabled"}>${picked ? `Play ${esc(picked.name)} · ${sleepMins} min` : "Choose a playlist"}</button>
    ${error ? `<p class="sleep-note">${esc(error)}</p>` : ""}`;
});

// calendar: the week ahead from every calendar.* entity (iCloud via CalDAV)
const CAL_DAYS = 7;
let calEvents = null; // null until the first fetch
const calIds = () => Object.keys(S).filter((id) => id.startsWith("calendar.")).sort();
const evStart = (e) => new Date(e.start.dateTime ?? `${e.start.date}T00:00:00`);
const evEnd = (e) => new Date(e.end.dateTime ?? `${e.end.date}T00:00:00`);
const hm = (d) => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

let calFetchedAt = null; // when the calendars last loaded cleanly, for the health card
let calFailed = false;
async function loadCalendars() {
  const ids = calIds();
  const from = new Date(); from.setHours(0, 0, 0, 0);
  const to = new Date(from); to.setDate(to.getDate() + CAL_DAYS);
  try {
    const auth = conn.options.auth;
    if (auth.expired) await auth.refreshAccessToken();
    let failed = false;
    const lists = await Promise.all(ids.map(async (id) => {
      const r = await fetch(`/api/calendars/${id}?start=${from.toISOString()}&end=${to.toISOString()}`,
        { headers: { Authorization: `Bearer ${auth.accessToken}` } });
      if (!r.ok) failed = true;
      return r.ok ? (await r.json()).map((e) => ({ ...e, cal: id })) : [];
    }));
    calEvents = lists.flat().sort((a, b) => evStart(a) - evStart(b));
    calFailed = failed;
    if (!failed) calFetchedAt = Date.now();
  } catch {
    calEvents = calEvents ?? [];
    calFailed = true;
  }
  lastSig["#health"] = null;
  lastSig["#calendar"] = null;
  renderAll();
}

// event details
const URL_RE = /\bhttps?:\/\/[^\s<>"]+/g;
const CALL_RE = /https?:\/\/[^\s<>"]*(zoom\.us|meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|facetime\.apple\.com|webex\.com|whereby\.com)[^\s<>"]*/i;
const linkify = (text) => esc(text).replace(URL_RE, (u) => `<a href="${u}" target="_blank" rel="noopener">${u.replace(/^https?:\/\//, "").slice(0, 48)}${u.length > 56 ? "…" : ""}</a>`);
const dur = (ms) => { const m = Math.round(ms / 60000); return m < 60 ? `${m} min` : m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`; };
function when(e) {
  const a = evStart(e), b = evEnd(e);
  const day = (d) => d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  if (!e.start.dateTime) {
    const last = new Date(b - 1);
    return [a.toDateString() === last.toDateString() ? day(a) : `${day(a)} – ${day(last)}`, "All day"];
  }
  return [day(a), `${hm(a)} – ${hm(b)}${a.toDateString() === b.toDateString() ? "" : ` (${day(b)})`} · ${dur(b - a)}`];
}
function relative(e) {
  const now = Date.now(), a = evStart(e).getTime(), b = evEnd(e).getTime();
  if (b <= now) return "Ended";
  if (a <= now) return `Happening now · ${dur(b - now)} left`;
  return `Starts in ${dur(a - now)}`;
}
function openEvent(e) {
  const dlg = $("#event");
  const [date, time] = when(e);
  const call = `${e.location ?? ""} ${e.description ?? ""}`.match(CALL_RE)?.[0];
  const isUrl = e.location && /^https?:\/\//.test(e.location.trim());
  dlg.style.setProperty("--h", hueOf(e.cal));
  dlg.innerHTML = `
    <form method="dialog" class="ev-close"><button aria-label="Close">×</button></form>
    <span class="ev-cal"><i></i>${esc(at(e.cal, "friendly_name") ?? e.cal)}</span>
    <h3>${esc(e.summary || "Busy")}</h3>
    <div class="ev-rows">
      <div class="ev-row">${I.cal}<div><b>${esc(date)}</b><span>${esc(time)}</span><small>${esc(relative(e))}</small></div></div>
      ${e.location && !isUrl ? `<div class="ev-row">${I.pin}<div><b>${esc(e.location)}</b>
        <a href="https://maps.apple.com/?q=${encodeURIComponent(e.location)}" target="_blank" rel="noopener">Open in Maps →</a></div></div>` : ""}
      ${e.rrule ? `<div class="ev-row">${I.repeat}<div><span>Repeats · ${esc(e.rrule.match(/FREQ=(\w+)/)?.[1]?.toLowerCase() ?? "custom")}</span></div></div>` : ""}
      ${e.description ? `<div class="ev-row">${I.notes}<div class="ev-notes">${linkify(e.description)}</div></div>` : ""}
    </div>
    ${call ? `<a class="ev-join" href="${esc(call)}" target="_blank" rel="noopener">Join call</a>` : ""}`;
  dlg.showModal();
}

section("#calendar", () => calIds(), () => {
  const ids = calIds();
  const head = (kicker) => `<div class="card-head"><div class="card-title">${I.cal} Calendar</div><span class="kicker">${kicker}</span></div>`;
  if (!ids.length) {
    return head("Not connected") + `<p class="empty-note">Connect iCloud: create an app-specific password at <b>account.apple.com → Sign-In and Security</b>, put <b>ICLOUD_USERNAME</b> and <b>ICLOUD_APP_PASSWORD</b> in the project's <b>.env</b>, then run <b>python -m homeassistant.apply</b>.</p>`;
  }
  if (!calEvents) return head("") + `<span class="skeleton">Loading…</span>`;
  const now = new Date();
  const next = calEvents.find((e) => e.start.dateTime && evEnd(e) > now);
  const days = Array.from({ length: CAL_DAYS }, (_, i) => {
    const d = new Date(now); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + i);
    const end = new Date(d); end.setDate(end.getDate() + 1);
    const evs = calEvents.filter((e) => evStart(e) < end && evEnd(e) > d);
    const name = i === 0 ? "Today" : i === 1 ? "Tomorrow" : d.toLocaleDateString(undefined, { weekday: "short" });
    const list = evs.map((e) => {
      const allDay = !e.start.dateTime;
      const live = !allDay && evStart(e) <= now && evEnd(e) > now;
      const past = !allDay && evEnd(e) <= now;
      return `<button class="ev ${allDay ? "all-day" : ""} ${live ? "live" : ""} ${past ? "past" : ""}" style="--h:${hueOf(e.cal)}"
                   data-act="event" data-i="${calEvents.indexOf(e)}" aria-haspopup="dialog">
        ${allDay ? "" : `<small>${hm(evStart(e))}</small>`}<b>${esc(e.summary || "Busy")}</b>
        ${e.location && !allDay ? `<span>${esc(e.location)}</span>` : ""}</button>`;
    }).join("");
    return `<div class="day ${i === 0 ? "today" : ""}"><div class="day-head"><b>${name}</b><span>${d.getDate()}</span></div>
      ${list || `<p class="free">Free</p>`}</div>`;
  }).join("");
  const kicker = next
    ? (evStart(next) <= now ? `Now · ${esc(next.summary || "Busy")}` : `Next · ${esc(next.summary || "Busy")} <b data-starts="${evStart(next).toISOString()}"></b>`)
    : `${calEvents.length} this week`;
  return head(kicker) + `<div class="week">${days}</div>`;
});

// investments (Hargreaves Lansdown): hidden until revealed on this device
let showMoney = !DEMO && (() => { try { return localStorage.hubShowMoney === "1"; } catch { return false; } })(); // demo: hidden, so no figures in pictures
let invRange = "1Y";
let invAll = false;
let invSrc = "all"; // holdings filter: "all" or a portfolio source id

// Account types: a fixed palette slot each (colour follows the type, never its rank). The common types take
// consecutive slots in bar order, the order the palette is validated for (dataviz validator, dark surface).
const ALLOC = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"];
const ACCOUNT_TYPES = { isa: ["ISA", 0], gia: ["GIA", 1], savings: ["Savings", 2], premium_bonds: ["Premium Bonds", 3],
  cash: ["Cash", 4], current: ["Cash", 4], sipp: ["Pension", 5], pension: ["Pension", 5], lisa: ["LISA", 6], other: ["Other", 7] };
const typeOf = (t) => ACCOUNT_TYPES[t] ?? ACCOUNT_TYPES.other;
const shortDate = (iso, opts = { day: "numeric", month: "short" }) => iso ? new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString(undefined, opts) : "";

// Where the money is: one bar by account type (of what counts towards the total), then each provider's accounts.
function allocation(accounts) {
  const counted = accounts.filter((x) => x.in_total !== false && (x.total ?? 0) > 0);
  const sum = counted.reduce((s, x) => s + x.total, 0);
  if (!sum) return "";
  const by = new Map();
  for (const x of counted) {
    const [label, slot] = typeOf(x.type);
    by.set(slot, { label, slot, v: (by.get(slot)?.v ?? 0) + x.total });
  }
  const segs = [...by.values()].sort((p, q) => p.slot - q.slot);
  const share = (v) => `${((v / sum) * 100).toFixed(v / sum < 0.1 ? 1 : 0)}%`;
  return `<div class="alloc">
      <div class="alloc-bar" role="img" aria-label="${segs.map((s) => `${s.label} ${share(s.v)}`).join(", ")}">${segs.map((s) =>
        `<i style="flex:${s.v.toFixed(2)};background:${ALLOC[s.slot]}" title="${esc(s.label)} · ${share(s.v)}"></i>`).join("")}</div>
      <div class="alloc-legend">${segs.map((s) => `<span><i style="background:${ALLOC[s.slot]}"></i>${esc(s.label)} <b>${share(s.v)}</b></span>`).join("")}</div>
    </div>`;
}
// Exposure: what the money is in (asset class, of everything) and where the shares are (by region), from each
// fund's FT breakdown weighted by what's held (core/exposure.py). Ranked bars in one neutral ink: length carries it.
function exposureBlock(ex) {
  if (!ex || !(ex.asset ?? []).length) return "";
  const pctOf = (v, sum) => (sum ? (v / sum) * 100 : 0);
  const fmtPct = (p) => `${p < 10 ? p.toFixed(1) : Math.round(p)}%`;
  const bar = (name, v, sum, cls = "") => {
    const p = pctOf(v, sum);
    return `<div class="xrow ${cls}" title="${esc(name)}: ${fmtPct(p)}${showMoney ? ` · ${gbp(v)}` : ""}">
        <span>${esc(name)}</span><i class="xbar"><i style="width:${Math.max(p, 0.6).toFixed(2)}%"></i></i>
        <b>${fmtPct(p)}</b><em class="money">${gbp(v)}</em></div>`;
  };
  const assets = ex.asset.filter((x) => x.value > 0);
  const assetSum = assets.reduce((s, x) => s + x.value, 0);
  const regions = ex.regions ?? [];
  const shareSum = regions.reduce((s, x) => s + x.value, 0);
  const groups = [...new Set(regions.map((r) => r.group))]
    .map((g) => ({ g, v: regions.filter((r) => r.group === g).reduce((s, r) => s + r.value, 0) }))
    .sort((p, q) => q.v - p.v);
  const geo = groups.map(({ g, v }) => bar(g, v, shareSum, "group") +
    regions.filter((r) => r.group === g && pctOf(r.value, shareSum) >= 1).map((r) => bar(r.name, r.value, shareSum, "sub")).join("")).join("");
  const note = `${ex.analysed < ex.funds ? `${ex.analysed} of ${ex.funds} funds analysed · ` : ""}from the funds' FT factsheets${ex.as_of ? `, ${esc(shortDate(ex.as_of))}` : ""}`;
  return `<div class="exposure">
      <div class="xhead"><span class="kicker">Asset class</span><span class="kicker">of everything</span></div>
      ${[...assets].sort((p, q) => q.value - p.value).map((x) => bar(x.name, x.value, assetSum)).join("")}
      ${groups.length ? `<div class="xhead"><span class="kicker">Shares by region</span><span class="kicker">of your shares</span></div>${geo}` : ""}
      <p class="h-src">${note}.</p>
    </div>`;
}

// Trading 212 pays interest daily on its cash (sensor.trading212, from the investments service).
function t212Note() {
  const e = S[T212];
  if (!e) return "";
  const a = e.attributes, it = a.interest ?? {};
  if (a.status === "paused") return `<p class="prov-note bad">Refresh paused · ${esc(a.paused_reason ?? "")}. Fix the key, then run <b>python -m investments t212</b>.</p>`;
  const bits = [
    it.est_rate_pct != null ? `≈ ${it.est_rate_pct.toFixed(2)}% a year` : "",
    it.last_amount != null ? `<span class="up">+<span class="money">${gbp(it.last_amount, 2)}</span></span>${it.last_date ? ` on ${esc(shortDate(it.last_date))}` : ""}` : "",
    it.month != null ? `<span class="money">${gbp(it.month, 2)}</span> this month` : "",
    it.ytd != null ? `<span class="money">${gbp(it.ytd, 2)}</span> this year` : "",
  ].filter(Boolean);
  return bits.length ? `<p class="prov-note">Interest paid daily · ${bits.join(" · ")}</p>` : "";
}
// Premium Bonds: NS&I's monthly draw, checked by the core's premium-bonds task (sensor.premium_bonds).
function bondsNote() {
  const e = S[BONDS];
  const a = e?.attributes ?? {};
  if (!e || e.state === "not set up") return `<p class="prov-note">Prize checks not set up: ask your finance Claude to <b>set your Premium Bonds holder number</b>.</p>`;
  const next = a.next_check ? `next check ${esc(shortDate(a.next_check))}` : "";
  const result = e.state === "won" ? `<span class="up">Won in the ${esc(monthName(a.last_draw))} draw</span>`
    : e.state === "no win" ? `No prize in ${esc(monthName(a.last_draw))}`
    : e.state === "error" ? `<span class="down">Couldn't reach NS&amp;I's prize checker</span>`
    : "Waiting for the first draw check";
  const year = a.won_this_year ? `${a.won_this_year} prize${a.won_this_year > 1 ? "s" : ""} this year, <span class="money">${gbp(a.won_this_year_total)}</span>` : "";
  const unclaimed = a.unclaimed ? `<span class="up">${a.unclaimed} unclaimed (<span class="money">${gbp(a.unclaimed_total)}</span>)</span>` : "";
  return `<p class="prov-note">${[result, year, unclaimed, next].filter(Boolean).join(" · ")}</p>`;
}
function providers(a) {
  const accounts = a.accounts ?? [];
  const order = (a.sources ?? []).map((s) => s.id);
  const ids = [...new Set([...order, ...accounts.map((x) => x.source)])].filter((id) => accounts.some((x) => x.source === id));
  return `<div class="providers">${ids.map((id) => {
    const src = (a.sources ?? []).find((s) => s.id === id) ?? {};
    const rows = accounts.filter((x) => x.source === id);
    const total = rows.filter((x) => x.in_total !== false).reduce((s, x) => s + (x.total ?? 0), 0);
    const fresh = src.kind === "auto" ? (src.updated ? `Live · ${hm(new Date(src.updated))}` : "Live")
      : src.as_of ? `As of ${shortDate(src.as_of)}` : "";
    return `<div class="provider">
        <div class="provider-head"><b>${esc(src.name ?? rows[0].provider ?? id)}</b><span>${esc(fresh)}</span><b class="money">${gbp(total)}</b></div>
        ${rows.map((x) => {
          const kind = x.type === "current" ? "Current account" : typeOf(x.type)[0];
          const meta = [kind.toLowerCase() === String(x.label ?? "").toLowerCase() ? "" : kind,
            x.interest_pct != null ? `${(+x.interest_pct).toFixed(2)}%` : "",
            x.matures ? `matures ${shortDate(x.matures, { month: "short", year: "numeric" })}` : "",
            x.in_total === false ? "not in total" : ""].filter(Boolean).join(" · ");
          return `<div class="prov-acct ${x.in_total === false ? "excluded" : ""}">
              <i style="background:${x.in_total === false ? "transparent" : ALLOC[typeOf(x.type)[1]]}"></i>
              <div><span>${esc(x.label ?? x.name)}</span><small>${esc(meta)}</small></div>
              <b class="money">${gbp(x.total)}</b></div>`;
        }).join("")}
        ${id === "t212" ? t212Note() : id === "nsandi" ? bondsNote() : ""}
      </div>`;
  }).join("")}</div>`;
}
let openHolding = null; // { sedol, range }
const gbp = (v, dp = 0) => v == null ? "—" : new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP", maximumFractionDigits: dp, minimumFractionDigits: dp }).format(v);
const signed = (v, fmt) => v == null ? "—" : `${v >= 0 ? "+" : "−"}${fmt(Math.abs(v))}`;
const pct = (v, dp = 1) => signed(v, (x) => `${x.toFixed(dp)}%`);
const pence = (p) => p == null ? "—" : p >= 1000 ? gbp(p / 100, 2) : `${p.toFixed(2)}p`;
const DAY = 86400000;
const RANGES = { "1M": 31, "3M": 92, "6M": 183, "1Y": 366, "3Y": 1096, "5Y": 1827 };
const seriesOf = (sedol) => at(`sensor.investment_${String(sedol).toLowerCase()}`, "series") ?? [];
const sinceDays = (pts, days) => { if (!pts.length) return pts; const cut = pts.at(-1)[0] - days; const i = pts.findIndex((p) => p[0] >= cut); return pts.slice(Math.max(0, i)); };
const change = (pts) => pts.length > 1 ? (pts.at(-1)[1] / pts[0][1] - 1) * 100 : null;
const dayDate = (d) => new Date(d * DAY);

// Value of today's holdings through time: units now × each fund's price then (forward-filled), from the day all
// funds have data. It's "how what I hold has moved", not account value (no deposits/withdrawals in it).
function portfolioSeries(holdings) {
  const all = holdings.map((h) => ({ units: h.units ?? 0, pts: seriesOf(h.sedol) })).filter((x) => x.pts.length);
  if (!all.length) return [];
  const start = Math.max(...all.map((x) => x.pts[0][0]));
  const days = [...new Set(all.flatMap((x) => x.pts.map((p) => p[0])))].filter((d) => d >= start).sort((a, b) => a - b);
  const idx = all.map(() => 0);
  return days.map((d) => [d, all.reduce((sum, x, k) => {
    while (idx[k] + 1 < x.pts.length && x.pts[idx[k] + 1][0] <= d) idx[k]++;
    return sum + (x.units * x.pts[idx[k]][1]) / 100;
  }, 0)]);
}

// Interactive line chart: SVG drawn in a stretchable viewBox, with HTML crosshair/dot/tooltip on hover.
const charts = new Map();
let chartSeq = 0;
function lineChart(pts, { fmt, ref = null, refLabel = "", h = 200, cls = "", delta = true } = {}) {
  if (pts.length < 2) return `<div class="chart empty" style="--h:${h}px"><span>Not enough history yet</span></div>`;
  const id = `c${++chartSeq}`;
  if (charts.size > 40) charts.delete(charts.keys().next().value);
  const vals = pts.map((p) => p[1]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (ref != null) { lo = Math.min(lo, ref); hi = Math.max(hi, ref); }
  const pad = (hi - lo || hi * 0.02 || 1) * 0.12;
  lo -= pad; hi += pad;
  const t0 = pts[0][0], t1 = pts.at(-1)[0];
  const X = (t) => ((t - t0) / (t1 - t0 || 1)) * 1000;
  const Y = (v) => h - ((v - lo) / (hi - lo)) * h;
  const line = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join("");
  const up = vals.at(-1) >= vals[0];
  charts.set(id, { pts, fmt, delta, x: pts.map((p) => X(p[0]) / 10), y: pts.map((p) => (Y(p[1]) / h) * 100) });
  const refY = ref != null ? (Y(ref) / h) * 100 : null;
  return `<div class="chart ${up ? "up" : "down"} ${cls}" data-chart="${id}" style="--h:${h}px">
    <svg viewBox="0 0 1000 ${h}" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="g${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="currentColor" stop-opacity=".32"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>
      <path d="${line}L1000 ${h}L0 ${h}Z" fill="url(#g${id})"/>
      <path d="${line}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
    </svg>
    ${refY != null ? `<i class="chart-ref" style="top:${refY}%"><span>${esc(refLabel)}</span></i>` : ""}
    <i class="chart-x"></i><i class="chart-dot"></i><div class="chart-tip"></div>
  </div>`;
}
function chartHover(el, clientX) {
  const c = charts.get(el.dataset.chart);
  if (!c) return;
  const r = el.getBoundingClientRect();
  const fx = clamp(((clientX - r.left) / r.width) * 100, 0, 100);
  let i = c.x.findIndex((x) => x >= fx);
  if (i < 0) i = c.x.length - 1;
  if (i > 0 && fx - c.x[i - 1] < c.x[i] - fx) i--;
  const [d, v] = c.pts[i];
  const from = c.pts[0][1];
  el.style.setProperty("--hx", `${c.x[i]}%`);
  el.style.setProperty("--hy", `${c.y[i]}%`);
  el.classList.add("hover");
  el.querySelector(".chart-tip").innerHTML = `<b>${c.fmt(v)}</b>${c.delta ? `<span class="${v >= from ? "up" : "down"}">${pct((v / from - 1) * 100)}</span>` : ""}<small>${dayDate(d).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}</small>`;
}
document.addEventListener("pointermove", (ev) => { const el = ev.target.closest?.(".chart[data-chart]"); if (el) chartHover(el, ev.clientX); });
document.addEventListener("pointerout", (ev) => { const el = ev.target.closest?.(".chart[data-chart]"); if (el && !el.contains(ev.relatedTarget)) el.classList.remove("hover"); });

function spark(pts) {
  if (pts.length < 2) return "";
  const vals = pts.map((p) => p[1]), lo = Math.min(...vals), hi = Math.max(...vals) || 1, span = hi - lo || 1;
  const d = vals.map((v, i) => `${i ? "L" : "M"}${((i / (vals.length - 1)) * 100).toFixed(1)} ${(26 - ((v - lo) / span) * 24).toFixed(1)}`).join("");
  return `<svg class="mini ${vals.at(-1) >= vals[0] ? "up" : "down"}" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"><path d="${d}" fill="none" stroke="currentColor" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
}
const rangeTabsFor = (act, current, avail, keys) => `<div class="ranges">${keys.filter((k) => avail >= RANGES[k] * 0.8 || k === keys[0])
  .map((k) => `<button data-act="${act}" data-v="${k}" aria-pressed="${k === current}">${k}</button>`).join("")}</div>`;
const rangeTabs = (act, current, avail) => `<div class="ranges">${Object.keys(RANGES).filter((k) => avail >= RANGES[k] * 0.8 || k === "1M")
  .map((k) => `<button data-act="${act}" data-v="${k}" aria-pressed="${k === current}">${k}</button>`).join("")}</div>`;

section("#invest", () => [INVEST, T212, BONDS, ...Object.keys(S).filter((id) => id.startsWith("sensor.investment_"))], () => {
  const e = S[INVEST];
  const head = (right) => `<div class="card-head"><div class="card-title">${I.chart} Investments</div>${right}</div>`;
  if (!e) return head(`<span class="kicker">Not connected</span>`) +
    `<p class="empty-note">Run <b>python -m investments setup</b> in the project (your Hargreaves Lansdown details go into the macOS Keychain), then <b>python -m investments login</b>.</p>`;
  const a = e.attributes;
  const total = parseFloat(e.state);
  const allHoldings = a.holdings ?? [];
  const stock = allHoldings.reduce((s, h) => s + (h.value ?? 0), 0) || 1;
  const holders = [...new Set(allHoldings.map((h) => h.source))];
  if (invSrc !== "all" && !holders.includes(invSrc)) invSrc = "all";
  const holdings = invSrc === "all" ? allHoldings : allHoldings.filter((h) => h.source === invSrc);
  const srcName = (id) => (a.sources ?? []).find((s) => s.id === id)?.name ?? id ?? "";
  const srcTabs = holders.length > 1 ? `<div class="ranges">${["all", ...holders].map((id) =>
    `<button data-act="inv-src" data-v="${esc(id)}" aria-pressed="${id === invSrc}">${id === "all" ? "All" : esc(srcName(id))}</button>`).join("")}</div>` : "";
  const paused = a.status === "paused" ? `<p class="invest-paused"><b>Refresh paused</b> · ${esc(a.paused_reason ?? "")}<br>Check your details, then run <b>python -m investments login</b> once by hand.</p>` : "";
  const updated = a.updated ? new Date(a.updated) : null;
  const toggle = `<button class="eye" data-act="money" aria-pressed="${showMoney}" aria-label="${showMoney ? "Hide" : "Show"} values">${showMoney ? I.eye : I.eyeOff}</button>`;
  const biggest = Math.max(...holdings.map((h) => h.value ?? 0), 1);
  const port = portfolioSeries(allHoldings);
  const span = port.length ? port.at(-1)[0] - port[0][0] : 0;
  const ranged = sinceDays(port, RANGES[invRange]);
  const rangeMove = change(ranged);
  const chart = port.length > 1
    ? `<div class="chart-head"><span class="kicker" title="Funds with a price history, at today's units">Today's ${allHoldings.every((h) => seriesOf(h.sedol).length) ? "holdings" : "priced funds"} over ${invRange} <b class="${(rangeMove ?? 0) >= 0 ? "up" : "down"}">${pct(rangeMove)}</b></span>${rangeTabs("inv-range", invRange, span)}</div>
       ${lineChart(ranged, { fmt: (v) => `<span class="money">${gbp(v)}</span>`, h: 170 })}`
    : sparkline(a.history);
  const rows = (invAll ? holdings : holdings.slice(0, 7)).map((h) => {
    const unit = /[a-z]/i.test(h.unit_type ?? "") ? h.unit_type : h.account;
    const settling = h.status === "pending" ? `<em class="pending">Settling${h.settles ? ` ${esc(shortDate(h.settles))}` : ""}</em>` : "";
    const trend = spark(sinceDays(seriesOf(h.sedol), 92)) || `<span class="no-spark" title="No price history for this fund yet">—</span>`;
    return `
    <button class="holding" data-act="holding" data-v="${esc(h.sedol)}" style="--w:${((h.value ?? 0) / biggest).toFixed(3)}">
      <i class="bar"></i>
      <div class="holding-name"><b>${esc(h.name)}</b><span>${settling}${((h.value ?? 0) / stock * 100).toFixed(1)}% · ${holders.length > 1 ? `${esc(srcName(h.source))} · ` : ""}${esc(unit ?? "")}</span></div>
      ${trend}
      <div class="holding-val"><b class="money">${gbp(h.value)}</b>
        <span><em class="${(h.day_change_pct ?? 0) >= 0 ? "up" : "down"}">${h.day_change_pct != null ? pct(h.day_change_pct, 2) : ""}</em> <em class="${(h.gain_pct ?? 0) >= 0 ? "up" : "down"}">${h.gain_pct != null ? pct(h.gain_pct) : ""}</em></span></div>
    </button>`;
  }).join("");
  return head(`<span class="kicker">${updated ? `Updated ${hm(updated)}` : ""}</span>${toggle}`) + paused + `
    <div class="invest ${showMoney ? "" : "private"}">
      <div class="invest-summary">
        <div class="invest-total money">${Number.isFinite(total) ? gbp(total) : "—"}</div>
        <div class="invest-deltas">
          ${a.day_change != null ? `<span class="delta ${a.day_change >= 0 ? "up" : "down"}"><span class="money">${signed(a.day_change, gbp)}</span>${a.day_change_pct != null ? ` · ${pct(a.day_change_pct, 2)}` : ""} today</span>` : ""}
          ${a.gain != null ? `<span class="delta ${a.gain >= 0 ? "up" : "down"}"><span class="money">${signed(a.gain, gbp)}</span>${a.gain_pct != null ? ` · ${pct(a.gain_pct)}` : ""} all time</span>` : ""}
        </div>
        ${chart}
        ${exposureBlock(a.exposure)}
      </div>
      <div class="invest-where">
        <span class="kicker">Where it is</span>
        ${allocation(a.accounts ?? [])}
        ${providers(a)}
      </div>
      <div class="holdings">
        ${srcTabs ? `<div class="holdings-filter">${srcTabs}</div>` : ""}
        <div class="holdings-head"><span>Holding</span><span>3M</span><span>Today · all time</span></div>
        ${rows || `<p class="empty-note">No holdings.</p>`}
        ${holdings.length > 7 ? `<button class="more" data-act="inv-all">${invAll ? "Show fewer" : `Show all ${holdings.length}`}</button>` : ""}
        ${a.cash ? `<p class="h-src">Plus <span class="money">${gbp(a.cash)}</span> uninvested cash in the investment accounts.</p>` : ""}
      </div>
    </div>`;
});

const monthName = (ym) => ym ? new Date(`${ym}-15T12:00:00`).toLocaleDateString(undefined, { month: "long", year: "numeric" }) : "";

function renderHolding() {
  const dlg = $("#holding");
  if (!openHolding || !dlg.open) return;
  const inv = S[INVEST]?.attributes;
  const h = inv?.holdings?.find((x) => x.sedol === openHolding.sedol);
  if (!h) { dlg.close(); return; }
  const all = seriesOf(h.sedol);
  const span = all.length ? all.at(-1)[0] - all[0][0] : 0;
  const pts = sinceDays(all, RANGES[openHolding.range]);
  const avg = h.cost && h.units ? (h.cost / h.units) * 100 : null; // pence per unit
  const stock = (inv.holdings ?? []).reduce((s, x) => s + (x.value ?? 0), 0) || 1;
  const rets = Object.keys(RANGES).filter((k) => span >= RANGES[k] * 0.8)
    .map((k) => { const r = change(sinceDays(all, RANGES[k])); return `<div class="ret"><span>${k}</span><b class="${(r ?? 0) >= 0 ? "up" : "down"}">${pct(r)}</b></div>`; }).join("");
  const stat = (label, value, extra = "") => `<div class="pos"><span>${label}</span><b>${value}</b>${extra}</div>`;
  dlg.style.setProperty("--h", hueOf(h.sedol));
  dlg.innerHTML = `
    <form method="dialog" class="ev-close"><button aria-label="Close">×</button></form>
    <span class="ev-cal"><i></i>${esc(h.stock_type || "Fund")} · ${esc(h.sedol)} · ${esc(h.account)}</span>
    <h3>${esc(h.name)}</h3>
    <p class="h-sub">${esc(h.unit_type)}</p>
    <div class="h-price"><b>${pence(h.price_p)}</b>
      <span class="${(h.day_change_pct ?? 0) >= 0 ? "up" : "down"}">${h.day_change_pct != null ? `${pct(h.day_change_pct, 2)} today` : ""}</span></div>
    <div class="chart-head"><span class="kicker">Price, ${openHolding.range} <b class="${(change(pts) ?? 0) >= 0 ? "up" : "down"}">${pct(change(pts))}</b></span>${rangeTabs("h-range", openHolding.range, span)}</div>
    ${lineChart(pts, { fmt: pence, ref: avg, refLabel: avg ? `Your average ${pence(avg)}` : "", h: 230 })}
    <div class="rets">${rets}</div>
    <div class="positions ${showMoney ? "" : "private"}">
      ${stat("Value", `<span class="money">${gbp(h.value, 2)}</span>`)}
      ${stat("Gain", `<span class="money ${(h.gain ?? 0) >= 0 ? "up" : "down"}">${signed(h.gain, (v) => gbp(v, 2))}</span>`, `<small class="${(h.gain_pct ?? 0) >= 0 ? "up" : "down"}">${pct(h.gain_pct, 2)}</small>`)}
      ${stat("Today", `<span class="money ${(h.day_change ?? 0) >= 0 ? "up" : "down"}">${signed(h.day_change, (v) => gbp(v, 2))}</span>`, `<small class="${(h.day_change_pct ?? 0) >= 0 ? "up" : "down"}">${pct(h.day_change_pct, 2)}</small>`)}
      ${stat("Cost", `<span class="money">${gbp(h.cost, 2)}</span>`)}
      ${stat("Units", `<span class="money">${h.units?.toLocaleString(undefined, { maximumFractionDigits: 3 }) ?? "—"}</span>`)}
      ${stat("Average cost", pence(avg))}
      ${stat("Of portfolio", `${(((h.value ?? 0) / stock) * 100).toFixed(1)}%`)}
      ${stat("Yield", h.yield_pct != null ? `${h.yield_pct.toFixed(2)}%` : "—")}
    </div>
    <p class="h-src">Prices: Financial Times, daily close. Position: Hargreaves Lansdown.</p>`;
}

// desk: real sun position, weather, adaptive targets
section("#desk", () => [SUN, WEATHER, OUTDOOR, T_K, T_B, ADAPT, HOLD, MAXB, DESK], () => {
  const elev = at(SUN, "elevation") ?? 0;
  const az = at(SUN, "azimuth") ?? 180;
  const x = 20 + 260 * clamp((az - 45) / 270, 0, 1);
  const y = elev >= 0 ? 100 - 84 * clamp(elev / 62, 0, 1) : 100 + clamp(-elev, 0, 18);
  const day = elev > 0;
  const sunCol = elev > 10 ? "#fff3c4" : elev > -2 ? "#ffab5e" : "#b9c3ff";
  const [wIcon, wLabel] = WEATHER_ICON[st(WEATHER)] ?? [I.cloud, st(WEATHER) ?? "—"];
  const lamp = S[DESK];
  const lampK = lamp?.state === "on" && lamp.attributes.color_mode === "color_temp" ? lamp.attributes.color_temp_kelvin : null;
  const tk = num(T_K);
  const pos = (k) => `${clamp(((k - 2200) / 4300) * 100, 0, 100)}%`;
  const hold = is(HOLD, "active") ? at(HOLD, "finishes_at") : null;
  const maxb = num(MAXB, 55);
  return `
    <div class="card-head"><div class="card-title">${I.lamp} Desk</div>
      <span class="kicker">${is(ADAPT, "on") ? (hold ? "Manual hold" : "Adaptive") : "Manual"}</span></div>
    <div class="sky"><svg viewBox="0 0 300 120" preserveAspectRatio="none">
      <defs><radialGradient id="sg"><stop offset="0" stop-color="${sunCol}" stop-opacity=".9"/><stop offset="1" stop-color="${sunCol}" stop-opacity="0"/></radialGradient></defs>
      <path class="arc" d="M20 100 Q150 -40 280 100"/>
      <line class="horizon" x1="0" y1="100" x2="300" y2="100"/>
      <circle class="sun-glow" cx="${x}" cy="${y}" r="${day ? 34 : 18}" fill="url(#sg)" opacity="${day ? 1 : 0.5}"/>
      <circle class="sun" cx="${x}" cy="${y}" r="${day ? 7 : 5}" fill="${sunCol}" opacity="${day ? 1 : 0.7}"/>
      <text class="tick" x="20" y="116" text-anchor="middle">E</text><text class="tick" x="150" y="116" text-anchor="middle">S</text><text class="tick" x="280" y="116" text-anchor="middle">W</text>
      <text class="tick" x="296" y="12" text-anchor="end">${elev >= 0 ? "+" : ""}${elev.toFixed(1)}°</text>
    </svg></div>
    <div class="weather">${wIcon}<div class="temp">${S[WEATHER] ? Math.round(at(WEATHER, "temperature")) + "°" : "—"}</div>
      <div class="cond">${esc(wLabel)}<br>Cloud ${Math.round(at(WEATHER, "cloud_coverage") ?? 0)}% · light outside ${st(OUTDOOR) ?? "—"}%</div></div>
    <div class="kbar">${Number.isFinite(tk) ? `<i class="mark target" style="left:${pos(tk)}" title="Target"></i>` : ""}${lampK ? `<i class="mark" style="left:${pos(lampK)}" title="Lamp now"></i>` : ""}</div>
    <div class="kscale"><span>2200K candle</span><span>daylight 6500K</span></div>
    <div class="stats">
      <div class="stat"><span class="kicker">Colour</span><b>${Number.isFinite(tk) ? tk : "—"}</b><small>K</small></div>
      <div class="stat"><span class="kicker">Bright</span><b>${st(T_B) ?? "—"}</b><small>%</small></div>
      <div class="stat"><span class="kicker">Hold</span><b data-until="${hold ?? ""}">${hold ? "…" : "—"}</b></div>
    </div>
    <div class="row" style="margin-top:18px"><span class="label">Follow the sky</span>
      <button class="switch" role="switch" aria-checked="${is(ADAPT, "on")}" data-act="toggle" data-id="${ADAPT}" aria-label="Adaptive desk lamp"></button></div>
    <div class="row"><span class="label">Max brightness</span>
      <input class="slider" style="flex:1;--p:${((maxb - 15) / 85) * 100}%" type="range" min="15" max="100" step="5" value="${maxb}" data-act="number" data-id="${MAXB}" data-unit="%">
      <span class="value">${maxb}%</span></div>`;
});

// TV: a remote control plus what's on. Keys go through remote.send_command, apps through play_media.
// [name, package, launch link]. The TV rejects HA's default market://launch?id=<package> link, so apps open through a
// link the TV hands to the app; one without a link (not found yet) still sends the package and doesn't open.
const TV_APPS = [["Netflix", "com.netflix.ninja", "https://www.netflix.com/title"],
  ["YouTube", "com.google.android.youtube.tv", "https://www.youtube.com"], ["Spotify", "com.spotify.tv.android"],
  ["Prime Video", "com.amazon.amazonvideo.livingroom", "https://app.primevideo.com"], ["Disney+", "com.disney.disneyplus"],
  ["iPlayer", "uk.co.bbc.iplayer"], ["Apple TV", "com.apple.atve.androidtv.appletv"], ["Jellyfin", "org.jellyfin.androidtv"]];
const tvKey = (key) => call("remote", "send_command", { entity_id: TV_REMOTE, command: key });
section("#tv", () => [TV, TV_AUTO, SYNC, MODE], () => {
  const on = is(TV, "on");
  const live = S[TV] && S[TV].state !== "unavailable";
  const app = at(TV, "app_id");
  const [name, brand] = APPS[app] ?? [app ? app.split(".").pop() : "On", "150,150,190"];
  const glowing = is(SYNC, "on") && is(MODE, "tv");
  const vol = at(TV, "volume_level");
  const muted = at(TV, "is_volume_muted");
  const dis = on ? "" : "disabled";
  const key = (k, icon, label, cls = "", hold = false) =>
    `<button class="rk ${cls}" data-act="tv-key" data-v="${k}" ${hold ? "data-hold" : ""} aria-label="${label}" ${dis}>${icon}</button>`;
  return `
    <div class="card-head"><div class="card-title">${I.tv} TV</div>
      <span class="kicker">${S[TV] ? (on ? "On" : live ? "Off" : "Unavailable") : "Unavailable"}</span>
      <button class="rk power ${on ? "on" : ""}" data-act="tv-power" aria-label="${on ? "Turn the TV off" : "Turn the TV on"}" ${live ? "" : "disabled"}>${I.power}</button></div>
    <div><div class="screen ${on ? "on" : "off"}" style="--brand:${brand}"><span class="app">${on ? esc(name) : "Standby"}</span></div><div class="stand"></div></div>
    <div class="remote ${on ? "" : "off"}">
      <div class="dpad">
        ${key("DPAD_UP", I.up, "Up", "u", true)}${key("DPAD_LEFT", I.left, "Left", "l", true)}
        ${key("DPAD_CENTER", `<span>OK</span>`, "Select", "c")}
        ${key("DPAD_RIGHT", I.right, "Right", "r", true)}${key("DPAD_DOWN", I.down, "Down", "d", true)}
      </div>
      <div class="rrow">
        ${key("BACK", I.back, "Back")}${key("HOME", I.home, "Home")}${key("MEDIA_PLAY_PAUSE", `${I.play}`, "Play or pause")}
        <button class="rk" data-act="tv-mute" aria-label="${muted ? "Unmute" : "Mute"}" ${dis}>${muted ? I.mute : I.speaker}</button>
      </div>
      <div class="vol"><button class="rk" data-act="tv-key" data-v="VOLUME_DOWN" data-hold aria-label="Volume down" ${dis}>${I.minus}</button>
        <div class="vol-bar" style="--p:${typeof vol === "number" ? Math.round(vol * 100) : 0}%"><i></i><span>${typeof vol === "number" ? `${Math.round(vol * 100)}%` : "Volume"}</span></div>
        <button class="rk" data-act="tv-key" data-v="VOLUME_UP" data-hold aria-label="Volume up" ${dis}>${I.plus}</button></div>
    </div>
    <div class="apps">${TV_APPS.map(([n, pkg, link]) => `<button class="app-chip ${app === pkg ? "now" : ""}" style="--brand:${(APPS[pkg] ?? [0, "150,150,190"])[1]}"
      data-act="tv-app" data-v="${esc(link ?? pkg)}" data-name="${esc(n)}" ${live ? "" : "disabled"}>${esc(n)}</button>`).join("")}</div>
    <div class="row"><span class="label">Glow with the TV</span>
      <button class="switch" role="switch" aria-checked="${is(TV_AUTO, "on")}" data-act="toggle" data-id="${TV_AUTO}" aria-label="Glow with the TV"></button></div>
    <div class="row"><span class="label">Bias lighting</span><span class="value">${glowing ? "Active" : "—"}</span></div>`;
});

// Ambient (screensaver): the time, what's playing, the bulbs, the weather and the next event, slowly drifting
section("#ambient", () => (AMBIENT ? [NOW, WEATHER, OWN_QUOTES, ...LIGHTS.map((l) => l.id), ...calIds()] : []), () => {
  if (!AMBIENT) return "";
  const quote = currentQuote();
  const playing = at(NOW, "player_state") === "playing";
  const [title, artist] = String(st(NOW) ?? "").split(" — ");
  const art = at(NOW, "entity_picture");
  const now = new Date();
  const next = (calEvents ?? []).find((e) => e.start.dateTime && evEnd(e) > now);
  const [wIcon, wLabel] = WEATHER_ICON[st(WEATHER)] ?? [I.cloud, ""];
  const bulbs = LIGHTS.map((l) => {
    const e = S[l.id];
    const on = e?.state === "on";
    return `<span class="amb-bulb"><i class="aorb ${on ? "on" : ""}" style="--c:${(on ? rgbOf(e) : [255, 255, 255]).join(",")};--b:${(on ? pctOf(e) : 0) / 100}"></i>${l.tag}</span>`;
  }).join("");
  return `<div class="amb">
    <div class="amb-time" id="amb-time"></div>
    <div class="amb-date" id="amb-date"></div>
    ${playing && title ? `<div class="amb-music">${art ? `<i class="amb-art" style="background-image:url('${esc(art)}')"></i>` : ""}
      <div><b>${esc(title)}</b><span>${esc(artist ?? "")}</span></div></div>` : ""}
    <div class="amb-row">${bulbs}
      ${S[WEATHER] ? `<span class="amb-chip">${wIcon}${Math.round(at(WEATHER, "temperature"))}° ${esc(wLabel)}</span>` : ""}
      ${next ? `<span class="amb-chip">${I.cal}${hm(evStart(next))} · ${esc(next.summary || "Busy")}</span>` : ""}
    </div>
    <blockquote class="amb-quote">“${esc(quote[0])}”<cite>${esc(quote[1])}</cite></blockquote>
  </div>`;
});

// Photos (sensor.photo_frame, picked by the photos service): a slideshow in the Hub's Memories card and in the
// screensaver. Two layers cross-fade; landscape photos fill the frame with a slow zoom, portrait ones sit whole over a
// blurred fill that the service made in advance (so the TV never has to blur anything).
const photoList = () => at(PHOTOS, "photos") ?? [];
function slideshow(root, every) {
  let i = Math.floor(Math.random() * 1000), front = 0, timer = null;
  function next() {
    const list = photoList();
    if (!list.length) return;
    i = (i + 1) % list.length;
    const p = list[i];
    const url = TV_MODE && p.tv ? p.tv : p.src; // the TV gets a screen-sized copy: decoding full size stalls its audio
    const img = new Image();
    img.onload = () => {
      const layers = root.querySelectorAll(".pf-layer");
      const incoming = layers[1 - front];
      incoming.innerHTML = `<i class="pf-bg" style="background-image:url('${esc(p.bg)}')"></i>
        <img class="pf-img ${p.portrait ? "portrait" : ""}" src="${esc(url)}" alt="">${p.label ? `<span class="pf-label">${esc(p.label)}</span>` : ""}`;
      incoming.classList.add("on");
      layers[front].classList.remove("on");
      front = 1 - front;
    };
    img.onerror = () => setTimeout(next, 1000); // the set was just replaced; move on
    img.src = url;
  }
  return {
    start() { if (!timer) { next(); timer = setInterval(next, every); } },
    restart() { if (timer) { clearInterval(timer); timer = null; } this.start(); }, // a new set: show it now
  };
}
let photoSet = null;
const frameShow = slideshow($("#photoframe"), 15_000);
const cardShow = slideshow($("#photos"), 10_000);
function startPhotos() {
  const any = photoList().length > 0;
  $("#photos .pc-title").textContent = at(PHOTOS, "guest") ? "Landscapes" : "Memories";
  $("#photos .pc-guest").setAttribute("aria-pressed", is(GUEST, "on"));
  document.documentElement.classList.toggle("has-photos", any);
  $("#photos").hidden = !any || AMBIENT;
  if (!any) return;
  const show = AMBIENT ? frameShow : cardShow;
  // Guest mode on/off (or a fresh set) swaps the list; don't leave the old picture up until the next tick.
  const set = `${at(PHOTOS, "guest")}|${photoList()[0]?.src}`;
  if (photoSet !== null && set !== photoSet) show.restart();
  else show.start();
  photoSet = set;
}

// A quote on the screensaver, a different one every ten minutes. The household's own list wins when there is one:
// sensor.screensaver_quotes {quotes: [[text, who], ...]}, mirrored from the core's /v1/quotes (private, so friends'
// in-jokes stay out of this public repo). QUOTES is the fallback, and what demo mode shows: only
// well-sourced attributions. Shuffled, so none comes back until all have been shown.
const OWN_QUOTES = "sensor.screensaver_quotes";
const QUOTES = [
  ["We suffer more often in imagination than in reality.", "Seneca"],
  ["Waste no more time arguing what a good man should be. Be one.", "Marcus Aurelius"],
  ["The journey of a thousand miles begins with a single step.", "Lao Tzu"],
  ["Not all those who wander are lost.", "J. R. R. Tolkien"],
  ["Fortune favours the bold.", "Virgil"],
  ["Well done is better than well said.", "Benjamin Franklin"],
  ["Energy and persistence conquer all things.", "Benjamin Franklin"],
  ["Do what you can, with what you have, where you are.", "Theodore Roosevelt"],
  ["Start where you are. Use what you have. Do what you can.", "Arthur Ashe"],
  ["The best way out is always through.", "Robert Frost"],
  ["You miss 100% of the shots you don't take.", "Wayne Gretzky"],
  ["The only way to do great work is to love what you do.", "Steve Jobs"],
  ["Stay hungry. Stay foolish.", "Whole Earth Catalog"],
  ["Imagination is more important than knowledge.", "Albert Einstein"],
  ["Nothing in life is to be feared, it is only to be understood.", "Marie Curie"],
  ["Courage is grace under pressure.", "Ernest Hemingway"],
  ["Life is what happens to us while we are making other plans.", "Allen Saunders"],
  ["Hope is a good thing, maybe the best of things.", "Stephen King"],
  ["The best time to plant a tree was twenty years ago. The second best time is now.", "Proverb"],
  ["Dream big and dare to fail.", "Norman Vaughan"],
  ["Act as if what you do makes a difference. It does.", "William James"],
  ["The best way to predict the future is to invent it.", "Alan Kay"],
  ["Simple things should be simple, complex things should be possible.", "Alan Kay"],
  ["Talk is cheap. Show me the code.", "Linus Torvalds"],
  ["Make it work, make it right, make it fast.", "Kent Beck"],
];
let quote = null, quoteKey = "", quoteBag = [];
function currentQuote() {
  const own = at(OWN_QUOTES, "quotes");
  const pool = Array.isArray(own) && own.length ? own : QUOTES;
  const key = JSON.stringify(pool);
  if (key !== quoteKey) { quoteKey = key; quoteBag = []; quote = null; }  // the list changed: start over from it
  if (!quote) {
    if (!quoteBag.length) quoteBag = pool.map((q) => [Math.random(), q]).sort((a, b) => a[0] - b[0]).map(([, q]) => q);
    quote = quoteBag.pop();
  }
  return quote;
}
if (AMBIENT) setInterval(() => { quote = null; lastSig["#ambient"] = null; renderAll(); }, 10 * 60_000);

// System health: what's running, what's fresh and what's reachable, at a glance
const ago = (ms) => { const m = Math.round(ms / 60000); return !Number.isFinite(m) ? "no refresh yet" : m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`; };
const upFor = (ms) => { const m = Math.floor(ms / 60000); return m < 60 ? `${m} min` : m < 2880 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 1440)} d`; };
const ageMs = (iso) => iso ? Date.now() - new Date(iso).getTime() : Infinity;
section("#health", () => [HEALTH, HEALTH_MAC, INVEST, T212, TASKS, BONDS, PHOTOS, LIBRARY, GUEST, SYNC, MODE, HOME, WEATHER, TV, DIAL, BACKUP, TORRENTS, ...LIGHTS.map((l) => l.id), ...calIds()], () => {
  const h = S[HEALTH];
  const ha = h?.attributes ?? {};
  const hAge = ageMs(ha.updated);
  const supOk = !!h && h.state !== "stopped" && hAge < 180_000;
  const daytime = new Date().getHours() >= 7 && new Date().getHours() < 22;

  // the Mac's own services, when it reports separately: it sleeps, so a quiet Mac is "asleep", not a fault
  const mac = S[HEALTH_MAC];
  const macOk = !!mac && mac.state !== "stopped" && ageMs(mac.attributes?.updated) < 180_000;
  const svcTile = (key, label, okDetail, missing = "Not set up") => {
    if (mac && MAC_SERVICES.has(key)) {
      if (!macOk) return ["idle", label, "On the Mac, which is asleep or off"];
      const sv = mac.attributes.services?.[key];
      if (!sv) return ["idle", label, missing];
      const rs = sv.restarts ? ` · restarted ${sv.restarts}×` : "";
      return sv.state === "running" ? [sv.restarts >= 3 ? "warn" : "ok", label, `${okDetail()} · on the Mac${rs}`] : ["warn", label, `${sv.state === "restarting" ? "Restarting" : "Stopped"} on the Mac${rs}`];
    }
    if (!supOk) return ["idle", label, "Unknown while the supervisor isn't reporting"];
    const sv = ha.services?.[key];
    if (!sv) return ["idle", label, missing];
    const rs = sv.restarts ? ` · restarted ${sv.restarts}×` : "";
    if (sv.state === "running") return [sv.restarts >= 3 ? "warn" : "ok", label, `${okDetail()}${rs}`];
    if (sv.state === "restarting") return ["warn", label, `Restarting${sv.last_exit != null ? ` (exit ${sv.last_exit})` : ""}${rs}`];
    return ["bad", label, "Stopped"];
  };
  // A data feed is healthy when its service is up, it isn't paused and it refreshed recently enough.
  const feedTile = (label, id, svcKey, limitDay, limitNight) => {
    const e = S[id];
    if (!e) return ["idle", label, "Not set up"];
    const a = e.attributes;
    if (a.status === "paused") return ["bad", label, `Paused: ${esc(String(a.paused_reason ?? "").slice(0, 110))}`];
    const sv = supOk ? ha.services?.[svcKey] : undefined;
    if (supOk && (!sv || sv.state !== "running")) return ["bad", label, `Service ${sv ? sv.state : "not running"}`];
    const ms = ageMs(a.updated);
    return [ms > (daytime ? limitDay : limitNight) * 60_000 ? "warn" : "ok", label, ms > (daytime ? limitDay : limitNight) * 60_000 ? `Last refresh ${ago(ms)}` : `Refreshed ${ago(ms)}`];
  };

  let sup;
  if (!h) sup = ["warn", "Supervisor", "Not running. Start it with ./home up so services are watched and restarted"];
  else if (h.state === "stopped") sup = ["bad", "Supervisor", "Stopped"];
  else if (hAge > 180_000) sup = ["bad", "Supervisor", `Not reporting · last seen ${ago(hAge)}`];
  else {
    const host = ha.host ?? {};
    const { disk_free_pct: disk, load1: load, cores = 1, temp_c: temp, mem_free_pct: mem } = host;
    const lvl = (disk != null && disk < 5) || temp >= 90 ? "bad"
      : (disk != null && disk < 10) || (load != null && load > cores * 1.5) || temp >= 85 || (mem != null && mem < 5) ? "warn" : "ok";
    sup = [lvl, "Supervisor", `Up ${upFor(ageMs(ha.supervisor_since))}${load != null ? ` · load ${load}` : ""}${disk != null ? ` · ${Math.round(disk)}% disk free` : ""}${temp != null ? ` · ${temp}°C` : ""}`];
  }

  const cals = calIds();
  const cal = !cals.length ? ["idle", "Calendar", "Not connected"]
    : calFailed ? ["warn", "Calendar", "Couldn't sync"]
    : !calFetchedAt ? ["idle", "Calendar", "Loading…"]
    : Date.now() - calFetchedAt > 15 * 60_000 ? ["warn", "Calendar", `Last synced ${ago(Date.now() - calFetchedAt)}`]
    : ["ok", "Calendar", `${cals.length} calendar${cals.length > 1 ? "s" : ""} · synced ${ago(Date.now() - calFetchedAt)}`];

  const w = S[WEATHER];
  const weather = !w || ["unavailable", "unknown"].includes(w.state) ? ["warn", "Weather", "No data"]
    : ["ok", "Weather", `${Math.round(w.attributes.temperature)}° · ${esc((WEATHER_ICON[w.state] ?? [])[1] ?? w.state)}`];

  // the cabinet strip's template light is always "available"; its Bluetooth link is what can drop (the server reports it)
  const down = LIGHTS.filter((l) => !S[l.id] || S[l.id].state === "unavailable" || (l.id === STRIP && supOk && ha.host?.strip_connected === false));
  const bulbs = !down.length ? ["ok", "Bulbs", `All ${LIGHTS.length} reachable`]
    : down.length === LIGHTS.length ? ["bad", "Bulbs", "None reachable"]
    : ["warn", "Bulbs", `${down.map((l) => esc(l.name)).join(", ")} unreachable`];

  const tvTile = !S[TV] || S[TV].state === "unavailable" ? ["warn", "TV", "Unreachable"]
    : ["ok", "TV", is(TV, "on") ? `On · ${esc((APPS[at(TV, "app_id")] ?? [])[0] ?? "app")}` : "Standby"];

  // the bedside box (an ESP8266 on Wi-Fi, ESPHome): its dial's sensor goes unavailable when the board is unplugged or offline
  const dial = S[DIAL];
  const bedside = !dial ? null : dial.state === "unavailable" ? ["warn", "Bedside box", "Offline · unplugged, or off the Wi-Fi"]
    : ["ok", "Bedside box", `Online · dial at ${Math.round(+dial.state || 0)}%`];

  // the nightly backup: a night missed (over 36 h since the last good one) is worth a look, a failure more so
  const bk = S[BACKUP];
  const bkAge = ageMs(bk?.attributes?.at);
  const backupTile = !bk ? null : bk.state === "failed" ? ["bad", "Backup", `Failed ${ago(bkAge)} · ${esc(String(bk.attributes.error ?? "").slice(0, 80))}`]
    : bkAge > 36 * 3600_000 ? ["warn", "Backup", `Last one ${ago(bkAge)}`]
    : ["ok", "Backup", `Google Drive · ${ago(bkAge)} · ${bk.attributes.mb} MB · ${bk.attributes.kept} kept`];

  // downloads (qBittorrent, through the core): one calm line, the overall progress rather than a list
  const tor = S[TORRENTS];
  const torItems = (tor?.attributes?.items ?? []).filter((t) => t.state !== "done");
  const torDone = torItems.reduce((n, t) => n + t.size * t.progress, 0), torSize = torItems.reduce((n, t) => n + t.size, 0);
  const mbps = (b) => b >= 1024 ** 2 ? `${(b / 1024 ** 2).toFixed(1)} MB/s` : `${Math.round(b / 1024)} KB/s`;
  // behind the VPN (docker-compose.vpn.yml): {up, country}; null where there's no VPN
  const vpn = tor?.attributes?.vpn;
  const viaVpn = vpn?.up ? ` · VPN: ${esc(vpn.country ?? "connected")}` : "";
  const downloadsTile = !tor ? null : tor.state === "unavailable" ? ["warn", "Downloads", "qBittorrent (or its VPN) isn't answering"]
    : vpn && !vpn.up ? ["warn", "Downloads", `${torItems.length ? `${torItems.length} paused` : "Paused"} · VPN reconnecting`]
    : torItems.length ? ["ok", "Downloads", `${torItems.length} downloading · ${torSize ? Math.round(torDone / torSize * 100) : 0}% · ${mbps(tor.attributes.speed ?? 0)}${viaVpn}`]
    : ["ok", "Downloads", (tor.attributes.done_today ? `Idle · ${tor.attributes.done_today} finished today` : "Idle") + viaVpn];

  const tiles = [
    conn?.connected ? ["ok", "Home Assistant", `Connected${conn.haVersion ? ` · ${esc(conn.haVersion)}` : ""}`] : ["bad", "Home Assistant", "Reconnecting…"],
    sup,
    svcTile("music_sync", "Music sync", () => is(SYNC, "on") ? `Following the music · ${esc(st(MODE))}` : "Idle, ready", "Not running"),
    svcTile("announce", "Voice", () => "Ready to speak", "Not running"),
    svcTile("presence", "Presence", () => is(HOME, "on") ? "Home" : is(HOME, "off") ? "Away · lights off" : "Running"),
    svcTile("core", "State service", () => "Serving the API", "Not running"),
    svcTile("tasks", "Task worker", () => +st(TASKS) ? `Running ${st(TASKS)} task${+st(TASKS) > 1 ? "s" : ""}` : "Idle, ready", "Not running"),
    feedTile("Hargreaves Lansdown", INVEST, "investments", 180, 540),
    feedTile("Trading 212", T212, "investments", 90, 300),
    photosTile(svcTile), bondsTile(),
    cal, weather, bulbs, tvTile,
    ...(bedside ? [bedside] : []),
    ...(backupTile ? [backupTile] : []),
    ...(downloadsTile ? [downloadsTile] : []),
  ];
  const bad = tiles.filter((t) => t[0] === "bad").length;
  const warn = tiles.filter((t) => t[0] === "warn").length;
  const [cls, text] = bad ? ["bad", `${bad} problem${bad > 1 ? "s" : ""}`] : warn ? ["warn", `${warn} to check`] : ["", "All systems normal"];
  return `
    <div class="card-head"><div class="card-title">${I.pulse} System health</div><span class="health-pill ${cls}"><i></i>${text}</span></div>
    <div class="tiles">${tiles.map(([lvl, name, detail]) => `<div class="tile ${lvl}"><i class="tdot"></i><div><b>${name}</b><span>${detail}</span></div></div>`).join("")}</div>
    ${taskList()}`;
});

// Photos: the set on screen, and how far the hourly task has got through the library
function photosTile(svcTile) {
  const lib = S[LIBRARY]?.attributes;
  const progress = lib ? (lib.remaining ? ` · ${st(LIBRARY)}% of library looked at` : " · whole library looked at") : "";
  return svcTile("photos", "Photos", () => {
    const n = +st(PHOTOS) || 0;
    return `${n ? `${n} ${is(GUEST, "on") ? "guest landscapes" : "on the frame"}` : "No set yet"}${progress}`;
  }, "Not running");
}
function bondsTile() {
  const e = S[BONDS];
  if (!e || e.state === "not set up") return ["idle", "Premium Bonds", "Not set up · needs the holder number"];
  const a = e.attributes;
  if (e.state === "error") return ["warn", "Premium Bonds", `Check failed · ${esc(String(a.last_error ?? "").slice(0, 90))}`];
  if (e.state === "waiting") return ["idle", "Premium Bonds", "Waiting for the first draw check"];
  return ["ok", "Premium Bonds", `${e.state === "won" ? "Prize" : "No prize"} in ${esc(monthName(a.last_draw))}${a.last_checked ? ` · checked ${ago(ageMs(a.last_checked))}` : ""}`];
}

// Background tasks under the health tiles: what's running, and what finished in the last day.
// Background tasks and jobs: the latest few, running ones first; each opens its panel with the live log (openJob)
const TASK_LVL = { running: "ok", queued: "idle", done: "ok", failed: "bad", cancelled: "idle" };
const taskWhen = (t) => t.status === "running" ? `${Math.round((t.progress ?? 0) * 100)}% · ${esc(t.message ?? "working")}`
  : t.status === "queued" ? "Queued" : `${t.status[0].toUpperCase()}${t.status.slice(1)} ${ago(Date.now() - Date.parse(t.finished_at ?? t.created_at))}`;
function taskList() {
  const recent = at(TASKS, "recent") ?? [];
  const live = recent.filter((t) => t.status === "running" || t.status === "queued");
  const rows = [...live, ...recent.filter((t) => !live.includes(t) && Date.parse(t.finished_at ?? t.created_at) > Date.now() - 3 * 86_400_000)].slice(0, 8);
  if (!rows.length) return "";
  return `<div class="tasks"><span class="label">Background tasks · tap one for its log</span>${rows.map((t) =>
    `<button class="task ${TASK_LVL[t.status] ?? "idle"} ${t.status}" data-act="job" data-v="${t.id}"><i class="tdot"></i><b>${esc(t.title)}</b><span>${taskWhen(t)}</span></button>`).join("")}</div>`;
}

// One job's panel: what it is, how it went, and its output, live while it runs. The output comes from the server's
// hostwatch, which follows data/tasks/<id>/output.log while this panel asks (every 15 s), through Home Assistant.
let JOB = null; // {id, lines, unsub, timer, missing}
const JOB_SHOW = 800;
const clock = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }) : "";
function jobHead() {
  const dlg = $("#job");
  if (!JOB || !dlg?.open) return;
  const t = (at(TASKS, "recent") ?? []).find((x) => x.id === JOB.id) ?? { id: JOB.id, title: `Job ${JOB.id}`, status: "unknown" };
  const took = t.started_at && t.finished_at ? Math.round((Date.parse(t.finished_at) - Date.parse(t.started_at)) / 1000) : null;
  const r = t.result ?? {};
  dlg.querySelector(".job-head").innerHTML = `
    <span class="ev-cal job-${TASK_LVL[t.status] ?? "idle"}"><i></i>${esc(t.status)} · ${esc(t.kind ?? "job")} · #${t.id}</span>
    <h3>${esc(t.title)}</h3>
    <p class="job-meta">${[t.created_by && `By ${esc(t.created_by)}`, t.started_at && `started ${clock(t.started_at)}`,
      took != null ? `took ${took < 120 ? `${took} s` : `${Math.round(took / 60)} min`}` : t.status === "running" ? taskWhen(t) : ""].filter(Boolean).join(" · ")}</p>
    ${t.error ? `<pre class="job-err">${esc(String(t.error).slice(-1200))}</pre>` : ""}
    ${r.files?.length ? `<p class="job-meta">Wrote ${r.files.map((f) => `<code>${esc(f)}</code>`).join(" ")}</p>` : ""}`;
}
function jobLines(lines, replace) {
  const log = $("#job .job-log");
  if (!log) return;
  if (replace) { JOB.lines = []; log.innerHTML = ""; }
  JOB.lines.push(...lines);
  const end = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.querySelector(".srv-empty")?.remove();
  log.insertAdjacentHTML("beforeend", lines.map(([t, , lvl, text]) =>
    `<div class="ll ${lvl}"><time>${srvTime(t)}</time><span>${esc(text)}</span></div>`).join(""));
  while (log.childElementCount > JOB_SHOW) log.firstElementChild.remove();
  if (!log.childElementCount) log.innerHTML = `<p class="srv-empty">${JOB.missing ? "No output yet." : "Nothing printed yet."}</p>`;
  if (end || replace) log.scrollTop = log.scrollHeight;
}
async function openJob(id) {
  closeJob();
  const dlg = $("#job");
  JOB = { id, lines: [], unsub: null, timer: null, missing: false };
  dlg.innerHTML = `<form method="dialog" class="ev-close"><button aria-label="Close">×</button></form>
    <div class="job-head"></div><div class="job-log srv-log" role="log"><p class="srv-empty">Fetching the log…</p></div>`;
  dlg.showModal();
  jobHead();
  if (DEMO) return jobLines(demoJobLog(id), true);
  try {
    JOB.unsub = await conn.subscribeEvents((ev) => {
      const d = ev.data ?? {};
      if (!JOB || d.job !== JOB.id) return;
      JOB.missing = !!d.missing;
      jobLines(d.lines ?? [], !!d.backlog);
    }, "hostwatch");
  } catch { /* not an admin: the ask below says so */ }
  const ask = (hello) => conn.connected && conn.sendMessagePromise({ type: "fire_event", event_type: "hostwatch_watch", event_data: { job: id, hello } })
    .catch(() => { const l = $("#job .job-log"); if (l) l.innerHTML = `<p class="srv-empty">Can't read the log from here (it needs an admin login).</p>`; });
  ask(true);
  JOB.timer = setInterval(() => ask(false), 15_000);
}
function closeJob() {
  if (!JOB) return;
  clearInterval(JOB.timer);
  JOB.unsub?.();
  JOB = null;
}
$("#job")?.addEventListener("close", closeJob); // the × or Escape: stop asking for the log
const demoJobLog = (id) => {
  const t0 = Date.now() / 1000 - 120;
  return ["checking 3 shops", "argos: not yet", "currys: not yet", "game: in stock (£479)", "NOTIFY[ps5]: PS5 in stock at Game",
    "notified the phone", "wrote results.csv"].map((m, i) => [t0 + i * 3, "job", m.startsWith("game") ? "warn" : "info", m]);
};

section("#foot", () => [], () => `
  <div><span class="svc"><span class="dot ${conn?.connected ? "ok" : "bad"}" id="conn-dot"></span><span id="conn-label">${conn?.connected ? "Live" : "Connecting…"}</span></span>
  <span class="svc">${LIGHTS.length} lights · music sync · desk · TV</span></div>
  <a href="/home-hub/home" target="_top" style="color:inherit">Classic dashboard →</a>`);

// ── ambient colour field ─────────────────────────────────────────
function ambient() {
  const cols = LIGHTS.filter((l) => is(l.id, "on")).map((l) => rgbOf(S[l.id]));
  // album colours only when chosen ("Album art"); by default the page follows the lamps, which follow the music
  const palette = st(COLOURS) === "Album art" ? (at(NOW, "palette") ?? []).map(hexToRgb) : [];
  const music = is(SYNC, "on") && at(NOW, "player_state") === "playing" && palette.length;
  const pool = music ? [...palette, ...cols] : cols;
  const hour = new Date().getHours();
  const fallback = hour >= 21 || hour < 6 ? [[60, 50, 140], [20, 70, 120], [90, 40, 90]] : [[255, 150, 80], [110, 80, 230], [40, 150, 190]];
  const pick = (i) => (pool.length ? pool[i % pool.length] : fallback[i]);
  const root = document.documentElement.style;
  ["--a1", "--a2", "--a3"].forEach((v, i) => root.setProperty(v, pick(i).join(",")));
  document.body.classList.toggle("dim", !cols.length && !music);
  const bpm = parseFloat(st(TEMPO));
  const beat = Number.isFinite(bpm) && is(SYNC, "on") ? `${(60 / bpm).toFixed(3)}s` : "0.5s";
  $("#hub").style.setProperty("--beat", beat);
  $("#music")?.classList.toggle("live", is(SYNC, "on") && Number.isFinite(bpm));
  const bpmEl = $("#music-bpm");
  if (bpmEl) {
    bpmEl.innerHTML = Number.isFinite(bpm) && is(SYNC, "on") ? `<b>${Math.round(bpm)}</b> BPM${at(TEMPO, "locked") ? " · locked" : ""}`
      : is(SYNC, "on") ? "finding the beat…" : "idle";
  }
}

// ── clock, greeting, countdowns ──────────────────────────────────
function tick() {
  const d = new Date();
  const h = d.getHours();
  if (AMBIENT && $("#amb-time")) {
    $("#amb-time").textContent = `${String(h).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    $("#amb-date").textContent = d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  }
  $("#clock").innerHTML = `${String(h).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}<span class="sec">${String(d.getSeconds()).padStart(2, "0")}</span>`;
  $("#date").textContent = d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  $("#hello").textContent = h < 5 ? "Still up" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  const left = $("#sleep-left");
  if (left) left.textContent = sleepLeft(left.dataset.ends);
  document.querySelectorAll(".progress").forEach((el) => {
    const dur = Number(el.dataset.dur);
    const since = el.dataset.playing === "true" ? Date.now() / 1000 - Number(el.dataset.at) : 0;
    const pos = clamp(Number(el.dataset.pos) + since, 0, dur);
    el.style.setProperty("--p", `${(pos / dur) * 100}%`);
    el.querySelector(".t-pos").textContent = fmtTime(pos);
    el.querySelector(".t-left").textContent = `-${fmtTime(dur - pos)}`;
  });
  document.querySelectorAll("[data-starts]").forEach((el) => {
    const mins = Math.round((new Date(el.dataset.starts) - d) / 60000);
    el.textContent = mins <= 0 ? "now" : mins < 60 ? `in ${mins} min` : mins < 1440 ? `in ${Math.floor(mins / 60)}h ${mins % 60}m` : "";
  });
  document.querySelectorAll("[data-until]").forEach((el) => {
    const until = el.dataset.until && new Date(el.dataset.until);
    if (!until) return;
    const s = Math.max(0, Math.round((until - d) / 1000));
    el.textContent = `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
  });
}

// The welcome button sends a ring of arc-reactor light out across the Hub.
function welcomeBurst(el) {
  const r = el.getBoundingClientRect();
  const burst = document.createElement("i");
  burst.className = "arc-burst";
  burst.style.left = `${r.left + 34}px`;
  burst.style.top = `${r.top + 34}px`;
  document.body.append(burst);
  burst.addEventListener("animationend", () => burst.remove());
  setTimeout(() => burst.remove(), 2000);
  toast("Welcome home, Sid");
}

// ── interaction ───────────────────────────────────────────────────
document.addEventListener("click", (ev) => {
  const el = ev.target.closest("[data-act]");
  if (!el || el.tagName === "INPUT") return;
  const { act, id, v } = el.dataset;
  if (act === "music") return call("script", "music_command", { command: v });
  if (act === "sleep-mins") { sleepMins = Number(v); lastSig["#sleep"] = null; return renderAll(); }
  if (act === "sleep-pick") { sleepPick = sleepPick === v ? null : v; lastSig["#sleep"] = null; return renderAll(); }
  if (act === "sleep-start") {
    const p = (at(PLAYLISTS, "playlists") ?? []).find((x) => x.uri === sleepPick);
    if (!p) return;
    toast(`Starting ${p.name} on the TV…`);
    sleepPick = null;
    return call("script", "sleep_timer_start", { playlist: p.uri, name: p.name, minutes: sleepMins });
  }
  if (act === "q-more") { queueAll = !queueAll; lastSig["#music"] = null; return renderAll(); }
  if (act === "q-skip") {
    const t = (at(QUEUE, "queue") ?? [])[Number(v)];
    toast(`Playing ${t?.name ?? "it"}…`);
    return call("script", "spotify_queue", { action: "skip", index: Number(v) });
  }
  if (act === "q-add") {
    const t = (at(SEARCH, "results") ?? []).find((x) => x.uri === v);
    toast(`Added ${t?.name ?? "it"} to the queue`);
    return call("script", "spotify_queue", { action: "add", uri: v });
  }
  if (act === "q-clear") {
    queueQuery = queueSearched = ""; lastSig["#music"] = null; renderAll();
    return call("script", "spotify_queue", { action: "clear" });
  }
  if (act === "sleep-extend") return call("script", "sleep_timer_extend", { minutes: 15 });
  if (act === "sleep-cancel") return call("script", "sleep_timer_cancel", {});
  if (act === "strip-hs") return call("light", "turn_on", { entity_id: STRIP, hs_color: v.split(",").map(Number) });
  // Mouse/touch presses are handled on pointerdown (so holding repeats); a click with no pointer is the keyboard.
  if (act === "tv-key") return ev.detail === 0 ? tvKey(v) : undefined;
  if (act === "tv-power") return call("media_player", is(TV, "on") ? "turn_off" : "turn_on", { entity_id: TV });
  if (act === "tv-mute") return call("media_player", "volume_mute", { entity_id: TV, is_volume_muted: !at(TV, "is_volume_muted") });
  if (act === "tv-app") { toast(`Opening ${el.dataset.name}…`); return call("media_player", "play_media", { entity_id: TV, media_content_type: "app", media_content_id: v }); }
  if (act === "job") return openJob(Number(v));
  if (act === "read-open") return openReader(v);
  if (act === "read-done") {
    if (READING === v) $("#reader").close();
    toast("Removed from Read later");
    return call("script", "read_later", { action: "done", id: v });
  }
  if (act === "holding") {
    openHolding = { sedol: v, range: "1Y" };
    const dlg = $("#holding");
    dlg.showModal();
    return renderHolding();
  }
  if (act === "h-range") { openHolding.range = v; return renderHolding(); }
  if (act === "inv-range") { invRange = v; lastSig["#invest"] = null; return renderAll(); }
  if (act === "inv-all") { invAll = !invAll; lastSig["#invest"] = null; return renderAll(); }
  if (act === "inv-src") { invSrc = v; invAll = false; lastSig["#invest"] = null; return renderAll(); }
  if (act === "money") {
    showMoney = !showMoney;
    try { localStorage.hubShowMoney = showMoney ? "1" : "0"; } catch { /* private mode */ }
    lastSig["#invest"] = null;
    renderHolding();
    return renderAll();
  }
  if (act === "event") return calEvents?.[el.dataset.i] && openEvent(calEvents[el.dataset.i]);
  const domain = id.split(".")[0];
  if (act === "light") call("light", "toggle", { entity_id: id });
  else if (act === "toggle") call(domain, "toggle", { entity_id: id });
  else if (act === "script") {
    if (id === "script.welcome_home") welcomeBurst(el);
    call("script", "turn_on", { entity_id: id });
  }
  else if (act === "select") call(domain, "select_option", { entity_id: id, option: v });
});
document.addEventListener("input", (ev) => {
  if (ev.target.matches?.(".rl-add input")) { readUrl = ev.target.value; return; }
  if (ev.target.matches?.(".q-search input")) queueQuery = ev.target.value;
  if (ev.target.matches?.(".pl-search input")) { // filter in place: no re-render, so the keyboard stays up
    plFilter = ev.target.value;
    const pls = [...$("#sleep").querySelectorAll(".pl")];
    for (const b of pls) b.hidden = !plMatch(b.title);
    $("#sleep .pl-none").hidden = pls.some((b) => !b.hidden);
  }
});
document.addEventListener("submit", (ev) => {
  if (ev.target.closest?.("[data-form=read-add]")) {
    ev.preventDefault();
    const url = readUrl.trim();
    if (!/^https?:\/\//i.test(url)) return toast("That isn't a web link");
    readUrl = "";
    ev.target.querySelector("input").value = "";
    ev.target.querySelector("input").blur();
    toast("Saving it to Read later…");
    return call("script", "read_later", { action: "add", url });
  }
  const form = ev.target.closest?.("[data-form=q-search]");
  if (!form) return;
  ev.preventDefault();
  const q = queueQuery.trim();
  if (!q) return;
  queueSearched = q;
  form.querySelector("input")?.blur(); // the phone's keyboard down, so the results are in view
  lastSig["#music"] = null;
  renderAll();
  call("script", "spotify_queue", { action: "search", q });
});
document.addEventListener("toggle", (ev) => {
  if (ev.target.matches?.("details.tune")) tuneOpen = ev.target.open;
  if (ev.target.matches?.("details.strip-more")) stripCustom = ev.target.open;
}, true);
document.addEventListener("input", (ev) => {
  const el = ev.target;
  if (!el.matches(".slider")) return;
  el.style.setProperty("--p", `${((el.value - el.min) / (el.max - el.min)) * 100}%`);
  if (el.dataset.act === "bri") {
    const light = el.closest(".light");
    light.style.setProperty("--b", (el.value / 100).toFixed(2));
    light.querySelector(".light-meta").textContent = `${el.value}%`;
  } else if (el.dataset.act === "strip-hue") {
    el.closest(".strip-ctl").querySelector(".sat").style.setProperty("--h", el.value);
  } else {
    const out = el.parentElement.querySelector(".value");
    if (out) out.textContent = `${el.dataset.id === SENS ? Number(el.value).toFixed(2) : el.value}${el.dataset.unit ?? ""}`;
  }
});
document.addEventListener("change", (ev) => {
  const el = ev.target;
  if (!el.matches(".slider")) return;
  if (el.dataset.act === "bri") call("light", "turn_on", { entity_id: el.dataset.id, brightness_pct: Number(el.value) });
  else if (el.dataset.act?.startsWith("strip-")) {
    const box = el.closest(".strip-ctl");
    const hs = [Number(box.querySelector(".hue").value), Number(box.querySelector(".sat").value)];
    call("light", "turn_on", { entity_id: STRIP, hs_color: hs });
  }
  else call("input_number", "set_value", { entity_id: el.dataset.id, value: Number(el.value) });
});
// Hold a card still while a slider in it is being dragged, then catch up.
// Remote keys: press once on touch-down, and keep repeating while the arrows or volume are held.
let holdTimer, holdRepeat;
function stopHold() {
  clearTimeout(holdTimer);
  clearInterval(holdRepeat);
  if (busy.delete("#tv")) renderAll(); // catch the card up once the key is released
}
document.addEventListener("pointerdown", (ev) => {
  const b = ev.target.closest?.('[data-act="tv-key"]');
  if (!b || b.disabled) return;
  const key = b.dataset.v;
  tvKey(key);
  if (b.hasAttribute("data-hold")) {
    busy.add("#tv"); // don't rebuild the button under the finger while it's held
    holdTimer = setTimeout(() => { holdRepeat = setInterval(() => tvKey(key), 140); }, 380);
  }
});
document.addEventListener("pointerup", stopHold);
document.addEventListener("pointercancel", stopHold);
window.addEventListener("blur", stopHold);
document.addEventListener("contextmenu", (ev) => { if (ev.target.closest?.(".remote")) ev.preventDefault(); }); // no long-press menu
// a card being touched isn't redrawn under the finger (a live update between touch and lift could put the tap on a
// freshly drawn neighbour: Party pressed, Chill ran); it catches up once the finger's off
document.addEventListener("pointerdown", (ev) => {
  const card = ev.target.closest(".slider, [data-act]")?.closest("section");
  if (card?.id) busy.add(`#${card.id}`);
});
document.addEventListener("pointerup", () => {
  if (!busy.size) return;
  setTimeout(() => { busy.clear(); renderAll(); }, 900);
});

// ── TV mode: the remote's arrows move a focus ring to the nearest control in that direction ──
const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), summary, a[href]';
function focusables() {
  const scope = document.querySelector("dialog[open]") || document; // an open panel keeps the focus inside it
  return [...scope.querySelectorAll(FOCUSABLE)].filter((el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
  });
}
// Identifies "the same control" across a re-render, which builds new elements.
function focusKey(el) {
  if (!el || el === document.body || !el.dataset) return null;
  return [el.tagName, el.dataset.act, el.dataset.id, el.dataset.v, el.dataset.i, el.getAttribute("aria-label")].join("|");
}
function moveFocus(dir) {
  const items = focusables();
  const cur = document.activeElement;
  if (!items.length) return;
  if (!items.includes(cur)) {
    (items.find((el) => el.classList.contains("hero")) || items[0]).focus();
    return;
  }
  const a = cur.getBoundingClientRect();
  const ax = a.left + a.width / 2, ay = a.top + a.height / 2;
  let best = null, bestScore = Infinity;
  for (const el of items) {
    if (el === cur) continue;
    const b = el.getBoundingClientRect();
    const dx = b.left + b.width / 2 - ax, dy = b.top + b.height / 2 - ay;
    const along = { right: dx, left: -dx, down: dy, up: -dy }[dir];
    if (along <= 4) continue; // only things that are actually that way
    const across = dir === "left" || dir === "right" ? Math.abs(dy) : Math.abs(dx);
    const score = along + across * 2.5; // prefer straight ahead over diagonal
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) {
    best.focus({ preventScroll: true });
    revealFocused(best);
  }
}
// Scroll just enough to show the focused control, except near either end of the page: the header has nothing to
// focus, so "just enough" would leave it cut off when you come back up. There, go all the way.
function revealFocused(el) {
  const r = el.getBoundingClientRect();
  const top = r.top + scrollY, bottom = top + r.height, margin = 90;
  const pageEnd = document.documentElement.scrollHeight;
  // If the control would be on screen with the page at the very top (or bottom), go all the way there.
  if (bottom + margin <= innerHeight) scrollTo({ top: 0, behavior: "smooth" });
  else if (top - margin >= pageEnd - innerHeight) scrollTo({ top: pageEnd, behavior: "smooth" });
  else el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
}
document.addEventListener("keydown", (ev) => {
  if (!TV_MODE) return;
  const dir = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" }[ev.key];
  if (!dir) return;
  if (document.activeElement?.matches?.('input[type="range"]') && (dir === "left" || dir === "right")) return; // sliders slide
  ev.preventDefault();
  moveFocus(dir);
}, true);
// Called by the TV app's Back button: close an open panel and say so, or let the app go back.
window.hubBack = () => {
  const open = document.querySelector("dialog[open]");
  if (!open) return false;
  open.close();
  return true;
};

// ── boot ──────────────────────────────────────────────────────────
async function startDemo() {
  const { demo } = await import("./demo.js");
  const { entities, events } = demo();
  try { // the guest landscapes (freely licensed), if this machine has fetched them
    const set = await (await fetch("../photos-guest/set.json")).json();
    entities[PHOTOS].attributes.photos = set;
    entities[PHOTOS].state = String(set.length);
  } catch { /* no photos card */ }
  S = entities;
  conn = { connected: true, haVersion: "demo" };
  calEvents = events;
  calFetchedAt = Date.now();
  setLive(true);
  renderAll(true);
  startPhotos();
  startServer();
}

async function connect() {
  const auth = await getAuth({
    hassUrl: location.origin,
    loadTokens: async () => { try { return JSON.parse(localStorage.hassTokens); } catch { return null; } },
    saveTokens: (data) => { try { localStorage.hassTokens = JSON.stringify(data); } catch { /* private mode */ } },
  });
  if (location.search.includes("auth_callback")) history.replaceState(null, "", location.pathname);
  return createConnection({ auth });
}

function setLive(ok) {
  const dot = $("#conn-dot");
  const label = $("#conn-label");
  if (dot) dot.className = `dot ${ok ? "ok" : "bad"}`;
  if (label) label.textContent = ok ? "Live" : "Reconnecting…";
}

// ── Server: a machine's vitals and live log (hostwatch/ on it). It streams through Home Assistant only while this
// card is on screen: every 15 s the Hub fires hostwatch_watch, and the machine answers with hostwatch events. Built
// once and updated in place, not through section(): a log has to append, not re-render.
const SRV_KEEP = 800; // lines kept per machine
const SRV_SHOW = 500; // lines in the view
const SRV = { hosts: {}, host: null, src: "all", level: "all", q: "", paused: false, held: 0, watching: false, timer: null, built: false };
const srvEl = (sel) => $("#server")?.querySelector(sel);
const gb = (b) => b == null ? "–" : (b / 1e9).toFixed(b < 10e9 ? 1 : 0);
const srvTime = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const srvUp = (s) => s == null ? ["–", ""] : s < 3600 ? [Math.floor(s / 60), "min"] : s < 172800 ? [Math.floor(s / 3600), "hours"] : [Math.floor(s / 86400), "days"];
function srvBuild() {
  const card = $("#server");
  if (!card || SRV.built) return;
  SRV.built = true;
  card.innerHTML = `
    <div class="card-head"><div class="card-title">${I.server} Server <span class="srv-host"></span></div>
      <span class="health-pill srv-pill"><i></i><span>Waiting…</span></span></div>
    <div class="seg srv-hosts" hidden></div>
    <div class="srv-vitals"></div>
    <div class="srv-tools">
      <div class="seg srv-level" role="group" aria-label="Show">${[["all", "All"], ["warn", "Warnings"], ["error", "Errors"]].map(([k, l]) =>
        `<button data-srv-level="${k}" aria-pressed="${k === "all"}">${l}</button>`).join("")}</div>
      <select class="srv-src" aria-label="Source"><option value="all">Everything</option></select>
      <input type="search" name="srv-q" placeholder="Filter…" autocomplete="off" spellcheck="false" aria-label="Filter the log">
      <button class="ghost srv-pause" aria-pressed="false">Pause</button>
    </div>
    <div class="srv-logwrap"><div class="srv-log" role="log" aria-live="off"><p class="srv-empty">Waiting for the server…</p></div>
      <button class="srv-jump" hidden>Jump to latest</button></div>`;
  const log = srvEl(".srv-log");
  log.addEventListener("scroll", () => { if (srvAtEnd()) { SRV.held = 0; srvEl(".srv-jump").hidden = true; } }, { passive: true });
  srvEl(".srv-jump").addEventListener("click", () => { log.scrollTop = log.scrollHeight; });
  srvEl(".srv-src").addEventListener("change", (e) => { SRV.src = e.target.value; srvRedraw(); });
  srvEl("input").addEventListener("input", (e) => { SRV.q = e.target.value.trim().toLowerCase(); srvRedraw(); });
  srvEl(".srv-pause").addEventListener("click", (e) => {
    SRV.paused = !SRV.paused;
    e.currentTarget.setAttribute("aria-pressed", SRV.paused);
    e.currentTarget.textContent = SRV.paused ? "Resume" : "Pause";
    if (!SRV.paused) srvRedraw();
    srvStatus();
  });
  card.addEventListener("click", (e) => {
    const lvl = e.target.closest("[data-srv-level]");
    if (lvl) {
      SRV.level = lvl.dataset.srvLevel;
      card.querySelectorAll("[data-srv-level]").forEach((b) => b.setAttribute("aria-pressed", b === lvl));
      srvRedraw();
    }
    const host = e.target.closest("[data-srv-host]");
    if (host) { SRV.host = host.dataset.srvHost; SRV.src = "all"; srvRedraw(); srvVitals(); srvHosts(); }
  });
}
const srvMatch = ([, src, lvl, text]) => (SRV.src === "all" || src === SRV.src)
  && (SRV.level === "all" || lvl === "error" || (SRV.level === "warn" && lvl === "warn"))
  && (!SRV.q || text.toLowerCase().includes(SRV.q) || src.toLowerCase().includes(SRV.q));
const srvRow = ([t, src, lvl, text]) =>
  `<div class="ll ${lvl}"><time>${srvTime(t)}</time><b class="src" style="--h:${hueOf(src)}">${esc(src)}</b><span>${esc(text)}</span></div>`;
function srvAtEnd() { const l = srvEl(".srv-log"); return !l || l.scrollHeight - l.scrollTop - l.clientHeight < 40; }
function srvRedraw() {
  const log = srvEl(".srv-log");
  const h = SRV.hosts[SRV.host];
  if (!log || !h) return;
  const rows = h.lines.filter(srvMatch).slice(-SRV_SHOW);
  log.innerHTML = rows.length ? rows.map(srvRow).join("")
    : `<p class="srv-empty">${h.lines.length ? "Nothing matches." : "No log lines yet."}</p>`;
  log.scrollTop = log.scrollHeight;
  SRV.held = 0;
  srvEl(".srv-jump").hidden = true;
  const sel = srvEl(".srv-src");
  const srcs = [...new Set(h.lines.map((l) => l[1]))].sort();
  if (sel.dataset.list !== srcs.join()) {
    sel.dataset.list = srcs.join();
    sel.innerHTML = `<option value="all">Everything</option>${srcs.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("")}`;
  }
  sel.value = srcs.includes(SRV.src) ? SRV.src : "all";
}
function srvAppend(lines) {
  const log = srvEl(".srv-log");
  const rows = lines.filter(srvMatch);
  if (!log || !rows.length || SRV.paused) return;
  const end = srvAtEnd();
  log.querySelector(".srv-empty")?.remove();
  log.insertAdjacentHTML("beforeend", rows.map(srvRow).join(""));
  while (log.childElementCount > SRV_SHOW) log.firstElementChild.remove();
  if (end) log.scrollTop = log.scrollHeight;
  else { SRV.held += rows.length; const j = srvEl(".srv-jump"); j.hidden = false; j.textContent = `${SRV.held} new · jump to latest`; }
}
function srvVitals() {
  const h = SRV.hosts[SRV.host];
  const box = srvEl(".srv-vitals");
  if (!box || !h) return;
  const v = h.vitals ?? {};
  const tile = (label, value, unit, frac, lvl = "") =>
    `<div class="vital ${lvl}"><span class="kicker">${label}</span><b>${value}<small>${unit}</small></b>${frac == null ? "" : `<div class="vbar"><i style="--v:${clamp(frac, 0, 1)}"></i></div>`}</div>`;
  const memF = v.mem_total ? v.mem_used / v.mem_total : null;
  const diskF = v.disk_total ? v.disk_used / v.disk_total : null;
  const wifiF = v.wifi_dbm == null ? null : (v.wifi_dbm + 90) / 60; // -90 dBm (unusable) .. -30 (next to the router)
  const cpu = v.cpu ?? (v.load != null && v.cores ? Math.min(100, v.load / v.cores * 100) : null);
  box.innerHTML = [
    tile(v.cpu != null ? "Processor" : "Load", cpu == null ? "–" : Math.round(cpu), "%", cpu == null ? null : cpu / 100, cpu > 90 ? "warn" : ""),
    v.temp != null ? tile("Temperature", Math.round(v.temp), "°C", (v.temp - 30) / 65, v.temp >= 90 ? "bad" : v.temp >= 80 ? "warn" : "") : "",
    tile("Memory", gb(v.mem_used), v.mem_total ? `of ${gb(v.mem_total)} GB` : "", memF, memF > .92 ? "warn" : ""),
    tile("Disk", gb(v.disk_used), v.disk_total ? `of ${gb(v.disk_total)} GB` : "", diskF, diskF > .95 ? "bad" : diskF > .88 ? "warn" : ""),
    v.wifi_dbm != null ? tile("Wi-Fi", v.wifi_dbm, "dBm", wifiF, v.wifi_dbm < -78 ? "warn" : "") : "",
    tile("Up", ...srvUp(v.uptime), null),
  ].join("");
  const name = srvEl(".srv-host");
  if (name) name.textContent = `· ${h.host}${h.os ? ` · ${h.os}` : ""}`;
}
function srvHosts() {
  const box = srvEl(".srv-hosts");
  const names = Object.keys(SRV.hosts);
  if (!box) return;
  box.hidden = names.length < 2;
  box.innerHTML = names.map((n) => `<button data-srv-host="${esc(n)}" aria-pressed="${n === SRV.host}">${esc(n)}</button>`).join("");
}
function srvStatus() {
  const pill = srvEl(".srv-pill");
  if (!pill) return;
  const h = SRV.hosts[SRV.host];
  const fresh = h && Date.now() - h.seen < 6000;
  pill.classList.toggle("live", !!fresh && !SRV.paused);
  pill.querySelector("span").textContent = SRV.paused ? "Paused" : fresh ? "Live" : h ? `Last heard ${ago(Date.now() - h.seen)}` : "Waiting…";
}
function onHostwatch(ev) {
  const d = ev.data ?? ev;
  if (!d?.host) return;
  const known = d.host in SRV.hosts;
  const h = SRV.hosts[d.host] ??= { host: d.host, lines: [], vitals: {}, seen: 0 };
  h.os = d.os; h.seen = Date.now();
  if (d.vitals && Object.keys(d.vitals).length) h.vitals = d.vitals;
  if (!SRV.host || (!known && /mac/i.test(SRV.hosts[SRV.host]?.os ?? "") && !/mac/i.test(d.os ?? ""))) {
    SRV.host = d.host; // first one heard; a server beats the Mac
    srvHosts(); srvVitals(); srvRedraw();
  }
  if (!known) srvHosts();
  const lines = d.lines ?? [];
  if (d.backlog) h.lines = lines.slice(-SRV_KEEP);
  else { h.lines.push(...lines); if (h.lines.length > SRV_KEEP) h.lines.splice(0, h.lines.length - SRV_KEEP); }
  if (d.host === SRV.host) {
    srvVitals();
    if (d.backlog) { if (!SRV.paused) srvRedraw(); } else srvAppend(lines);
  }
  srvStatus();
}
function srvWatch(on) {
  if (on === SRV.watching) return;
  SRV.watching = on;
  clearInterval(SRV.timer);
  if (!on || DEMO || !conn?.sendMessagePromise) return;
  const ask = (hello) => conn.connected && conn.sendMessagePromise({ type: "fire_event", event_type: "hostwatch_watch", event_data: { hello } })
    .catch((e) => { const l = srvEl(".srv-log"); if (l) l.innerHTML = `<p class="srv-empty">Can't ask the server for its log (${esc(e?.message || e?.code || e)}). It needs an admin login.</p>`; });
  ask(true);
  SRV.timer = setInterval(() => ask(false), 15_000);
}
function startServer() {
  const card = $("#server");
  if (!card || TV_MODE || AMBIENT) return;
  srvBuild();
  let visible = false;
  const update = () => srvWatch(visible && document.visibilityState === "visible");
  new IntersectionObserver((es) => { visible = es.some((e) => e.isIntersecting); update(); }).observe(card);
  document.addEventListener("visibilitychange", update);
  setInterval(srvStatus, 2000);
  if (DEMO) return import("./demo.js").then(({ demoServer }) => demoServer(onHostwatch));
  conn.subscribeEvents(onHostwatch, "hostwatch").catch(() => { /* not an admin: the card says so when it asks */ });
  conn.addEventListener("ready", () => { if (SRV.watching) { SRV.watching = false; update(); } }); // after a reconnect: the backlog again
}

// Read later: articles shared from the phone (the readlater service fetches each and records it in the voice), to read
// here or hear. The list is sensor.read_later; the text and the MP3 are files in HA's /local/read/ under random names.
const READ = "sensor.read_later";
let readUrl = ""; // the add box, kept across re-renders
const readMeta = (a) => a.status === "fetching" ? "Fetching…" : a.status === "failed" ? esc(a.error ?? "Couldn't read it")
  : [a.site && esc(a.site), a.minutes && `${a.minutes} min read`,
     a.audio ? `${Math.max(1, Math.round((a.audio_s ?? 0) / 60))} min to listen` : a.error ? esc(a.error) : "recording the voice…"].filter(Boolean).join(" · ");
section("#read", () => [READ], () => {
  const items = at(READ, "items") ?? [];
  const n = items.filter((a) => a.status !== "failed").length;
  return `<div class="card-head"><div class="card-title">${I.book} Read later</div>
      <span class="kicker">${n ? `${n} saved` : "Share a link from the phone"}</span></div>
    ${items.length ? `<ol class="rl-list">${items.map((a) => `<li class="rl-row ${a.status}">
        <button class="rl-open" ${a.status === "ready" ? `data-act="read-open" data-v="${esc(a.id)}"` : "disabled"}>
          <b>${esc(a.title)}</b><span>${readMeta(a)}</span></button>
        ${a.status === "ready" ? "" : `<button class="rl-x" data-act="read-done" data-v="${esc(a.id)}" aria-label="Remove">${I.x}</button>`}</li>`).join("")}</ol>`
      : `<p class="q-note">Nothing saved. On the phone, Share → Read later: it's here and on the TV to read, or to listen to.</p>`}
    <form class="q-search rl-add" data-form="read-add">
      <input type="search" inputmode="url" name="url" placeholder="Paste a link to read later…" value="${esc(readUrl)}" enterkeyhint="go" autocomplete="off" aria-label="Add a link"></form>`;
});

// One article, as a quiet page: the voice at the top (it carries on where you left it, on this device), then the text
let READING = null; // the open article's id
const readPos = (id, t) => { try { return t == null ? Number(localStorage.getItem(`rl:${id}`)) || 0 : localStorage.setItem(`rl:${id}`, String(Math.floor(t))); } catch { return 0; } };
async function openReader(id) {
  const a = (at(READ, "items") ?? []).find((x) => x.id === id);
  if (!a) return;
  READING = id;
  const dlg = $("#reader");
  dlg.innerHTML = `<form method="dialog" class="ev-close"><button aria-label="Close">×</button></form>
    <span class="ev-cal"><i></i>${[a.site && esc(a.site), a.minutes && `${a.minutes} min read`].filter(Boolean).join(" · ")}</span>
    <h3>${esc(a.title)}</h3>
    ${a.audio ? `<audio class="rl-audio" controls preload="metadata" src="${esc(a.audio)}"></audio>` : `<p class="job-meta">${esc(a.error ?? "The voice is still being recorded.")}</p>`}
    <div class="rl-text"><p class="srv-empty">Fetching the text…</p></div>
    <div class="rl-acts">${a.url ? `<a class="ghost" href="${esc(a.url)}" target="_blank" rel="noopener">Original page</a>` : ""}
      <button class="ghost" data-act="read-done" data-v="${esc(a.id)}">Done · remove it</button></div>`;
  dlg.showModal();
  const audio = dlg.querySelector("audio");
  if (audio) {
    audio.addEventListener("loadedmetadata", () => { const t = readPos(id); if (t > 5 && t < audio.duration - 5) audio.currentTime = t; }, { once: true });
    let saved = 0;
    audio.addEventListener("timeupdate", () => { if (Math.abs(audio.currentTime - saved) > 5) readPos(id, saved = audio.currentTime); });
  }
  const text = DEMO ? demoArticle() : await fetch(a.text).then((r) => (r.ok ? r.json() : null), () => null);
  if (READING !== id) return;
  dlg.querySelector(".rl-text").innerHTML = text?.paragraphs?.length
    ? text.paragraphs.map((p) => `<p>${esc(p)}</p>`).join("") : `<p class="srv-empty">Couldn't fetch the text.</p>`;
}
$("#reader")?.addEventListener("close", () => { $("#reader audio")?.pause(); READING = null; });
const demoArticle = () => ({ paragraphs: [
  "There is an hour before the street wakes up when nothing needs doing. The kettle ticks as it cools; the light is the colour of weak tea.",
  "It is tempting to fill it. A list, a podcast, the news. But the point of the hour is that it is empty, and that emptiness is the thing you got up early for.",
  "So leave the phone in the other room. Sit by the window. Let the day arrive at its own pace, and meet it when it does."] });

// ── phone: the Hub as pages you swipe between, with a tab bar (the TV app's pages, roughly) ──
// The cards move into a horizontal scroll-snap strip, one page per screen, each scrolling on its own; on a wider
// screen they go back into the grid. Only the browser's own scrolling moves anything: nothing animates by itself.
const PAGES = [
  ["home", "Home", I.home, [".top", ".stack"], ""],
  ["music", "Music", I.music, ["#music", "#sleep"], "Spotify isn't playing. Start something, or a scene, and it shows up here."],
  ["today", "Today", I.cal, ["#calendar", "#read", "#photos"], "Nothing on today."],
  ["money", "Money", I.chart, ["#invest"], ""],
  ["devices", "Devices", I.tv, ["#tv", "#desk", "#health", "#foot"], ""],
];
const PHONE = matchMedia("(max-width: 720px)");
let pager = null;
let homes = []; // where each moved card lived in the grid: [card, parent, next sibling], to put it back
function pageTo(i, smooth = true) {
  pager?.querySelector(".pager").scrollTo({ left: i * pager.querySelector(".pager").clientWidth, behavior: smooth ? "smooth" : "instant" });
}
function markTab(i) {
  pager?.querySelectorAll(".tabbar button").forEach((b, j) => b.setAttribute("aria-current", j === i ? "page" : "false"));
  try { sessionStorage.hubPage = PAGES[i][0]; } catch { /* private mode */ }
}
function paged(on) {
  const hub = $("#hub");
  if (on && !pager) {
    pager = document.createElement("div");
    pager.className = "paged-wrap";
    pager.innerHTML = `<div class="pager">${PAGES.map(([id, , , , empty]) =>
      `<div class="page" data-page="${id}">${empty ? `<p class="page-empty">${esc(empty)}</p>` : ""}</div>`).join("")}</div>
      <nav class="tabbar" aria-label="Pages">${PAGES.map(([id, label, icon], i) =>
        `<button data-page-tab="${i}" aria-current="false">${icon}<span>${label}</span></button>`).join("")}</nav>`;
    hub.append(pager); // in the document first: a card inside one already moved (the sleep card in .stack) is still found
    PAGES.forEach(([id, , , sels]) => {
      const page = pager.querySelector(`[data-page="${id}"]`);
      for (const sel of sels) {
        const el = $(sel);
        homes.push([el, el.parentNode, el.nextSibling]);
        page.insertBefore(el, page.querySelector(".page-empty"));
      }
    });
    document.documentElement.classList.add("paged");
    const strip = pager.querySelector(".pager");
    strip.addEventListener("scroll", () => markTab(Math.round(strip.scrollLeft / strip.clientWidth)), { passive: true });
    let start = 0;
    try { start = Math.max(0, PAGES.findIndex(([id]) => id === (location.hash.slice(1) || sessionStorage.hubPage))); } catch { /* */ }
    requestAnimationFrame(() => { pageTo(start, false); markTab(start); });
  } else if (!on && pager) {
    for (const [el, parent, next] of homes.reverse()) parent.insertBefore(el, next); // last moved first: siblings are back
    homes = [];
    pager.remove();
    pager = null;
    document.documentElement.classList.remove("paged");
  }
}
document.addEventListener("click", (ev) => {
  const tab = ev.target.closest?.("[data-page-tab]");
  if (!tab) return;
  const i = Number(tab.dataset.pageTab);
  const page = pager?.querySelectorAll(".page")[i];
  // the page you're on: back to its top; another: slide to it
  if (tab.getAttribute("aria-current") === "page") page?.scrollTo({ top: 0, behavior: "smooth" });
  else pageTo(i);
});
if (!TV_MODE && !AMBIENT) {
  paged(PHONE.matches);
  PHONE.addEventListener("change", (e) => paged(e.matches));
}

(async () => {
  tick();
  setInterval(tick, 1000);
  setInterval(ambient, 60_000);
  for (const { sel } of sections) $(sel).innerHTML = `<span class="skeleton">Loading…</span>`;
  if (DEMO) return startDemo();
  try {
    conn = await connect();
  } catch (err) {
    $("#room").innerHTML = `<p class="empty-note">Couldn't connect to Home Assistant (${esc(err)}). Open this page from Home Assistant's sidebar, or sign in at <a href="/" style="color:inherit">${esc(location.origin)}</a> first.</p>`;
    return;
  }
  setLive(true);
  const refreshHealth = () => { lastSig["#health"] = null; renderAll(); };
  conn.addEventListener("ready", () => { setLive(true); refreshHealth(); });
  conn.addEventListener("disconnected", () => { setLive(false); refreshHealth(); });
  setInterval(refreshHealth, 30_000); // ages ("refreshed 12 min ago") drift even when no entity changes
  let calKey = null;
  startServer();
  subscribeEntities(conn, (entities) => {
    S = entities;
    renderAll();
    startPhotos();
    const key = calIds().join();
    if (key !== calKey) { calKey = key; loadCalendars(); }
  });
  setInterval(() => conn.connected && loadCalendars(), 5 * 60_000);
})();
