# CLAUDE.md

Working notes for Claude on this repo. Keep this file current: when a change adds or alters a service, command,
convention, entity or gotcha, update it in the same commit as the change (and README.md for anything user-facing).

## What this is

One room in London run by Home Assistant (Docker, on a Mac) plus a few native macOS Python services: three WiZ
bulbs (two by the TV, one adaptive desk lamp) and a WiZ strip behind the TV, a TCL Google TV, music-reactive lighting, a custom dashboard (the
Hub), an iPhone widget, an Android TV app, investments (Hargreaves Lansdown, Trading 212) and a speaking "Welcome
home". README.md is the human-facing overview; this file is how to work on it safely.

Moving to two machines (built 2026-11-28 before the hardware arrived; server/README.md is the runbook): a mini PC
(wo-we P6-lite: Ryzen 5 3500U, 8 GB DDR4, 256 GB NVMe, x86_64) on Debian 13 (Python 3.13) as the always-on server
under systemd (`server/home-stack.service`, installed once .env exists; `./home` asks systemd there), and the Mac
running only `HOME_ONLY=music_sync,announce` against it (`HOME_DOCKER=0`, HA_URL/HA_HTTP/CORE_URL pointing at the
server). `stack.pick` applies HOME_ONLY/HOME_SKIP. A Raspberry Pi was ordered first and cancelled; the scripts still
work on one. `server/check-hardware [--stress N]` (memory modules, SMART, network, Bluetooth via bleak, VA-API,
temperatures) runs before anything is moved. The home-state MCP also runs there over HTTP (`home_mcp --http`, port
8792): each request's Bearer token is checked with the core (GET /v1/me) and used for the calls, so the core enforces
its scopes; never let an empty token reach `client.call` (it falls back to the admin token). Claude on the Mac
follows the core via `~/.config/home-core/url` (skill) and `bin/install-mcp` (Desktop's CORE_URL env), both set by
`server/use-server`.
Keep new code portable: no macOS-only command without a `shutil.which` guard (scutil, ioreg, say, pbcopy,
osascript); `ping -W` on Linux vs `-t` on macOS; adb from the SDK on the Mac, `/usr/bin/adb` on Linux; secrets
via `keyring` (the Keychain on the Mac, `FileKeyring` in data/secrets/ on Linux). Test Linux changes in
`docker run --platform linux/amd64 debian:trixie` (the server) with only `git ls-files -co --exclude-standard`
copied in (never .env or data/). The public hostnames (Cloudflare Tunnel) and the server's address are personal:
never in the repo.

The Cloudflare Tunnel (`cloudflared`, profile `tunnel`, TUNNEL_TOKEN in .env) went live on the Mac on 2026-11-28; its
route points at `http://homeassistant:8123`, which docker-compose.server.yml maps to 127.0.0.1 on the server. Home
Assistant's http settings are in `.storage/http` (`data.stable`), not configuration.yaml (ignored after
`yaml_migration_done`); `use_x_forwarded_for` + `trusted_proxies` there, edited only with HA stopped, or every tunnel
request is a 400 ("not set-up for reverse proxies"). Its `pending` slot is not applied at startup: write `stable`.

## The rules that matter most

- **The GitHub repo is public.** Never commit `.env`, `data/`, `homeassistant/config/`, logs, APKs, `.shortcut`
  files, screenshots showing personal data, or anything with money amounts, holdings, fund codes, calendar entries,
  addresses, MACs or secret keys/webhook ids. Stage files by path, read `git status` and the diff before every commit.
  `bin/check-commit` is the pre-commit hook (`ln -sf ../../bin/check-commit .git/hooks/pre-commit`); it blocks the
  obvious cases. Never bypass it with `--no-verify`, and never put real figures in tests, even as "secrets".
- **Commit and push after every change** (the user wants GitHub current). Never rewrite history or force-push
  without the user explicitly asking.
- **Services don't reload themselves.** After editing a service's Python, run `./home reload` and check its live
  output (the sensor it publishes, the widget feed...) before saying it works. Tests run on hand-written fixtures and
  can't see a stale process; this once left the widget's bulb taps silently dead.
- **Hargreaves Lansdown locks the account after a few failed logins.** Never loop or retry logins, never delete
  `data/investments/HALTED` yourself, and leave `python -m investments login` for the user to run. To inspect HL
  pages, reuse the saved session and stop if `HL().logged_in()` is false. `tests/test_investments.py` encodes the rules.
  One exception, because nothing has been sent yet: a stage-1 login page that won't load or has no `hl_vt` token
  raises `NotSent` and is tried next round; MAX_NOT_SENT (6) in a row halts. (A bad page right after boot on
  2026-11-14 halted HL for a week.) Anything after stage 1 is posted still halts at once.
  Second exception (the user asked, 2026-11-25, after a timeout halted HL for three days): a login the network cut
  off (`refresh`'s catch-all: timeout, dropped connection) halts with `retry_once`, and the service makes ONE
  automatic login RETRY_AFTER_S (30 min) later (`hl.take_retry`, which uses the allowance up before going). If that
  fails too it stays halted for the user; HL rejecting the details never retries; the allowance comes back only
  after a refresh succeeds (`hl.recovered`). The code does this, not you: the rules above still bind you.
  HL ends idle sessions, so hourly refreshes (and every restart) each logged in, and the cap halted it
  (2026-11-28, 9 logins by 11:34). Now `watch` loads the portfolio page every KEEPALIVE_S (10 min) between refreshes
  (`logged_in()`, never a login; a session that has gone waits for the next refresh), and a restart waits for the
  next scheduled refresh (`first_hl_due`, data/investments/last_hl_refresh). The cap stays at 8.
  That page was HL's Queue-it waiting room (queue.hl.co.uk): `_get` follows its one JavaScript redirect like a
  browser, which lands back on the real page with a queueittoken unless there's a real queue.
- **Things here are physical.** Lights, the TV and speech happen in the user's room. Test with harmless paths first
  (the `ping` webhook, a neutral phrase), put lamps back exactly as they were after a toggle test, and don't interrupt
  what's playing on the TV unless the user has said it's fine. When the user asks to control the home from chat, just
  do it with `bin/ha`.
- **No Home Assistant token on the phone.** The widget reads a secret-named feed and acts through LAN-only webhooks.

## Layout

```
home                  ./home up | down | restart | reload | status | logs <service>
common/               shared by every service: env.py (.env, Home Assistant's address read when asked, never at import)
                      and ha.py (the HA websocket client). Import these, not music_sync.service (that pulls in audio)
logs/                 every service's output, <name>.log, and the supervisor's home.log (git-ignored)
stack/                supervisor run by ./home: starts, restarts and stops the Mac-side services; publishes sensor.system_health
music_sync/           audio capture -> beat/tempo analysis -> light show; Spotify now-playing and album palettes.
                      On the server (MUSIC_SYNC_MIC=tv, no system audio) it hears the TV, streamed by tv-app TvMic.kt while
                      input_boolean.music_sync is on: TCP :8797, 20 ms frames [source byte, u16le count, s16le 44.1 kHz
                      mono]. "p" = the TV's own sound (AudioPlaybackCapture via a MediaProjection grant: appops
                      PROJECT_MEDIA allow, set by tv-app/deploy, so no prompt; asked for only while the Hub or launcher is in
                      front: the invisible CaptureGrant activity pauses a film and took Spotify's focus; ~-18 dBFS; Spotify
                      allows it, Netflix is silent), passed through as is; "m" = the far-field mic (~-64 dBFS, silence -89),
                      gain-ridden up to 160×. "p" wins while it had sound in the last 1.5 s. capture.TVFeed: ≤64 frames
                      (drops oldest), silence after 0.5 s. Steps aside while the Mac's music_sync runs. tests.test_tv_mic.
announce/             speaks `home_say` events: on the Mac with `say` (or cast to the TV); on the server with Piper on
                      the TV, only while the Mac's announce isn't running, and never over something playing (IDLE_APPS).
                      The server's way never casts: /api/tts_get_url → sensor.tv_say {path, at, open_hub}; the TV app's
                      TvVoice (HomeButtonService's process) brings the Hub up if open_hub and plays it (MediaPlayer)
core/                 central state service: SQLite (data/core/core.db) + FastAPI on 127.0.0.1:8790; publishes sensor.investments
skills/home-state/    Claude Code skill (+ stdlib client) other sessions use to read/write core; bin/install-skill
home_mcp/             the same for Claude Desktop's chat: a stdlib MCP server (stdio) over core with the skill's token
                      (`claude`: doc/portfolio/price/live/media/task/schedule; api_schema + api_request reach any endpoint);
                      bin/install-mcp adds it to claude_desktop_config.json. No MCP SDK: its deps break FastAPI's pins
investments/          Hargreaves Lansdown client (hl.py, lockout-safe), FT price history (prices.py), Trading 212 (t212.py)
backlight/            the Bluetooth LED strip behind the cabinet (MELK/ELK-BLEDOM), as light.tv_backlight
media/                qBittorrent + Jellyfin (compose profile media, LAN-only); `python -m media setup` configures both
spotify_queue/        Spotify's Up next for the Hub: sensor.spotify_queue/_search; script.spotify_queue (add/skip/search).
                      Stands in for the Mac's music sync while it's away (common/mac.py): sensor.music_sync_now_playing
                      from Spotify's player (any device) and the transport buttons (music_sync_command)
hostwatch/            the Hub's Server card (desktop only): this machine's logs (logs/*.log, docker logs, journalctl) and vitals,
                      as `hostwatch` events, only while a Hub fires `hostwatch_watch` (every 15 s; {hello} = send the backlog)
backup/               the nightly backup (worker kind "backup", schedule daily 03:30): core.db (sqlite online backup),
                      HA .storage (docker cp: auth/http are root-only), HA yaml, data/{investments,secrets,tv,widget,
                      read_later.json, photos picks}, .env, rclone.conf → tar.zst → rclone crypt remote gbackup:
                      (Google Drive, scope drive.file, folder home-backups; names encrypted); 14 days kept;
                      sensor.backup (Hub/TV health tile); a failure → home_notify. Key: server rclone.conf (obscured)
                      + Mac Keychain "home-backup"/rclone-crypt. `python -m backup [list | restore <name> <dir>]`
readlater/            Read later: home_read_later {add url | done id} (script.read_later, the share-sheet webhook) →
                      fetch (public addresses only) → trafilatura → www/read/<token>.json + Piper (Wyoming :10200) → lame MP3;
                      sensor.read_later {items}; data/read_later.json; tests.test_readlater
photos/               OneDrive photos via Microsoft Graph: picks a few good ones (faces, people, you) for the Hub
widget/               iPhone Scriptable widget (home.js) + its feed, webhook actions and signed Shortcuts (__main__.py)
presence/             phone-on-Wi-Fi home/away (needs PRESENCE_PHONE_MAC; not currently running)
homeassistant/        HA config as code (helpers, templates, scripts, automations, dashboards, voice.json) + apply.py
frontend/hub/         the Hub: plain HTML/CSS/JS on HA's websocket API, no build step; TV mode for the TV app
tv-app/               Android TV app, native (Kotlin + Compose for TV): the Hub's cards as pages; tv-app/deploy builds and installs it
bin/                  ha (REST CLI), add-calendar (an iCal link from the clipboard), check-commit (pre-commit guard),
                      ha-mcp-headers, audiotee
tests/                python -m tests.<name>; node tests/widget_smoke.js
```

## Commands

```sh
./home up | down | reload | status            # everything / just the Mac-side services
.venv/bin/python -m homeassistant.apply       # push helpers, templates, scripts, automations, dashboards, the Hub
                                              #   (ON THE SERVER since the move: it writes HA's config/www there;
                                              #   on a Mac pointed at the server it refuses)
bin/ha states <filter>                        # look at entities
bin/ha call light.turn_on light.desk_lamp brightness_pct=30
.venv/bin/python -m tests.test_analysis       # also: test_investments, test_t212, test_widget, test_announce,
                                              #   test_photos, test_backlight, test_hostwatch,
                                              #   test_music_hold, test_readlater
node tests/widget_smoke.js                    # widget script against a strict Scriptable stand-in
HARNESS_FEED=<feed.json> WIDGET_JS=data/widget/Home.js node tests/widget_smoke.js   # which taps a fresh draw gets
.venv/bin/python -m widget install --copy     # widget script with the private addresses filled in, to the clipboard
.venv/bin/python -m widget shortcuts          # signed Shortcuts for the lamps (into data/widget/shortcuts/)
.venv/bin/python -m photos status | once | look | learn-me <photo>   # the photo frame (OneDrive once a day; look = one batch)
tv-app/deploy                                 # build the TV app (release) and install it over adb (TV_HOST in .env)
.venv/bin/python frontend/screenshot.py <out> [selector]   # headless screenshots; HUB_REDACT=1 blurs calendar
```

Edit the JSON under `homeassistant/` and re-run apply rather than changing things in the HA UI; the repo is the
source of truth. The Hub is redeployed by apply (content-hashed, so no stale cache).

TV app buttons (`TV_APPS` in app.js): this TV rejects HA's default `market://launch?id=<package>` app link (HA logs
"Received an error from the device"), so apps open through a link the TV routes to the app. Tested 2026-11-21:
Netflix `https://www.netflix.com/title`, YouTube `https://www.youtube.com`, Prime `https://app.primevideo.com` work;
`spotify://`, `https://www.disneyplus.com`, `https://www.bbc.co.uk/iplayer`, `https://tv.apple.com` don't (still to
find). Testing takes over the TV screen, so ask first.

## Entities and events worth knowing

- Lights: `light.wiz_rgbw_tunable_624d4e` (TV lamp 1), `light.wiz_rgbw_tunable_4b472c` (TV lamp 2), `light.desk_lamp`,
  `light.tv_strip` ("TV strip", a WiZ strip behind the TV, added 2026-11-29: in music sync's show by discovery like
  the TV lamps, and in every list of them: sleep lights, welcome home, the bedside dial, the sleep timer, the Hub,
  the TV app, voice names; not on the phone widget, which keeps three lamps),
  `light.tv_backlight` ("Cabinet light", the strip behind the cabinet; ids say tv_ because it started behind the TV; a template light over the `tv_backlight` helpers, driven by the backlight service).
  WiZ can't do transitions; fades are steps. Music sync never touches the desk lamp (`WIZ_EXCLUDE_MACS`).
  A light switched off by hand mid-show is held out of it (`Lights.hold`; service.py watches `call_service` events
  for light.turn_off/turn_on/toggle and maps entities to MACs from the entity registry, the cabinet strip to
  `BACKLIGHT`): no frames, off, and not restored at the end; turned back on, it rejoins. tests/test_music_hold.py.
  Restoring after a show reads each lamp back (`restored`) and resends once if it didn't take, then asks HA to
  update_entity the WiZ lights (the show bypasses HA, so its state could stay on the last frame).
- TV: `media_player.smart_tv_pro` (Android TV Remote: power, keys, apps, volume steps only) and
  `media_player.sid_london_room_tv` (Google Cast: playing media, e.g. speech).
- Music sync: `input_boolean.music_sync`, `input_select.music_sync_mode`, `sensor.music_sync_now_playing`,
  `input_select.music_sync_colours` (default `Music key`: colours follow the music in every mode; `Album art` is
  opt-in, and only then do the Hub's and TV app's ambient glows take the album palette; otherwise they follow the lamps).
- Liked Songs isn't a playlist to Spotify's API: sleep/spotify.py puts it first in sensor.spotify_playlists as
  `spotify:user:<id>:collection` (plays as a context like the app; only /me needed).
- Sunrise alarm (2026-12-01): input_boolean.sunrise_alarm + input_datetime.sunrise_time; automations/sunrise_alarm.json
  starts script.sunrise 20 min before, Mon-Fri only (the user wakes at 07:05 on weekdays; template trigger on now() vs today_at(time) - 20 min; not while away or with
  music sync on): the TV lamps and TV strip step from 1 % 2200 K to 60 % 3000 K, one step a minute (ease-in curve);
  every scene and the sleep lights turn it off; switching the lamps off by hand stops it. Hub: the Room card's
  Sunrise row. Voice names: "sunrise alarm", "wake-up time".
- Scripts: party/chill/movie/all_off, `music_command` (play/pause/skip), `welcome_home`, `sleep_mode` (lights only,
  never the TV: desk lamp off, then the TV lamps and strip step from a warm glow to dark over ~12 min; mode restart; every other
  scene starts with `script.turn_off script.sleep_mode` so it can't dim them later).
- Events: `home_say` {text, target: mac|tv, voice?, rate?}; `music_sync_command` {command}; `widget_ping`;
  `hostwatch_watch` {hello?} (the Hub's Server card, while on screen) and `hostwatch` {host, os, vitals, lines:
  [[t, source, level, text]], backlog?}. Both are excluded from the recorder in configuration.yaml (`recorder:
  exclude: event_types`; not in git, so a fresh config needs it again) or a watched card writes a row a second.
  Masking secrets is hostwatch's job (`redact`, tests/test_hostwatch.py): add a pattern there before a service
  logs a new kind of secret. Each machine running the stack streams; the card switches between them (a server
  is picked over the Mac). Linux reads the whole journal through the `systemd-journal` group (server/setup).
- Feeds published by services (REST states, gone after an HA restart until republished): `sensor.investments`,
  `sensor.investment_<sedol>`, `sensor.trading212`, `sensor.system_health` (the server's; its `host` has disk, load and on Linux `temp_c`,
  `mem_free_pct`, `strip_connected`), `sensor.system_health_mac` (a Mac with HOME_ONLY reports its own there: the two
  overwrote each other until 2026-11-30), `sensor.photo_library` (% of the library looked at), `sensor.premium_bonds` (Hub: NS&I group + health tile),
  `sensor.photo_frame` (photos: src, bg, label,
  portrait, people; shown in the Hub's Memories card and the screensaver).

## The core state service

- Design and schema: docs/core.md. Keep it, the README diagram and this section current with every change to core.
- Shared state goes through core, not straight into HA: services write with `core.client` (CORE_TOKEN in .env),
  core publishes to HA. `sensor.investments` is now built by core from every `portfolio/<source>`; the investments
  service sends `portfolio/hl` and `portfolio/t212` snapshots and pauses `hl` on a halt.
- Portfolio writes are snapshots of a source's full state (never edits); manual holdings with units + an ISIN are
  revalued at read time from `fin_prices` (the investments service records FT prices hourly via
  `GET /v1/portfolio/priceable` -> `PUT /v1/prices/<isin>`) and publishes each one's history as
  `sensor.investment_<isin>` (in pence, like HL's) for the Hub's charts. A holding without an ISIN and units (e.g. a
  purchase still settling) has no history until the finance session adds them.
- Schema changes are new entries in `db.MIGRATIONS`, never edits to an applied one. The audit log stores counts, never
  amounts; logs too. The database and its backups are under data/ (git-ignored) and hold real figures: never commit,
  print or paste them. Tests use made-up numbers only.
- Tokens: the admin token is only for this repo's services; anything else gets `python -m core token add <name>
  <scopes>` (scopes are globs over `doc/<collection>/<key>`, `portfolio/<source>`, `price/<instrument>`,
  `live/<entity>`).
- `tests.test_core` covers the API, scopes, snapshots, revaluation, publishing, maintenance, tasks, the agent runner
  and live state (incl. publish retry while HA is down).
- Background work: when the user asks for something to be done in the background ("go investigate…", "process these
  files", "find restaurants…"), queue it with `bin/task run "<prompt>" [--dir <folder>] [--tool …]` and tell them
  the task number; check with `bin/task show <id>`. Agent tasks are headless `claude -p` runs in data/tasks/<id>/
  with read access to their folder and named dirs, web search/fetch, and writes only in their folder; only add
  tools (e.g. Bash) the task really needs. Results (result.md) can be personal: they stay under data/.
- Telemetry: every service calls `telemetry.setup("<name>")` after logging.basicConfig (logs, metrics, traces over
  OTLP to the `telemetry` container; Grafana at localhost:3000, dashboard "Home" from telemetry/grafana/home.json,
  provisioned read-only: edit the JSON, then `docker restart telemetry`). A new service must call it too. Metrics:
  `telemetry.gauge(...)` / `telemetry.meter()`; names start `home.`. Never log amounts or secrets: logs now leave
  the process. Off when OTEL_EXPORTER_OTLP_ENDPOINT is unset.
  Nothing may call `logging.config.dictConfig` after setup (it flushes the OTel handler under the logging lock:
  a 30 s deadlock); that's why core runs uvicorn with `log_config=None`.
- Exposure: the worker's daily `exposure` task (investments/exposure.py) fetches each held fund's asset allocation,
  regional weightings and sectors from the FT's public holdings page (fund symbols only; refetched after 7 days) into
  core docs `fund_exposure/<holding id>`; core/exposure.py weights them by value (+ savings/Premium Bonds/cash as
  Cash; regions cover shares only) into `sensor.investments` attribute `exposure`. Hub: ranked neutral bars
  (asset class; shares by region) under the chart. FT resolve takes a SEDOL, an ISIN, or searches by name (slugs).
- Hub Investments card: overview + chart (+ exposure) | "Where it is" (allocation bar by account type, then one group per portfolio
  source with its accounts; rate/maturity/"not in total"; Trading 212's interest and the Premium Bonds checks as notes
  under their groups) | holdings (All/per-source tabs, source tag, "Settling" badge). No separate Cash card. Account
  type colours are fixed palette slots (ACCOUNT_TYPES/ALLOC in app.js), consecutive in bar order: re-run the dataviz
  validator if you change them. The merge passes `provider`, `label`, `interest_pct`, `matures` on each account.
- The TV app is native (tv-app/app/src/main/java/com/sid/home): HomeActivity + ui/ (Theme = the Hub's tokens and
  fonts; Home = rail + pages: Home (apps row with All apps / Screensaver / Google TV / Settings tiles, a calm Now panel,
  music, quiet scene tiles), Music (ui/Music.kt; pressing the cover on Home's music card opens it: an additive aurora
  that the bass swells, five ribbons of sound shaped by the mids, dust that glints with the highs; bands come from
  Android's Visualizer FFT on the output mix, session 0, with per-band auto gain; this TCL does share its sound
  (verified 2026-11-22); RECORD_AUDIO, granted by deploy, never the mic; without it a swell on each beat of the Mac's
  tempo drives it. The user called plain rings "shit": keep it rich but calm, nothing strobes), Lights (lamps,
  cabinet colours, Music colours: Music key / Album art), Today, Money, Allocation, Desk & health. The Screensaver
  tile shows ui/Screensaver.kt in the app (photos full screen, clock drifting against burn-in, any key closes):
  SystemUI's Somnambulator exists here but declines to dream when an app asks. `am start -n
  com.sid.home/.HomeActivity --es page MUSIC` opens a page (only when the TV isn't in use). (Keep Home calm: the user found saturated tiles and the lamp controls overstimulating; app
  banners rest dimmed and light up on focus, focus zoom is gentle). The Now panel shows what's next, or with nothing
  left today the photo frame (20 s cross-fade), or with no photos a quote (the household's own from the core, else ui/Comfort.kt's gentle ones); Cards,
  Cards2, Money) over ha/Ha.kt (HA websocket + REST calendars, the same feed as the Hub; Demo for --ez demo true).
  One screen per page, no scrolling; the remote's left arrow opens the rail. Icons and quotes are generated from
  app.js (tv-app/hub_sync.py), the demo household from demo.js (tv-app/demo-data): rerun them after changing those.
  Its own HA token is made once by deploy (tv-app/make_token.py -> data/tv/token, git-ignored). Release builds only
  on the TV (R8, baseline profiles incl. the app's own in src/main/baseline-prof.txt; debug Compose is slow). Test on the TV in demo mode (`am start -n
  com.sid.home/.HomeActivity --ez demo true`): presses in real mode change real things (one moved a real slider).
  `./gradlew :app:recordPaparazziDebug` renders screens with demo data (snapshots are git-ignored). The Home button:
  Google TV ignores the home role and guards its launcher (disabling it left Home dead; never do that), so the app
  has HomeButtonService (accessibility, packageNames = launcherx only): it catches the Home key and opens the Hub
  whenever Google TV's home comes up uninvited (power-on, waking, backing out of an app); the Google TV tile allows it
  (HomeRedirect) until the Hub is back. `tv-app/home on|off|status`. Never `am start -S` (force-stop): Android then
  drops the app's accessibility service from the enabled list (deploy re-enables it if an update drops it).
  The service runs in its own process (`:home_button`): when it shared the Hub's, a Hub crash (a one-colour song
  palette in a gradient, 2026-11-22) killed it too and Android postponed its restart by up to an hour. So HomeRedirect's
  state is files in filesDir, read by both processes; after a Hub crash (HubCrash handler) the service leaves Google
  TV up for 10 min instead of reopening a Hub that crashes on launch. Brushes need 2+ colours: pad data-driven lists.
  Even in its own process the TV's low-memory killer takes it (it kills down to the foreground app when starved); two
  kills close together and Android files it under "Crashed services" and never rebinds it (process alive, `Bound
  services:{}`, accessibility_enabled 0) until it's toggled. So the Mac runs `home_button` (supervised, with TV_HOST
  set): every 30 s over adb, if it's enabled but crashed/unbound, it takes it out of enabled_accessibility_services
  and puts it back. dumpsys lists a bound service by android:label ("Hub Home button"), not class: keep them in step.
- The remote sends a burst of DPAD repeats for all but the shortest press: one press flew past three app tiles. Rows
  of small tiles use `Modifier.oneStepAtATime()` (Components.kt: one left/right move per 180 ms). Not on sliders.
- Open the TV's settings only through `HomeRedirect.openSettings(context[, action])`: Google TV draws them as a side
  panel of its launcher, and without its 10-min hold the Home button service put the Hub straight back over it.
- TV app performance (a weak TCL: 4 slow cores, ~2.4 GB RAM, already swapping; 48% janky frames before 2026-11-22):
  one long-lived `Ctx` over `LiveEntities` (ui/Live.kt: a snapshot state per entity, fed at most 5×/s), so a card
  recomposes only for entities it reads; never build a new Ctx/map per update, and read entities inside the composable
  that shows them. HaClient batches events every 100 ms (one map copy, not one per event). Nothing animates forever at
  60 fps: the ambient glow steps its drift twice a second into one offscreen layer, the Music light draws at 30 fps
  with brushes made once per palette and reads the Visualizer in its frame loop (not composition); both stop under the
  screensaver (`LocalCovered`), which also stops drawing the page under it. Clocks that show minutes update per minute
  (`rememberMinute`). Package manager, disk and decoding stay off the main thread (Banners cache, installed apps,
  the offline photo check, the next photo decoded ahead at the frame's size). The rail is a light custom one (no
  ModalNavigationDrawer: its width animation relaid it out every frame): fixed layout, names/backdrop fade as layers,
  the page follows after 300 ms of rest; 40 dp items fit all eight pages (snapshot `railOpen`). deploy runs `cmd package
  compile -m speed` (an adb install is left at "verify", i.e. interpreted); `dumpsys package com.sid.home | grep -A3
  Dexopt` should say speed. compose-stability.conf marks the JSON/time types stable. Measure with `dumpsys gfxinfo
  com.sid.home reset` / `dumpsys gfxinfo com.sid.home` in demo mode.
- Offline first: ha/Offline.kt. Snapshot keeps the last state on the TV (files/home-state.json, saved every 10 s while
  things change and on onStop; not "after quiet": HA is never quiet) and loads it at start; OfflineQueue applies
  presses at once and sends them on reconnect (before get_states): latest wish per entity, toggles stored as
  turn_on/off, older than 15 min dropped, scripts/remote/media not queued (a toast says so). PhotoCache keeps the
  frame's photos in Coil's disk cache; offline the frame only uses cached ones, else the comfort quote. The header
  chip says "Offline · last update HH:MM · N changes waiting". Calendars keep the last week if unreachable. Settings
  page (ui/Settings.kt): guest mode, music sync, TV glow, desk lamp follows the sky, away automation, hide amounts,
  Home button status, connection. Unit tests: OfflineQueueTest (./gradlew :app:testDebugUnitTest). The ambient glow layers are drawn past the screen
  edges because they drift (a screen-sized layer showed its edge sliding in).
  Switching it on needs the user (Android's restricted settings for sideloaded apps), and this TCL TV's firmware also
  refuses to start it ("[TclAppBoot]: forbid bind service" in logcat) until the app is allowed to auto-start in TCL's
  guard app (com.tcl.guard), which only the user can change. Android string resources need apostrophes escaped (\'):
  an unescaped one fails the resource merge, and a filter on "^e:" hides that error; check the APK's timestamp. No WebView
  is left in the app (MainActivity and Hub.java removed 2026-11-22): don't bring one back, Chromium in-process costs
  hundreds of MB on this TV.
- Calm by default, in every UI: the user is easily overstimulated. Low saturation (dark surfaces; colour only as small
  accents, like a tinted icon or a soft outline on the active item), little motion (slow and subtle at most; no
  pulsing, flashing or big focus zooms), few things per screen (secondary controls on their own page). Prefer removing
  to adding; check new UI against this before showing it.
- Keep every UI in sync, in the same PR: the Hub (desktop + phone), the TV app's TV layout (`?tv=1`, 1280 canvas;
  every new control must be reachable with the remote's arrows: they're buttons, so FOCUSABLE picks them up, but
  check) and screensaver (`?ambient=1`), the iPhone widget where it applies, and the README pictures (demo mode,
  `frontend/readme_images.py`). Deploy with `homeassistant.apply` (the TV app loads the Hub fresh each launch);
  rebuild the app with `tv-app/deploy` when tv-app/ changes, or `tv-app/deploy --no-open` when the TV is off or in
  use (never launch it over something playing). Check demo screenshots of each.
- The Hub on a phone (≤720px, not TV or ambient mode) is pages you swipe between: app.js `PAGES` moves the cards into
  a horizontal scroll-snap strip (Home: header + .stack; Music: music + sleep; Today: calendar + photos; Money;
  Devices: TV, desk, health, foot) with a bottom tab bar, and back into the grid when wider. A new card must be added to a page there.
  Opens on `#music` etc. or the last page this session. frontend/screenshot.py's captureBeyondViewport shows the strip
  half-scrolled: check phone pages with a plain 390×844 capture.
  Phone Home is compact (`.paged` rules at the end of styles.css): one-row header, scenes as a quiet 3 × 2 of names.
  On a phone the lamps are a list (orb, name, slider per row) and the calendar a plain list of days. No backdrop-filter,
  drift, breathing or rise animations under `.paged`: they made swiping stutter on an iPhone. Check at 430×932 (15 Pro Max).
  The sleep timer's playlists: a sideways row of covers on desktop, a vertical list (~6 rows, scrolls) on a phone, with a
  search box above when there are more than 8 (filters in place, no re-render, hidden in TV mode). Phone inputs are 16px or iOS zooms in.
  Cards are put back where they came from (`homes`), so the sleep card returns into .stack on a wide screen.
- Direction: everything goes through core (the FastAPI service); Home Assistant is the device layer and carries
  state to the screens. A service's sensors are reported with `core.client.report(entity, state, attrs)` (table
  `live`, `PUT /v1/live/<entity>`), never POSTed to HA's /api/states: core mirrors them, retries, and re-sends after
  an HA restart. Exceptions: music sync's light frames stay direct UDP (timing); the supervisor posts
  `sensor.system_health` directly (it must work with core down). `core.client.CoreError` is an OSError.
- Premium Bonds (`investments/premium_bonds.py`, the worker's daily `premium-bonds` task): the holder number is
  in the core only (doc `finance/premium_bonds_holder` `{"holder"}`, set by the finance session via the MCP tool
  `set_premium_bonds_holder` or the skill; writing it queues a check at once via core REACTIONS). It's sent only to
  NS&I's public "have I won" endpoint: never into logs, the sensor, task results or the repo. Never sign in to NS&I or scrape the account. One request per due check (this
  month's draw 3 days after the first working day; unclaimed every 30 days); failures are recorded, not retried,
  and the next daily run tries again. The holding itself is the finance session's `portfolio/nsandi`, read only.

## Gotchas

- 2026-11-30: the server was unreachable from the Mac and iPhone (no ARP reply) while everything it started itself
  worked. The router keeps devices on its 5 GHz radio from seeing each other (no setting for it) but bridges 5 GHz to
  2.4 GHz, and the server's Realtek card had drifted to 5 GHz with power saving on. Its /etc/network/interfaces wlan0
  stanza now has post-up lines: `iw dev wlan0 set power_save off` and wpa_cli `freq_list` = the 2.4 GHz channels
  (then reassociate). The router binds the server's MAC to its address (MAC-IP Bind; needs a router restart).
  A second way in that doesn't depend on the home Wi-Fi: SSH through the Cloudflare Tunnel (a route to
  ssh://localhost:22 behind a Cloudflare Access policy for the user's email; on the Mac,
  `ssh -o ProxyCommand="cloudflared access ssh --hostname %h" sid@<ssh hostname>`).
- HA serves /local/ with a month's caching, the Hub's page included, so phones kept an old Hub after every deploy.
  frontend/hub/index.html is now a loader that never changes: it reads version.txt uncached (written by deploy_hub)
  and goes to hub.html?v=<version>; the home-screen app starts at index.html?app; the sidebar panel goes straight to
  hub.html?v=. Edit hub.html for the page itself.
- The move to the server (2026-11-29) turned up: BlueZ keeps the cabinet strip's link open after the backlight
  process stops, and a connected strip doesn't advertise, so every restart lost it (`release_stale` in
  backlight/strip.py lets it go before scanning); the Mac's `.env` has no final newline, so `server/setup` glued
  COMPOSE_FILE onto the last line (it now adds one first); `bin/ha` read HA_HTTP before .env (now from .env, so on a
  Mac pointed at the server it reaches the server); stress-ng's "failed: 0" read as a failure.
- HA serves `/local/` with month-long caching: cache-bust with a query string or a new file name.
- The Mac's Spotify app says "playing" while it's only remote-controlling the TV; decide by audio, not that state.
- iOS redraws widgets when it likes; a Scriptable tap always opens Scriptable. Shortcuts (from `widget shortcuts`)
  are the way to act without opening an app.
- Timestamps compared in a browser must carry a timezone (UTC or `astimezone()`).
- Casting to the TV takes over whatever is playing; `welcome_home` only speaks on the TV if it was off.
- The compact `say` voices sound robotic; announce picks Premium/Enhanced voices automatically once downloaded.
- Docker Desktop: don't force-kill it; HA sees LAN clients through Docker's NAT, so per-device trust can't work.
- The TV app: Google TV uses *wireless debugging* (random port, announced over Bonjour), not port 5555. Pairing is a
  one-off (`adb pair <tv>:<pairing port> <code>`; the pairing port can be found with `dns-sd -B _adb-tls-pairing._tcp`
  or a port scan of the TV while the pairing screen is open); after that `tv-app/deploy` finds the connect port itself.
  `adb exec-out screencap -p` screenshots the TV.
- TV app memory (2.4 GB TV, 192 MB heap limit): measure with `dumpsys meminfo com.sid.home` while it's in front (in
  the background the TV has already squeezed it), or the history in `logcat -b events | grep am_pss`; `killinfo`
  lines are lmkd kills (pid, uid, oom_adj, …, rss KB). Normal foreground is ~85-130 MB PSS. The WebView screensaver
  took it to 515-562 MB RSS within minutes, and lmkd killed down to adj 0. Coil's memory cache is capped at 24 MB
  (HomeApp.start); prefetches that only want the disk cache decode at 16×16.
- TV GPUs mis-draw heavy effects: `backdrop-filter` and large blurred layers left a card's contents drawn shifted
  after scrolling. TV mode turns them off and paints each card with `contain: paint`; keep new effects out of TV mode
  or test them there (scroll down and back up, then `screencap`).
- Pauses: a locked tempo makes the show fire *predicted* beats, so `Show` stops beating after 0.5 s below
  SILENT_RMS (otherwise a paused song keeps the lights pulsing). On the mic (Spotify on the TV) room noise never goes
  silent and the mic gain rides up to 40×, so while the TV's Cast device (`TV_CAST` in .env) says paused, music sync
  feeds the show zeros and `mic_hops(hold=...)` freezes the gain. `tests.test_analysis` covers the pause.
- TV mode follows daylight: `show.daylight(elevation, clouds, lux)`, 0 (evening) to 1 (day), from
  `sensor.outdoor_light` (lux: 800 → 0, 3000 → 1) when it has a number, else sun.sun and `weather.forecast_home`
  cloud_coverage (0 below -6°, 1 from 10° up, halved by full cloud); eased over TV_DAY_TAU_S. By day the side lamps
  (every show bulb not in TV_STRIPS, default light.tv_strip; `show.tv_lamps`) are OFF (`{"state": False}` frames;
  off at daylight ≥ 0.5, back on at ≤ 0.3, a gap so dusk clouds don't flick them) and the strips (TV strip and the
  cabinet strip, the last output) go from TV_BASE_DIM (15%) down to TV_DAY_STRIP_DIM (10%). The user asked for this
  (2026-12-20): in daylight the lamps aren't needed. Nights must stay as subtle as before; unknown = night.
- `sensor.outdoor_light` (core/outdoor.py, a core thread, live entity): global horizontal irradiance from Open-Meteo,
  Met Office UK model (OUTDOOR_MODEL, default ukmo_seamless), × 120 lm/W = lux, every 10 min, for HA's home
  location from /api/config rounded to 0.01° (never in the repo). Unavailable after 30 min without a reading. HA's
  home location was 12 km off until 2026-12-20 (fixed via config/core/update); nothing uses presence yet
  (binary_sensor.someone_home doesn't exist). The TV has a light sensor (GT4315 ALS, ~1 Hz, uncalibrated values) if
  the room's own light is ever wanted; it would also see the lamps.
- WiZ sockets: every `wizlight(ip)` opens its own UDP socket until `async_close()`, so go through `lights._ask`; and
  `find_wizlights` cancelled mid-wait never closes its socket on port 38899, so it runs under `asyncio.shield`. Both
  leaked until 2026-11-21 (~600 sockets; discovery then failed with "Address already in use" and no mode would start).
- The music sleep timer (`sleep/`, supervised next to home_button): HA event `home_sleep` from
  `script.sleep_timer_start {playlist, name, minutes}` / `_cancel` / `_extend {minutes}`. Start: `sensor.sleep_timer`
  goes "on" first (the TV bias lighting automation skips while it's on, else waking the TV would start a TV glow and
  switching it off would put the lights back), TV on, wait for the TV as a Spotify Connect device (type TV, or
  SPOTIFY_TV_DEVICE), play the playlist, `script.sleep_lights` (the Sleep scene's wind-down, split out so both use
  it; scenes cancel both), and the TCL TV's own timer over adb (global `tcl_app_power_off_time_delay`, in
  MILLISECONDS — the TV's own "10 min" writes 600000; a bare minute count switches it off within seconds; -1 cancels;
  it reacts at once and fills in `tcl_app_power_off_time_expire` itself) 2 min later than ours as a backup. Last 10 min:
  Spotify volume down linearly; end: pause, volume back, TV and lights off. data/sleep.json resumes a running timer.
  Turned down by hand (Sleeper._turned_down: the TV device's volume_percent ≥3 below what it set; only lower
  counts, Spotify reads late) → t.volume = that, and mid-fade t.fade_from = [level, left]: it fades on down from
  there and never back up; that level is also what the end puts back.
  Spotify: its own sign-in (`python -m sleep login`, SPOTIFY_CLIENT_ID/SECRET in .env, redirect
  http://127.0.0.1:8798/callback, token in data/secrets/spotify.json, refreshed by the service). HA's Spotify
  integration is unreliable here (its spotifyaio parser fails on Spotify's current responses, and it shows only
  SELECT_SOURCE while nothing plays, hiding browse/play), so it's only a fallback token, never the control path.
  `sensor.spotify_playlists` (name, uri, image) feeds the pickers; ~16 KB for ~70 playlists, near HA's recorder
  attribute limit, so keep the fields minimal. Spotify can't push library changes, so sleep checks
  `spotify.playlists_fingerprint()` (one request: total + first page's ids and snapshot_ids) every minute and
  re-reads the whole list when it changes (and every 30 minutes regardless). UIs: the Hub's Sleep card (under the scenes), the TV app's SleepStrip
  on the music page (pressing a cover starts), the widget's "Sleep until HH:MM" (an end time: widgets redraw late).
  The Hub and TV app count down each second (29:41, 1:12:05). While it runs, the screensaver is `SleepNight`
  (Sleep.kt): black, only the time left and the playlist in faint grey, shifting a little each minute; HubDream also
  sets the window brightness to 0.01 (whether the TCL backlight follows is untested). Home's top row has a
  Sleep timer tile (the time left while one runs) that opens the Music page focused on the strip. Any button on it opens Home's Music page
  (HubDream.dispatchKeyEvent → HomeActivity `page=MUSIC`) to pause or cancel, rather than dropping back into Spotify.
- The screensaver (`HubDream`: a DreamService hosting the native `Screensaver` composable in a ComposeView, acting
  as its own LifecycleOwner/SavedStateRegistryOwner) is set with `settings put secure screensaver_components`;
  `tv-app/screensaver on|off|test|status|delay <min>` (the idle delay is `system screen_off_timeout`; the user
  chose 1 minute). The original value is saved once in `data/tv/original-screensaver.txt`
  (Google's `dreamx/.service.Backdrop`). `cmd dreams start-dreaming` needs root and the Somnambulator launcher is
  ignored, so `test` idles into it by briefly shortening `system screen_off_timeout`, always restoring it. A dream can
  start a little after the timeout; check `dumpsys dreams` for `mCurrentDream`. FLAG_KEEP_SCREEN_ON in an app blocks
  the screensaver, which is why the Hub app doesn't use it. The ambient screen must never show finances.
- The cabinet strip (`light.tv_backlight`; apply doesn't rename existing helpers, so they're still "TV backlight …") is Bluetooth only (MELK-OC21, an ELK-BLEDOM-style controller: 9-byte commands to FFF3,
  no replies, one colour for the whole strip). HA in Docker can't reach the Mac's Bluetooth, so `backlight/` holds the
  connection and mirrors the helpers; the controller takes one connection at a time (the user has no phone app for it:
  this service is its only client). An idle link can die silently (it did overnight), so with nothing to send the
  service re-sends the power state every KEEPALIVE_S (45 s): a dead link then fails in the background and reconnects
  before anyone presses anything. Music sync gives it its own frame in the show (`Lights.outputs`) over UDP 127.0.0.1:38998;
  the latest intent wins: a show that starts takes the strip (even if it was off), switching it off during a show takes
  it out of that show until it's switched on again or a new show starts; after 2 s without frames it goes back to the helpers. The template light only gets `brightness`
  in set_hs when colour and brightness come together, so set_hs saves the level too. Runs when BACKLIGHT_NAME is set. The Hub's Room card has a calm colour row (six muted presets; hue and white-to-colour sliders under "Custom")
  under the orbs, sending hs_color; brightness is the orb's slider. After a drop, macOS keeps a stale link to the
  strip inside the process: rescans from it never find the strip again (9 drops of 9, 2026-11-13 to 22; once 2 h
  unreachable), while a fresh process connects within a second every time. So a link that drops is never rescanned:
  the service exits at once (`FreshStart`) and the supervisor restarts it, back in ~3 s. Scans from a fresh start get
  3 tries (the strip may really be off). Drops often line up with music sync starting or stopping; cause unknown.
- Guest photos (`input_boolean.guest_photos`, Hub "Guest" button, voice "guest mode"): the frame shows 30 Wikimedia
  Commons featured landscapes (`photos/guest.py`, face-checked, credited, cached in www/photos-guest) instead of mine,
  on the Hub and the TV screensaver. `sync_frame` runs every 2 s on its own thread (`keep_in_sync`, own Faces), so a
  click shows within seconds even mid-refresh; FRAME_LOCK keeps it and `publish` from posting at once. A refresh while
  it's on saves my new set but doesn't post it. `sync_frame` reads the switch with `guest_switch()`, which raises while
  it's unknown (HA unreachable or restarting): it skips that tick rather than swap the frame on a guess. The sensor has a `guest` attribute, and the Hub's slideshow restarts
  when the set changes (guest flag + first src) instead of waiting for its next tick.
- Photos and DNS: originals download from my.microsoftpersonalcontent.com, which macOS's resolver sometimes refuses
  for hours on this DNS64/NAT64 network while the router answers fine, so `graph.py` falls back to `dig`. A failed
  set keeps the old one on screen and logs a warning. `sensor.photo_frame` goes through core (live state), which
  re-sends it after an HA restart; `data/photos/published.json` is my set, put back when guest mode ends.
- OneDrive must never be changed (the user's whole photo library). Layers: the rclone remote's `access_scopes` are
  read-only (Files.Read, Files.Read.All, Sites.Read.All, offline_access), so Microsoft refuses any write; graph.py
  only makes GETs and only `rclone about` / `config dump|show` run (tests.test_photos `read_only()` enforces both);
  nothing references the local sync folders (~/Library/CloudStorage/OneDrive-*), which mirror deletions to the cloud;
  agent tasks always get `--disallowedTools` AGENT_DENY (rclone, rm, writes under CloudStorage, reading rclone.conf).
  Never re-authorise rclone with wider scopes, and never point a task with a shell at the sync folder.
- Photos: OneDrive sign-in is the rclone remote `onedrive` (read-only scopes; `rclone config reconnect onedrive:` if it
  lapses), so no Azure app is needed and it runs on a Pi. Each set starts with up to ON_THIS_DAY photos from today's date (+/- 1 day) in past
  years (`near_date`), captioned "On this day · <year> · N years ago" (label). Only metadata is listed (Graph delta once a day, at
  REFRESH_HOUR 05:00, data/photos/last_refresh so a restart doesn't pull again: the user asked to go easy on the API; the
  index lives in core's `media` tables, /v1/media/onedrive, not a JSON file). Judging uses ~800px thumbnails: the
  worker's `photos-look` task, daily, 500 a run (an existing schedule keeps its every_s: PUT /v1/schedules), results saved every 25 as analyser `faces`. Showing uses the originals
  at full resolution (the user asked for that), but only for the 40 in each set (`Graph.original`, via the
  pre-signed downloadUrl, which rejects a bearer token); never clone the library. HEIC is decoded with pillow-heif
  and saved as JPEG (browsers can't show HEIC). The TV gets its own ~2080px copy (`tv` in each entry, used in TV mode):
  decoding 24 MP images every few seconds made Spotify (cast to the TV) stall. Each set avoids the previous one (`media_shown`). Judging is local (OpenCV YuNet + SFace; models and the user's face embedding
  `me.npy` live in git-ignored `data/photos/`). The user wants photos of them *with people*: solo selfies (front
  camera, focal length < 3.5mm, one face) and single-face close-ups score 0, and so does anything portrait (the user wants landscape only). Shown copies are re-encoded without
  metadata under random names in `homeassistant/config/www/photos/`. Never commit or screenshot personal photos into
  the repo; for README images use HUB_REDACT or hide `#photos`.
- Hub music card: only shown while there's music (Spotify playing, or sync on in a non-TV mode); otherwise `#music` is
  hidden and `html.no-music` gives the room and scenes the full row (each grid template has a no-music twin). Scene
  tiles never wrap: names ellipsise and narrow tiles drop the subtitle (a container query).
- Screensaver quotes: the household's own list lives in the core (core/quotes.py, document screen/quotes; GET/PUT
  `/v1/quotes` {quotes: [{text, by}]}, scope doc/screen/quotes; private, in the backup; friends' in-jokes never go in
  this public repo). The publisher mirrors it to `sensor.screensaver_quotes` {quotes: [[text, by], ...]}. The Hub's
  screensaver shows one every ten minutes, shuffled; the TV's screensaver (ui/Screensaver.kt) and its home page's
  quiet panel (Now.kt) use Comfort.kt `quoteAt`, a clock-derived shuffle so both agree. With an empty list the Hub
  falls back to `QUOTES` in app.js (and demo mode, so README pictures, always uses them; keep attributions
  accurate), the TV home page to COMFORT, and the TV screensaver shows none.
- Hub sections rebuild their HTML whenever an entity they depend on changes. Don't list fast-changing entities (e.g.
  `sensor.music_sync_tempo`, every ~2s during sync) as dependencies of a card with animated parts; update those bits
  in place (as `ambient()` does for the BPM), or animations restart (the progress bar used to redraw from zero).
- TV-mode arrow navigation scrolls just enough to show the focused control, except when the control would fit on
  screen with the page at the very top or bottom, where it scrolls all the way (the header has nothing focusable, so
  it was left cut off).
- README images are public and come only from the Hub's demo mode (`?demo=1`, frontend/hub/demo.js: invented
  portfolio, calendar, tasks and track; no HA connection; controls do nothing; money starts hidden, so the pictures
  never show amounts, even invented ones): `.venv/bin/python
  frontend/readme_images.py` rebuilds docs/hero.jpg, hub.jpg, hub-money.jpg, hub-health.jpg and tv.jpg. Never put a
  screenshot of the real Hub in the repo. When the Hub gains a card or the README a section, extend demo.js and
  rerun it. Look at every image before committing. The README's look: docs/banner.svg (animated, CSS, honours
  reduced motion), feature icons in docs/icons/ (the Hub's own icon paths on gradient tiles).
- The TV app adds `?app=<timestamp>` when it loads the Hub, because HA caches `/local/` pages for a long time.
- `tv-app/app/src/debug/res/` is a git-ignored overlay for personal resources (the launcher banner with the user's
  photo). The committed banner in `src/main` must stay generic. Personal photos (`*.heic`) are git-ignored and blocked
  by the commit guard.
- Netflix silent, everything else fine: the global setting `nrdp_external_surround_sound_enabled` was 1 with no
  sound system connected, so Netflix sent Dolby 5.1 straight out (a DIRECT output thread, channel mask 0x3f) and the
  speakers played nothing (2026-12-19). Netflix reads it at start, so a fix needs Netflix force-stopped. SurroundGuard.kt
  (in the Home button process) puts it back to 0 whenever it turns on with no HDMI ARC/eARC, Bluetooth, USB or wired
  output connected; deploy grants WRITE_SECURE_SETTINGS. `adb logcat -s SurroundGuard` shows when it acted.
  That alone didn't bring the sound back that day: Netflix still sent 6-channel PCM to the speaker (which may be
  normal here), turning music sync's capture off didn't help either, and a TV restart (`adb reboot`) did. So: if the
  setting is already 0, restart the TV next (wireless debugging gets a new port after a restart: adb.sh finds it).
  The real cause (found when Prime Video then failed with "Cannot create AudioTrack"): music sync's playback capture
  (TvMic's MediaProjection + REMOTE_SUBMIX) was held while those apps opened their surround audio. TvMic now lets the
  capture go whenever the TV's app (HA's app_id) isn't in CAPTURE_OK (Spotify, YouTube, YouTube Music, the Hub, the
  launchers); the mic carries on. TV bias lighting turns music sync on with the TV, so this matters every evening.
- Wireless debugging: Android turns it off after a restart (and on some Wi-Fi changes), and then nothing can be
  installed. AdbKeeper.kt (Home button process) sets the global `adb_wifi_enabled` back to 1 whenever it reads 0
  (on change, and every 5 min), only while developer options are on (`development_settings_enabled`, not
  `adb_enabled`: that's USB debugging, off here); uses the same WRITE_SECURE_SETTINGS grant as
  SurroundGuard. Only paired devices can connect.
- After a power cut the server's host-network containers can start before Wi-Fi has an address and keep an empty
  resolv.conf, and a Wi-Fi blip can make avahi rename the server `homeserver-2.local`. Both look healthy from inside
  (lights work) while HA reaches nothing online or the Mac can't find the server. `server/selfcheck` repairs both every
  2 minutes, and sends a home_notify when any config entry stays in setup_retry/setup_error for 30 minutes (once per
  spell; state in /var/lib/home-selfcheck/stuck.json). Docker's boot guard (server/setup's wait-for-dns drop-in) waits
  for `getent hosts` to succeed: a nameserver line in resolv.conf at boot is the last session's, which dhcpcd wipes.
  When HA's online integrations sit in `setup_retry`, check DNS inside the container first. Containers on Docker's
  own networks fall back to the host's loopback instead ("Used default nameservers" in their resolv.conf): the
  self-check restarts those.
- hostwatch follows every running container's `docker logs -f`; a finished job's container (`docker run --rm`) is
  then gone, and follow_command stops on "No such container" instead of retrying every 10 s forever (that was ~20
  failing docker commands a second and a flood of lines in the Server tab, 2026-12).

## Live Activities (homeassistant/automations/live_activities.json)

- The HA iOS app (2026.9+, Core 2026.7+): notify with data {tag, live_update: true}; same tag updates; message
  clear_notification ends. `chronometer: true` + `when` (epoch) counts down on the phone with no further pushes.
  iOS throttles updates and limits starts; activities expire after 8 h. Allow Live Activities must be on for the app.
- Sleep timer: triggers on sensor.sleep_timer's ends_at / starting attributes and on off; tag sleep_timer.
- Jobs: core/worker.py `Live` fires `home_live` {tag job-<id>, title, message, progress 0-100|null} for kinds run/agent
  not created by a schedule, only after LIVE_AFTER_S (20 s), at most every LIVE_EVERY_S (60 s) and only when changed;
  at the end {tag, end: true} then a home_notify Done/Failed (same tag). tests.test_live_activities.
- Check templates against the live HA with POST /api/template (variables can stand in for `trigger`).
- Notification links: automations write `__HUB__` (+ #page); apply fills in PUBLIC_URL/local/hub/index.html?app
  (hub_link). A full https link inside the manifest scope (/local/hub/) opens the Hub saved to the home screen
  (iOS 26+); a relative path would open inside the HA app instead. The domain stays out of the repo.

## Read later (readlater/)

- Event `home_read_later`: {action: add, url} from script.read_later (the Hub's paste box) or the webhook automation
  `read_later_share` (built by readlater.automation_config, pushed by apply like widget_actions: its id is an HMAC of
  data/widget/key, so it isn't in the repo; not local_only, the phone shares from anywhere). {action: done, id} removes it.
- `public_url` refuses anything that resolves to a non-global address, and each redirect is checked again (the webhook
  is reachable through the tunnel, so it must never become a way to fetch LAN pages).
- trafilatura default settings, then favor_recall when under 80 words (old-style pages like paulgraham.com come out
  empty with favor_precision). The headline repeated as the first paragraph is dropped.
- Voice: Wyoming straight to the piper container on 127.0.0.1:10200 (`synthesize` → audio-start/chunk/stop), ~1200
  characters per call, streamed into `lame` (apt; 48 kb/s mono, ~1.2 MB per 3 min); a WAV where lame is missing
  (tests). ~8× faster than real time on the mini PC. MAX_CHARS 60k (about an hour); KEEP 25 articles.
- Files: homeassistant/config/www/read/<random>.json|.mp3, served unauthenticated at /local/read/ (random names, like
  the photos). The sensor carries their paths (`text`, `audio`); the TV app prefixes HA_URL.
- UIs: the Hub's #read card (desktop beside the calendar; the phone's Today page) and #reader dialog (audio position per
  article in localStorage); the TV app's Today page ReadLaterCard + ReaderView (MediaPlayer, position in
  SharedPreferences "read_later", up/down scroll the text). `python -m readlater add <url>` tries the extraction alone.
- The phone: `python -m readlater shortcut` (macOS: `shortcuts sign`) writes data/widget/shortcuts/Read later.shortcut,
  a share-sheet (ActionExtension, URLs) shortcut that POSTs {url} to PUBLIC_URL's webhook. AirDrop it to the phone.

## Spotify queue (spotify_queue/)

- Reuses the sleep timer's Spotify sign-in (sleep/spotify.py: queue, add_to_queue, next_track, search). Reports
  sensor.spotify_queue (state: count; now, queue ≤20 of {name, artist, image, uri}) every 20 s while playing (2 min
  idle) and ~1 s after a track change (subscribe_trigger on sensor.music_sync_now_playing); unchanged ones aren't resent.
- `home_spotify` event via script.spotify_queue {action: add uri | skip index | search q | clear}. Skip = next ×
  (index+1), 0.25 s apart (Spotify has no "play this queue item"). Spotify's API can't remove or reorder the queue.
- Hub: Up next in the music card (5, "All N"), a search box (renderAll keeps a focused search box's text and caret;
  results show while sensor.spotify_search's state matches the query sent). The TV app doesn't show the queue yet.

## Media (media/, compose profile `media`)

- qBittorrent (:8090) and Jellyfin (:8096) in docker-compose.yml, off unless COMPOSE_PROFILES includes `media`
  (the Mac's .env has tunnel,media). LAN-only: never add them to the tunnel or Cloudflare. Library = MEDIA_DIR
  (default data/media, gitignored): Movies, Shows, downloads, .incomplete; Jellyfin mounts it read-only.
- `python -m media setup` is idempotent: qBittorrent's password replaces the per-start temporary one (from
  `docker logs`), categories movies/shows → those folders (auto TMM), seeding stops at ratio 1 or 24 h, UPnP off;
  Jellyfin's wizard via /Startup/* (remote access off) and libraries via /Library/VirtualFolders, each with
  EnableRealtimeMonitor; VAAPI on /dev/dri/renderD128 (decode h264/hevc/vp9 incl. 10-bit, encode on) where it exists.
  It leaves qBittorrent's listen_port alone behind the VPN (data/gluetun/forwarded_port: the core's to keep). Passwords in
  data/secrets/qbittorrent.json, jellyfin.json (0600); never print them. qBittorrent 409s on editing a category to
  the path it has, so unchanged ones are skipped.
- Versions: Jellyfin 12.4 and qBittorrent 5.3.0 (linuxserver ls487). The Jellyfin Android TV app refuses old servers
  ("Server uses version 10.10.3 which is not supported"), so keep Jellyfin current. qBittorrent 5.3's login answers
  204 with no body (5.0: 200 "Ok."): `signed_in()` accepts both.
- Server: Jellyfin on host networking (the TV app's UDP 7359 discovery) with /dev/dri + RENDER_GID for VAAPI;
  server/setup adds RENDER_GID, PUID, PGID. The TV signs in with Quick Connect. The TV app's Jellyfin tile shows only
  once the app is installed (TvApp.onlyIfInstalled; the manifest's <queries> must list the package).
- Downloads through the core (core/torrents.py): GET/POST `/v1/torrents` (list; add {url: magnet | http(s) .torrent |
  archive:<id>, folder: downloads|movies|shows}), POST `/v1/torrents/{hash}/pause|resume` (qBittorrent 5's stop/start,
  pause/resume before), DELETE `/v1/torrents/{hash}?files=`; scope `torrent/add`, `torrent/<hash>`; adds and removals
  are audited. GET `/v1/torrents/archive?q=` is the Internet Archive's own search (its per-item
  `<id>_archive.torrent`); the home broadband (Three) refuses archive.org at TLS (content filter) until the user turns
  that off. `Watch` (a thread in core serve, only where data/secrets/qbittorrent.json exists) reports
  `sensor.torrents` {items (rounded), speed, done_today, available} every 10 s while downloading (60 s idle), sends
  home_live for downloads of 500 MB or more (once a minute at most, ended when done or removed) and home_notify
  "Downloaded" once per torrent seen unfinished since the core started. Each tick with a finished download also POSTs Jellyfin's
  /Library/Refresh (`jellyfin_scan`, user from data/secrets/jellyfin.json): Jellyfin's realtime monitor skips a library
  folder that was empty when it started ("inaccessible or empty, skipping"), so Movies went unwatched until a restart. Hub and TV System health: a Downloads tile.
  The server's HA configuration.yaml (not in the repo) keeps sensor.torrents out of the recorder.
- Help with legitimate use only (own media, public-domain / Creative Commons, Linux images); no piracy indexers or
  automated grabbing (Sonarr/Radarr/Prowlarr against pirate trackers; torrent-search MCPs over pirate sites, such as
  TorrentClaw or torrent-search-mcp, were asked for and declined).
- VPN (docker-compose.vpn.yml, on the server via COMPOSE_FILE; server/setup adds it once
  data/secrets/wireguard_private_key exists): gluetun v3.41 with Proton VPN Plus over WireGuard, P2P servers only
  (VPN_COUNTRIES, default Netherlands,Switzerland), qBittorrent `network_mode: service:gluetun` with its ports `!reset`
  and :8090 published on gluetun. Proton forwards one port (NAT-PMP); gluetun writes it to data/gluetun/forwarded_port
  and `Watch.sync_port` sets qBittorrent's listen_port to it, interface tun0, on each change of the file's number or
  mtime (qBittorrent needs it re-set after a reconnect even when the number is the same). sensor.torrents gets
  `vpn`: null without a VPN (no data/gluetun/), else {up, country} from gluetun's control server (127.0.0.1:8000,
  GLUETUN_URL; read-only routes with auth none in media/gluetun-auth.toml, since v3.40 every route needs a role) plus
  qBittorrent's connection_status (up is false when it's "disconnected"). Hub and TV tiles: "· VPN: <country>", or
  amber "Paused · VPN reconnecting". server/selfcheck restarts qBittorrent when gluetun started
  after it (a restarted gluetun leaves it in a dead network namespace). The key never goes in .env or the repo.

- Tailscale on the server (server/README.md "Away from home"): hostname homeserver, exit node, `--accept-dns=false`
  (keep it: DNS fragility), IPv4+IPv6 forwarding in /etc/sysctl.d/99-tailscale.conf. qBittorrent and Jellyfin stay off
  the Cloudflare tunnel (Cloudflare's terms on video; qBittorrent can delete files): away, they're reached over Tailscale.

- Offline (2026-12-20): server/selfcheck counts 2-minute checks without the internet (generate_204, then 1.1.1.1);
  5 → `ifdown --force/ifup` the Wi-Fi (ifupdown, /etc/network/interfaces; no NetworkManager), 15 → reboot (shares
  last_reboot's 6 h limit). Only after 20 min of uptime, like the rest.
- Samba on the server (2026-12-20): share Media = data/media for user sid, SMB3 + vfs fruit, `hosts allow` LAN and
  100.64.0.0/10 only, `bind interfaces only = no` (the Tailscale IP ends in .0, which interfaces= rejects); Bonjour via
  /etc/avahi/services/smb.service; password in the Mac Keychain (internet password, smb, homeserver/.local/IP). Template:
  server/smb.conf.example. Only the media library is shared (never data/secrets).
  Finder said "connection failed": the Mac connects over IPv6 (its global address), and hosts allow had only IPv4.
  hosts allow now also has the LAN's IPv6 /64 (from the ISP: if it changes, update it), fe80::/10 and Tailscale's
  fd7a:115c:a1e0::/48. avahi also announces IPv4 only (use-ipv6=no, publish-aaaa-on-ipv4=no in avahi-daemon.conf).
- Memory (2026-12-20): every container has a mem_limit (docker-compose*.yml; applied live with `docker update`, so no
  restart was needed), and server/selfcheck SIGTERMs any `python -m <service>` above MEM_LIMIT_MB (default 1500; the
  supervisor restarts it) and notifies once per 6 h, except investments (notify only: a restart signs in to the
  broker). Why: music_sync reached 5.3 GB RSS on 2026-12-19 (earlyoom killed it); the leak itself isn't found yet.

## When the Mac is away (common/mac.py)

- The Mac runs music sync and announce when it's on (HOME_ONLY), reporting them in sensor.system_health_mac. The
  server stands in while it's away (that sensor stale, or the service not running): spotify_queue publishes
  now-playing from Spotify's player and handles the transport buttons; announce speaks with Piper on the TV. With
  the Mac back, both step aside within a minute, so the two never answer the same thing.
- The sleep timer wakes the TV with a check (a second "on" after TV_WAKE_S if the first was ignored), opens the
  Spotify app on it over adb (open_spotify_on_tv: Spotify only lists the TV while its app is up), and every call on
  the TV's device goes through Sleeper._spotify, which re-finds the TV on a 404 (it drops out or changes id when
  it dozes) and retries once.
- `Awake` (SleepConductor.kt) holds a SCREEN_DIM wake lock while sensor.sleep_timer is on or music plays
  (AudioManager.isMusicActive, polled every 20 s, 2 min grace): the TV's own inactivity sleep (secure sleep_timeout,
  19 min here) ignores background music and cut sleep timers short (Spotify then 403s on the final pause).
- The TV app doesn't rely on that adb (the TV switches debugging off when its Wi-Fi drops): SleepConductor.kt, started
  by HomeButtonService (its own process, which may open activities from the background, with its own HaClient),
  watches sensor.sleep_timer. `starting` → it opens Spotify (leanback intent); once playing (starting false) it waits
  SETTLE_MS and opens HomeActivity with the `saver` extra → HomeApp.openSaver → HomeScreen shows the Screensaver,
  which is SleepNight while the timer runs. `adb shell am start -n com.sid.home/.HomeActivity --ez saver true` shows it.
- The sleep timer's start waits up to a minute for the TV in Spotify and reports `starting` meanwhile (the Hub and
  TV app say "Starting on the TV…"); a cancel or newer start during that wait wins (it crashed on a None timer).

## Background jobs (task kind `run`, core/jobs.py)

- The server as plain compute for any Claude Code session (the home-state skill's `job`, `jobs`, `status`, `logs`,
  `fetch`, `cancel`): a Python script or shell command in a throwaway container (jobs/Dockerfile: Python 3.13 with
  requests, httpx, bs4, lxml, pandas; image tagged by the Dockerfile's hash, built on first use) that sees only
  data/tasks/<id>/ as /work, runs as uid 1000 with --cap-drop ALL, no-new-privileges, 1 GB / 2 CPUs / 30 min by
  default (4 GB, 4 CPUs, 180 min at most), with the internet. No Claude on the server: the user wanted plain compute,
  and `agent` tasks are only offered by a worker that has Claude Code. Output in output.log; GET
  /v1/tasks/<id>/files[/path] serves the folder (confined to it; tests/test_core.py tries to escape).
- Containers can reach the LAN (the core and HA need their tokens); keep that in mind before widening anything.
- The Hub's health card lists the last 8 tasks (running first; `sensor.core_tasks`, tasks.summary: scheduled runs
  hidden unless running or failed, except the latest run of each user-scheduled `run` job); tapping one opens its panel
  (app.js openJob): status, times, error, files, and its output.log live, which hostwatch streams on request
  (`hostwatch_watch` {job, hello?} -> `hostwatch` {job, lines, backlog?, missing?}; JobLog reads data/tasks/<int>/).
- Notifications: a job prints `NOTIFY: msg` or `NOTIFY[key]: msg`; the worker (notify_phone) fires HA's
  `home_notify` {title, message, tag} with its own TOKEN (the job has none), and homeassistant/automations/
  home_notify.json sends it to the iPhone (passive 22:00-08:00). Keyed ones are recorded in state/jobs/notified and
  not resent for 12 h unless the message changes; 3 per run at most. Repeating jobs are core schedules of kind `run`
  (`job ... --every 30m --name x`, `schedules`, `unschedule x`).

## Alerts to the phone (homeassistant/automations/home_alerts.json)

- Push notifications through the Home Assistant app (`notify.mobile_app_sidharrths_iphone`), for things that need Sid:
  a server service not running (5 min), the server's supervisor silent (5 min), disk < 10 %, `temp_c` >= 85,
  `mem_free_pct` < 5, `strip_connected` false (10 min), investments paused, `tv_adb` false for 15 min while the TV
  is on (Android turns wireless debugging off whenever the TV's Wi-Fi drops, e.g. a router restart; only the TV's
  settings turn it back on). One per problem (`tag` = the trigger id
  without `_ok`); its `_ok` trigger sends `clear_notification` with the same tag, so it quietly goes away; passive
  (silent) 22:00-08:00; tapping opens the Hub's Devices page. Not watched: Home Assistant itself down (it's the
  sender), and the Mac (it sleeps).
- Calm by design (the user has ADHD): add a problem only if it needs the user to act, with a `for:` long enough to skip
  blips, and keep the wording plain.

## Voice assistant (compose profile `voice`, server)

- Whisper (wyoming-whisper 3.8.1, small-int8, English, a prompt with the home's words; ~3.8 s a command on the Ryzen;
  base misheard "desk lamp" as "Jess clamp") and Piper (2.5.2, en_GB-jenny_dioco-medium) on 127.0.0.1:10300/10200;
  apply.py adds them as Wyoming entries and the pipeline in homeassistant/voice_pipeline.json ("Home (local)",
  preferred): Home Assistant's own intents. Run apply ON the server.
- Piper's downloader stopped short twice (58.9 of 63.2 MB, "INVALID_PROTOBUF"): fetch a voice with curl -C - and
  check its size against Hugging Face's.
- A local LLM was tried and switched off (profile `ai`, not in COMPOSE_PROFILES; see docker-compose.yml): even on the
  Vega via Vulkan (OLLAMA_VULKAN + OLLAMA_IGPU_ENABLE, /dev/dri) HA's ~4k-token prompt took 18 s+, qwen2.5:3b and
  qwen3:4b-instruct answered badly, and memory spilled 2 GB to swap. With prefer_local_intents, HA only sends
  questions to the LLM; actions stay local. Models kept in data/voice/ollama.
- The phone: a Shortcut with the Home Assistant app's Assist action (Siri, or the Action button). Apple does the
  speech-to-text there; the pipeline's agent does the rest. No HA token on the phone: the app signs in itself.
- Two template entries once both made "Cabinet light" (apply matches by title; a rename made a second): the copy was
  deleted and the original retitled. Rename a template's entry title along with its name.

## Calendars

- The Hub (`calIds`) and the TV app take every `calendar.*` entity, so a new calendar in Home Assistant shows on both
  with nothing else to change; the widget shows no calendar by design.
- iCloud: CalDAV, from ICLOUD_USERNAME / ICLOUD_APP_PASSWORD via homeassistant.apply. Google (or any iCal link):
  `bin/add-calendar <Name>` reads the private "Secret address in iCal format" from the clipboard and runs the
  `remote_calendar` config flow over REST; the link is a credential, so never print it, log it or ask for it in chat.
  It lives only in .storage/core.config_entries.
- `remote_calendar` polls once a day (SCAN_INTERVAL); automations/calendar_refresh.json calls
  homeassistant.update_entity on `integration_entities('remote_calendar')` every 15 minutes.

## The bedside box (esphome/)

- An ESP8266 (WeMos D1 R1: Uno-shaped, CH340, only a RESET button) running ESPHome, in Home Assistant's ESPHome
  integration as "Bedside". esphome/bedside.yaml; tools in esphome/.venv (not in git), keys in esphome/secrets.yaml
  (not in git, 0600, random api_key + ota_password). Update over Wi-Fi: `esphome/.venv/bin/esphome run
  esphome/bedside.yaml --device <its address> --no-logs` (Docker on the Mac has no mDNS, so bedside.local may not
  resolve from HA; the integration was added by IP). USB only for a first flash (/dev/cu.usbserial-*).
- Wi-Fi is never in the repo: the board's captive portal ("Bedside setup") takes it from a phone. 2.4 GHz only.
- The board only reports; behaviour is in automations/bedside_*.json: the dial (sensor.bedside_dial, pot on A0,
  inverted in firmware so clockwise = brighter, sent only on ≥2-point moves) controls the lights that were on when a turn began (first reading after 20 s
  of rest; ids in input_text.bedside_dial_lamps): all follow it, under 3 % off, above it on at its level; nothing on
  at the start = the set it last turned off, else the two TV lamps; 0.2 s settle, then one command to all; it ignores the first reading after a reconnect; binary_sensor.bedside_sleep_button
  (GPIO0 to GND, no button wired yet) runs script.sleep_mode; the module's blue LED glows while sensor.sleep_timer is on.
- Health: a "Bedside box" tile in the Hub's and the TV's System health (Online · dial at N%, or Offline when
  sensor.bedside_dial is unavailable: unplugged or off the Wi-Fi); shown only once the board exists.
- Music sync, while on, sets brightness itself and overrides the dial.
- Next: a VS1838B receiver for the kit's IR remote (the user's kit has the KY-022 carrier board but no sensor).

