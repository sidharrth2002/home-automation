<p align="center"><img src="docs/banner.svg" width="100%" alt="home-automation: three lamps glowing in shifting colours"></p>

<p align="center">
  <b>The setup that runs my room in London.</b><br>
  Three WiZ bulbs, two LED strips, a TCL Google TV, a mini PC and a Mac, tied together with Home Assistant,<br>
  a handful of Python services, a central state API, and a dashboard built from scratch.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Home_Assistant-Docker-18BCF2?style=flat-square&labelColor=15151c&logo=homeassistant&logoColor=white" alt="Home Assistant">
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&labelColor=15151c&logo=python&logoColor=white" alt="Python 3.11">
  <img src="https://img.shields.io/badge/FastAPI-SQLite-009688?style=flat-square&labelColor=15151c&logo=fastapi&logoColor=white" alt="FastAPI and SQLite">
  <img src="https://img.shields.io/badge/OpenTelemetry-Grafana-F46800?style=flat-square&labelColor=15151c&logo=opentelemetry&logoColor=white" alt="OpenTelemetry and Grafana">
  <img src="https://img.shields.io/badge/Claude-MCP_+_skills-D97757?style=flat-square&labelColor=15151c&logo=claude&logoColor=white" alt="Claude">
  <img src="https://img.shields.io/badge/Android_TV-app-3DDC84?style=flat-square&labelColor=15151c&logo=android&logoColor=white" alt="Android TV">
</p>

<p align="center">
  <a href="#an-evening-with-it">Tour</a> &nbsp;·&nbsp;
  <a href="#the-hub">The Hub</a> &nbsp;·&nbsp;
  <a href="#everything-it-does">Features</a> &nbsp;·&nbsp;
  <a href="#how-it-fits-together">Architecture</a> &nbsp;·&nbsp;
  <a href="#running-it">Run it</a> &nbsp;·&nbsp;
  <a href="#deep-dives">Deep dives</a>
</p>

<br>

<p align="center"><img src="docs/hero.jpg" width="100%" alt="The TV's screensaver, a photo frame with a clock and what's playing, next to the Hub on a phone"></p>
<p align="center"><sub>The TV's screensaver and the Hub on a phone. Every picture here is the Hub's demo mode: made-up data, nothing of mine.</sub></p>

<br>

## An evening with it

<table>
  <tr><td align="right" valign="top" nowrap><b>18:40</b></td><td>I get in and tap <b>Welcome home</b>. The lamps by the TV come up in blue, settle to warm white, and the TV wakes up and says <i>"Welcome home, Sid."</i></td></tr>
  <tr><td align="right" valign="top" nowrap><b>19:15</b></td><td>I put Spotify on. The two TV lamps, the strip behind the TV and the one behind the cabinet land on the beat, in colours that follow the music's key (or the album cover, if I ask).</td></tr>
  <tr><td align="right" valign="top" nowrap><b>20:30</b></td><td>I switch to Netflix. They drop to a dim warm glow that barely moves, so I stop noticing them.</td></tr>
  <tr><td align="right" valign="top" nowrap><b>22:30</b></td><td>The desk lamp has been following the sky all day. By now it's down to candle colour.</td></tr>
  <tr><td align="right" valign="top" nowrap><b>23:30</b></td><td>In bed, I pick a playlist and 45 minutes on my phone. It plays on the TV, the room glows warm and then goes dark, the screen turns almost black with just the minutes left, and the music fades out until the TV switches itself off.</td></tr>
  <tr><td align="right" valign="top" nowrap><b>any time</b></td><td>Leave the TV alone for a minute and it becomes a photo frame with a clock, what's playing and which lamps are on.</td></tr>
</table>

## The Hub

<p align="center"><img src="docs/hub.jpg" width="100%" alt="The Hub: the lamps as glowing orbs, music sync with the album cover, scenes and the week's calendar"></p>

The dashboard is plain HTML and JavaScript on Home Assistant's websocket API, with no build step. The orbs are the
lamps in whatever colour they are right now, and the whole page takes its light from them. Below
the fold: the photo frame, every account in one place, the desk lamp's view of the sky, a remote for the TV and a
health card that says what's running and how fresh everything is. When something needs me (a service down, the
server running hot or low on space, the cabinet strip disconnected) my phone gets one calm notification, silent at
night, which disappears by itself once it's fixed. The music card shows Spotify's **Up next**: press
a song to jump to it, or search and add one.

<table>
  <tr>
    <td width="62%" valign="top"><img src="docs/hub-money.jpg" alt="The Investments card: totals, a chart, asset class and regional exposure, every account by provider, and holdings"></td>
    <td width="38%" valign="top"><img src="docs/hub-health.jpg" alt="The System health card: every service, feed and device, and the background tasks"></td>
  </tr>
  <tr>
    <td valign="top"><b>Money.</b> Every account from every provider, what it's invested in and where in the world, and each fund's price history. Every amount stays blurred until I tap the eye, as it is here.</td>
    <td valign="top"><b>Health.</b> Every service, data feed and device, and the background jobs Claude is running for me.</td>
  </tr>
</table>

<img src="docs/hub-server.jpg" width="100%" alt="The Server card: the machine's processor, temperature, memory, disk, Wi-Fi and uptime, over a live log you can filter">

**Server.** On a desk-sized screen there's a card for the machine the home runs on: its processor, temperature,
memory, disk and Wi-Fi signal, over a live log of everything on it (the home's own services, Home Assistant and the
other containers, the system log) that I can filter by source, level or text. It streams through Home Assistant only
while the card is on screen, with anything that looks like a password or key masked before it leaves the machine.

<img src="docs/tv.jpg" width="100%" alt="The Hub as an app on the TV">

**On the TV** the Hub is a native Android TV app (Kotlin and Compose for TV) with its own tile in the launcher: the
same cards as pages that each fit the screen, a rail on the left to move between them, big tiles for Netflix, Prime
Video, YouTube and Spotify (and Jellyfin, for the home's own films, once it's installed), a Sleep timer tile, and
the remote's focus moving with Google TV's own animations. The same app is the TV's **screensaver**, at the top of this page.

**On the phone** it's a home-screen web app in five pages you swipe between (Home, Music, Today, Money, Devices),
with a tab bar at the bottom: the lamps as a list with a slider each, the sleep timer's playlists as a list you can search, and nothing moving on its own so swiping stays smooth.
There's also an iPhone widget in the same style and a set of Shortcuts, so I can flip a lamp
without opening anything. Neither holds a Home Assistant password: they read a small feed and call
single-purpose webhooks that only work on my home network.

**Or just say it.** One press of my iPhone's Action button, or *"Hey Siri, Home"*, and I can say *"turn the TV
strip off"* or *"is the desk lamp on?"* from anywhere. Home Assistant works out what I mean on the mini PC, at once
and without a cloud service, and answers in a British voice; the same speech recognition (Whisper) and voice
(Piper) run there too, ready for a microphone by the bed.

**And I can just ask Claude.** Home Assistant's MCP server gives it the lights, the TV, the scenes and the calendar,
so *"turn the TV lamps blue"* or *"lights out"* just works. Another set of tools gives it the home state itself, so
a Claude session looking after my finances can update the portfolio the Hub shows, and any Claude Code session can
hand the mini PC a job (a scraper, a long script), once or every so often: it runs in a sandbox there, the results
come back when it's done, and it can ping my phone when it finds something (a PS5 back in stock, say). Tapping a job in the Hub's health
card shows its log, live while it runs, on the phone or the desktop.

## Everything it does

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/icons/music.svg" width="40"><br><b>Music sync</b><br><sub>Real beat tracking, a beat grid predicted ahead, so the lights land on the kick instead of lagging it. Listens to the Mac, or to the room through the TV's own microphone when the music comes out of the TV.</sub></td>
    <td width="50%" valign="top"><img src="docs/icons/tv.svg" width="40"><br><b>TV mode</b><br><sub>Bias lighting for watching things: warm white, very dim, nothing flashes. Brighter in a bright room, following the sun and the clouds.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/desk.svg" width="40"><br><b>A desk lamp that follows the sky</b><br><sub>Colour and brightness from the sun, cloud and rain, winding down to candle light at night. Change it by hand and it leaves it alone for two hours.</sub></td>
    <td valign="top"><img src="docs/icons/welcome.svg" width="40"><br><b>Welcome home, and a voice</b><br><sub>One button: lights, the TV, and a spoken hello through the TV in a British voice. Any automation can say something the same way.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/strip.svg" width="40"><br><b>A Bluetooth strip, made a real light</b><br><sub>It only came with a phone app. The Mac holds the connection, so to everything else it's just another light, and it plays its own part in the music shows.</sub></td>
    <td valign="top"><img src="docs/icons/photos.svg" width="40"><br><b>Photos worth a wall</b><br><sub>A few good ones from 18,000 in OneDrive, picked on the Mac by looking at faces: people first, no lone selfies. Read-only, by construction and by test.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/money.svg" width="40"><br><b>Money in one place</b><br><sub>Hargreaves Lansdown (no API, so it logs in like the website, built so it can't lock the account), Trading 212, the bank, Premium Bonds prize checks, and each fund's asset and regional exposure.</sub></td>
    <td valign="top"><img src="docs/icons/core.svg" width="40"><br><b>One state, one API</b><br><sub>A local database behind FastAPI holds everything the screens show, versioned and backed up, with scoped tokens for anything that writes to it.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/tasks.svg" width="40"><br><b>Background jobs</b><br><sub>"Go through these spreadsheets", "find a few good restaurants near X": each runs as a headless Claude Code session, tracked with its progress and result. Recurring jobs too.</sub></td>
    <td valign="top"><img src="docs/icons/claude.svg" width="40"><br><b>Claude, everywhere</b><br><sub>Ask for the lights in plain English, or let another Claude session read and update the home state through a skill or an MCP server.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/sleep.svg" width="40"><br><b>Falling asleep to music</b><br><sub>Pick a playlist and a length on the Hub, the TV or the phone: it plays on the TV through Spotify, the room winds down to a warm glow and then dark, the music fades out over the last ten minutes, and the TV switches itself off.</sub></td>
    <td valign="top"><img src="docs/icons/media.svg" width="40"><br><b>Films and shows on the TV</b><br><sub>Torrents download into a library that the TV's Jellyfin app streams, sorted into films and series with their posters. All of it stays on the home network.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/telemetry.svg" width="40"><br><b>Logs, metrics and traces</b><br><sub>Every service reports over OpenTelemetry to a local Grafana: health, errors, API latency and every log line, searchable.</sub></td>
    <td valign="top"><img src="docs/icons/switch.svg" width="40"><br><b>One switch</b><br><sub><code>./home up</code> and <code>./home down</code> start and stop everything, and a supervisor restarts anything that falls over.</sub></td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/icons/read.svg" width="40"><br><b>Read later, on the TV</b><br><sub>Share an article from the phone: the server keeps just the article and reads it aloud in the local voice, so it's there to read on the TV or the Hub, or to listen to while cooking.</sub></td>
    <td valign="top"><img src="docs/icons/core.svg" width="40"><br><b>Backed up every night</b><br><sub>What can't be rebuilt goes to Google Drive at 03:30, encrypted before it leaves the house: Google only sees scrambled names. Two weeks kept, a restore tested, and the Hub shows when the last one ran.</sub></td>
  </tr>
</table>

## How it fits together

```mermaid
flowchart LR
    subgraph inputs["In"]
        direction TB
        music["Music on the Mac<br/>(system audio, mic, Spotify)"]
        tvmic["The TV's own microphone<br/>(streamed by the TV app)"]
        feeds["OneDrive, HL, Trading 212,<br/>FT (all read-only)"]
        calendar["iCloud + Google<br/>calendars"]
        claude["Claude<br/>(chat, Code, Desktop)"]
        voice["Siri / the Action button,<br/>the share sheet (Read later)"]
    end
    subgraph server["Mini PC (Debian, always on, systemd)"]
        direction TB
        ha["Home Assistant<br/>(Docker)"]
        services["Services<br/>photos · investments · backlight (Bluetooth)<br/>widget feed · sleep timer · Spotify queue<br/>TV watchdog · Server card"]
        core[("core<br/>state database + API")]
        worker["Task worker<br/>(background jobs)"]
        extras["Whisper + Piper (voice)<br/>Jellyfin + qBittorrent<br/>Grafana (Docker)"]
        ssync["music sync<br/>(from the TV's mic)"]
        services -->|"state"| core
        worker <-->|"tasks"| core
        core -->|"sensors"| ha
        extras <--> ha
    end
    subgraph mac["Mac, when it's on"]
        direction TB
        sync["music sync · voice<br/>(Core Audio, its voices)"]
    end
    tunnel["Cloudflare Tunnel<br/>(no open ports)"]
    subgraph out["Out"]
        direction TB
        lights(("Bulbs + two LED strips"))
        screens["Hub · TV app · iPhone<br/>(widget, alerts)"]
    end
    music --> sync
    tvmic -->|"home Wi-Fi, while it's on"| ssync
    ssync -->|"light shows"| lights
    feeds --> services
    calendar --> ha
    claude -->|"home-state"| core
    claude -->|"MCP"| ha
    voice --> tunnel
    sync <-->|"over the home Wi-Fi"| ha
    sync -->|"light shows<br/>(direct, low latency)"| lights
    services --> lights
    ha --> lights
    ha <--> screens
    ha <--> tunnel
    tunnel <-->|"from anywhere"| screens
    extras -->|"films and shows"| screens
```

Everything always-on runs on a small mini PC (a Ryzen box on Debian) under systemd, so it comes back by itself after
a reboot or a power cut: Home Assistant and the other containers, the central state service with its task worker,
and the services for photos, investments, the sleep timer, Spotify's queue, the phone widget and the TV. The cabinet
strip hangs off its Bluetooth. Music sync runs on the server too, listening to the room through the TV's own
far-field microphone (the TV app streams it over the home Wi-Fi while music sync is on). The Mac adds its own copy
for the Mac's sound, and the server's steps aside whenever that one runs. Both talk to the server over the home Wi-Fi, and the house carries on when the Mac
sleeps. From outside, the Hub is at a subdomain of my own domain through a Cloudflare Tunnel, behind Home
Assistant's login, with no ports opened on the router; qBittorrent and Jellyfin stay on the home network.

Shared state goes through `core`: services and other clients write to its API, it keeps the data in SQLite, and it
pushes what the screens need into Home Assistant. [docs/core.md](docs/core.md) has the design. Every service also sends its logs, metrics and
traces to a local Grafana ([docs/telemetry.md](docs/telemetry.md)), and the Hub's Server card streams the live logs.
Each part's own detail, with diagrams, is in those docs and in [CLAUDE.md](CLAUDE.md).

## Running it

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # TOKEN = a Home Assistant long-lived token
./home up
.venv/bin/python -m homeassistant.apply    # pushes helpers, automations, dashboards and the Hub
```

The Hub is at `http://localhost:8123/hub-live`, or full screen at `/local/hub/index.html`. Turn on *Allow local
communication* in the WiZ app first. The first run asks for system audio, microphone and Spotify permissions.

```sh
./home up | down | restart | reload | status     # down puts the bulbs back before stopping anything
./home logs music_sync
bin/ha states light                              # quick look at anything in Home Assistant
bin/ha call script.turn_on script.welcome_home
tv-app/deploy                                    # build the TV app and install it on the TV
.venv/bin/python -m sleep login                  # once: the sleep timer's and Up next's own Spotify sign-in
.venv/bin/python -m media setup                  # once, with COMPOSE_PROFILES=media: torrents and Jellyfin
```

**Always on, from anywhere.** That's one machine. Mine runs as two: a small Linux box (a mini PC on Debian) is the
always-on server (systemd brings it back after a reboot or a power cut), the Mac only adds what needs a Mac (music
sync, its voices), and the Hub is reachable from outside at a subdomain of my own through a Cloudflare Tunnel, with no
router ports opened. [server/README.md](server/README.md) is the step-by-step: `server/setup` and
`server/check-hardware` on the server, `server/move-from-mac` and `server/use-server` on the Mac. After that,
`homeassistant.apply` runs on the server (it writes Home Assistant's config folder there).

## Deep dives

<details>
<summary><b>Music sync</b></summary>
<br>

`python -m music_sync` connects to Home Assistant and creates its own controls:

| Entity | |
| --- | --- |
| `input_boolean.music_sync` | On/off. The bulbs go back to how they were when it stops, after 30s of silence, or on the next run after a crash. |
| `input_select.music_sync_mode` | `auto`, `calm`, `party` (chases, strobes on drops), `tv`, `classic` (the original wiz_spotify algorithm). |
| `input_select.music_sync_colours` | `Music key` (default: colours follow the music) or `Album art`. |
| `input_number.music_sync_sensitivity` | Onset threshold. Up if it reacts to noise, down if it misses beats. |
| `input_number.music_sync_latency` | Sends beats this many ms early to cover bulb lag. Negative for Bluetooth speakers. |
| `sensor.music_sync_tempo` | Detected BPM and whether the beat grid is locked. |
| `sensor.music_sync_now_playing` | Track, cover, palette and playback position. |

The analysis (`analysis.py`, `show.py`) works on 23 ms STFT hops: spectral-flux onsets in three bands with adaptive
thresholds, tempo from autocorrelation, beat phase from a comb filter plus a PLL that nudges the grid towards
detected kicks. Once it's locked, beats are predicted and sent early. Hue comes from a chroma vector mapped onto the
circle of fifths, so it follows the key. There's per-band AGC and a simple breakdown-then-drop detector. Each bulb
is rate limited and identical updates are skipped.

Where it listens: `tv` mode always uses the mic. The other modes use the Mac's audio, but if that's silent for 3s
while the TV is on they switch to the mic (with a slow gain stage, since a laptop across the room hears the TV at
about -55 dBFS) and switch back after 1.5s of sustained Mac audio. Spotify's own state can't decide this, because the
Mac app says "playing" while it's acting as a remote for the TV.

Album colours: `nowplaying.py` asks Spotify over AppleScript what's playing (no developer account, and it won't
launch Spotify if it's closed). `palette.py` runs k-means on the cover, merges near-duplicate hues, throws out
black, grey and white and keeps up to four colours. `script.music_command` does play/pause/next/previous on the
Mac's Spotify if it's open, otherwise on the TV.

System audio comes from the bundled [audiotee](https://github.com/makeusabrew/audiotee) binary (MIT, macOS 14.2+).
Nothing is recorded; audio only lives in memory.

</details>

<details>
<summary><b>TV mode and the desk lamp</b></summary>
<br>

**TV mode** is warm white between 2200 and 2700K at 15% after dark. While it's light outside the two side lamps stay
off and the strips sit at their dimmest (10%); as it gets dark they come back, fading over about a minute, with a gap
between off and on so clouds at dusk don't flick them. How light it is outside comes from `sensor.outdoor_light`: the
sunlight reaching the ground at home in the Met Office's UK model (via Open-Meteo, clouds included), every 10 minutes. Loud scenes can push it up by at most 8 points over about 3
seconds, and it settles back over about 8. It listens to the room, so it works with every app (Netflix too), and it
never times out on quiet scenes. On the server it hears the TV itself: its own sound, exactly, for apps that allow it
(Spotify, YouTube), or its far-field microphone for those that don't (Netflix). The TV app streams it to music sync
while it's on, in 20 ms pieces, never more than a fifth of a second queued (after a Wi-Fi stall it
drops what's late and comes back live), reconnecting by itself. The *TV bias lighting* automation starts it when the TV turns on (unless music sync is already
running) and stops it when the TV turns off, and only on a real off-to-on change, otherwise every Home Assistant
restart would trigger it.

**A sunrise to wake up to.** Set a time in the Hub (or ask Claude), and for the 20 minutes before it the lamps by the
TV and the strip behind it rise from the faintest deep amber to a soft warm white, one gentle step a minute. Any scene,
or switching the lamps off, stops it.

**On this day.** The photo frame starts each day's set with photos taken on that date in past years, captioned
"On this day · 2023 · 3 years ago", before the rest.

**On the lock screen.** While a sleep timer runs, the iPhone's lock screen (and the Dynamic Island) counts it down
with the playlist and when it ends; extend it and it moves, cancel it and it goes. A job you started on the server
shows there too while it runs, with its progress, and gives way to a single quiet "Done" when it finishes. These are
the Home Assistant app's Live Activities: the countdown ticks on the phone itself, and updates are silent and at
most once a minute. Quick jobs and scheduled ones never show.

**Read later.** On the iPhone, Share → *Read later* sends the page to the server (a one-step signed shortcut,
`python -m readlater shortcut`), or paste a link into the Hub's Read later card. The server fetches the page, keeps
only the article (trafilatura), and records it in the voice assistant's Piper voice as an MP3, about eight times
faster than it takes to listen; the phone gets a quiet "Ready" when it's done. The TV's Today page and the Hub list
what's saved: open one for a calm reader with Listen at the top (it carries on where you left off, on that screen),
and Done removes it everywhere. It only ever fetches public pages, never an address on the home network, whatever
the link says.

**Switching a light off always wins.** Turn one off in the middle of a show, in any mode and from anywhere (the Hub,
the TV, the phone, Claude), and it goes off and stays off while the others carry on, and after the show too. Turn it
back on and the show has it again.

The **desk lamp** lives entirely in Home Assistant (`homeassistant/templates/`, `automations/desk_lamp_*.json`):

- `sensor.outdoor_daylight` estimates the light through the window from the sun's elevation (0 at -4°, full at 30°),
  cloud cover (up to -70%) and rain, fog or snow (another -20%).
- `sensor.desk_lamp_target_colour` is 4000-5200K during the day (cooler when it's overcast, to match the light
  outside), 2700K around sunset, and 2200K from the 21:00-22:30 wind-down until 05:00.
- `sensor.desk_lamp_target_brightness` scales to `input_number.desk_lamp_max_brightness`: the full value in the dark,
  less on bright days, 45% of it late at night, and at most 35% of it while the TV is on.

It only adjusts the lamp when it's already on. A manual change that's clearly off target pauses it for 2 hours.
Music sync never touches this bulb.

</details>

<details>
<summary><b>Welcome home and the voice</b></summary>
<br>

`homeassistant/scripts/welcome_home.json` is the sequence. WiZ bulbs can't do transitions, so the power-up is a
quick ramp of brightness steps in blue before they settle to 2700K, and the desk lamp comes on at its adaptive level.
If the TV was off it's switched on (pressed again if it ignores the first) and the greeting plays inside the Hub,
about 15 seconds after the press, most of that the TV booting. If it was already on, it's said only when the TV is
idle, so it never cuts off whatever's playing.

The voice is `announce/`. It speaks with macOS's own text to speech whenever Home Assistant fires a `home_say`
event, so any script or automation can say something. On the server it uses the voice assistant's Piper voice: Home
Assistant renders it to an MP3, and the TV app plays it itself, bringing the Hub to the front first if the TV was
idle or just woke. Nothing is cast, so Google's "Default Media Receiver" screen never takes over the TV.

```json
{"event": "home_say", "event_data": {"text": "Goodnight, Sid.", "target": "tv"}}
```

It picks the most natural British voice installed. The built-in compact voices sound robotic; Apple's Premium
voices (System Settings > Accessibility > Spoken Content > Manage Voices, e.g. Jamie) sound far more human and are
picked up as soon as they're downloaded. Text goes to `say` as a plain argument, never through a shell.

</details>

<details>
<summary><b>The TV app and the screensaver</b></summary>
<br>

`tv-app/` is a native Android TV app (Kotlin, Jetpack Compose for TV) that talks to Home Assistant directly, with a
launcher banner, and is also the TV's screensaver (below). The web Hub has a TV mode of its own too: a 1280-wide canvas scaled to the screen, arrow-key
navigation to the nearest control in that direction (sliders take left and right), Back closing an open panel
before leaving the app, and the Hub's own TV remote hidden, since you're holding the real one. On Home
Assistant's one-off sign-in page the arrows step between fields. TV GPUs struggle with heavy blur, so TV mode also
swaps the frosted glass for near-solid cards. `?tv=1` shows TV mode in any browser.

The **screensaver** is the TV app's own (the same one as Home's Screensaver tile): your photos full screen,
cross-fading slowly, or the soft ambient glow when there are none, with the time, the date, what's playing, the
weather and the lights. The words drift a little each minute so nothing burns in, and it keeps going with the Mac
off (photos already on the TV). Google TV hides third-party screensavers in its settings,
but the setting underneath accepts any installed one, so it's switched over adb, with the original recorded first
so it can go back. The Hub's `?ambient=1` is the browser version of it.

```sh
tv-app/deploy                  # build with Gradle, install over adb and open it (TV_HOST in .env)
tv-app/deploy --no-open        # install without opening it, e.g. while someone's watching
tv-app/screensaver on | off | test | status
tv-app/screensaver delay 1     # start it after a minute idle
```

The TV needs Developer options with **Wireless debugging** on. Pair once with the code it shows
(`adb pair <tv>:<port> <code>`); after that `deploy` finds the TV by itself. The Hub's address is baked in at build
time, so redeploy if the Mac's address changes. Building needs JDK 17 and the Android SDK
(`brew install openjdk@17` and `brew install --cask android-commandlinetools`, then the platform and build tools
through `sdkmanager`).

</details>

<details>
<summary><b>The sleep timer and Spotify's Up next</b></summary>
<br>

`python -m sleep` runs the timer, started from the Hub, the TV app or the phone (`script.sleep_timer_start`, with a
playlist and a length). It wakes the TV if it's off, plays the playlist on it through Spotify Connect, and starts
`script.sleep_lights`: music sync off, then a warm glow stepping down to dark. Over the last ten minutes the volume
fades in a straight line (turn it down yourself and it stays down, fading on from there); at the end the music pauses, the volume goes back to where it was, and the TV and lights
go off. The TV's own sleep timer is set over adb two minutes later, as a backup (the TCL setting
`tcl_app_power_off_time_delay` is in milliseconds). A running timer survives a restart. While it runs, the Hub and
the TV count down. The TV app follows the timer itself (no adb needed): it opens Spotify as the timer starts, and once
the music plays it puts up the night screen, near-black with only the time left. Any button on
it opens the Music page to pause or cancel. The TV is held awake while a timer runs, and whenever music plays (its own "switch off after
19 minutes without the remote" ignores music otherwise). +15 min and Cancel are on every screen.

`python -m spotify_queue` reports Spotify's queue to the Hub and handles `script.spotify_queue`: jump to a song in
it, search, add. Spotify's API can't remove or reorder queued songs. Both use their own Spotify sign-in
(`python -m sleep login`, after adding SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET from a Spotify developer app with
the redirect `http://127.0.0.1:8798/callback`), or Home Assistant's Spotify token until then. Playback control needs
Spotify Premium.

</details>

<details>
<summary><b>Films and shows: torrents to the TV</b></summary>
<br>

qBittorrent and Jellyfin, in `docker-compose.yml` under the `media` profile, both on the home network only. Torrents
added at `:8090` land in a library (MEDIA_DIR): the category `movies` in Movies, `shows` in Shows, anything else in
downloads, with unfinished files kept apart so a half-downloaded film never shows. Jellyfin (`:8096`) streams the
library to its Android TV app, which signs in with Quick Connect. `python -m media setup` does the rest once: the
folders, a real qBittorrent password (in data/secrets/), seeding limits, UPnP off, and Jellyfin's first-run wizard
and libraries. On the Linux server Jellyfin uses the graphics for any video the TV can't play as it is
([server/README.md](server/README.md), section 7).

Downloads also go through the core's API (`/v1/torrents`), so they can be started from chat with a magnet link, a
`.torrent` link or an Internet Archive item (its own search, `/v1/torrents/archive`). qBittorrent itself stays off the
internet, and on the server it can download through Proton VPN (docker-compose.vpn.yml, gluetun): only qBittorrent
uses the tunnel, and it pauses rather than leaks if the tunnel drops. System health on the Hub and the TV shows the overall progress, a big download gets a lock-screen Live
Activity, and a notification says when it's done. There's no search of torrent sites and no automated grabbing.

</details>

<details>
<summary><b>The bedside box: a dial for the lamps</b></summary>
<br>

A spare ESP8266 board with a potentiometer from a starter kit, running [ESPHome](https://esphome.io)
(`esphome/bedside.yaml`). Turn the dial and whatever lights were on when you touched it follow it together; turn it
right down and they switch off, and turning it back up brings the same ones back. A resting dial sends nothing. The board only reports, and Home Assistant decides what that does
(`automations/bedside_*.json`), so changing its job needs no new firmware. Its small LED glows faintly while a sleep
timer runs. Its Wi-Fi password is entered from a phone on the board's own setup network, so it's in neither the repo
nor `.env`; later updates go over Wi-Fi. Next: an infrared receiver, so the kit's little remote works from bed.

</details>

<details>
<summary><b>Investments</b></summary>
<br>

HL doesn't have an API, so `investments/hl.py` logs in the way the website does and reads the portfolio pages. It's
a port of [hl-api-client-net](https://github.com/jonathanmadeley/hl-api-client-net). HL locks the account after a
few failed logins, so I was careful with this one:

- Credentials are checked locally first: the secure number has to be 6 digits and the date of birth has to be
  unambiguous.
- The password is only submitted if the page asks for exactly three secure-number digits it can identify.
- Any failed, interrupted or unexpected login stops automatic logins completely. Nothing retries. It stays stopped
  until `python -m investments login` works when run by hand.
- At most 8 automatic logins a day, and the session cookie is reused so most refreshes don't log in at all.

Price history for each fund comes from the FT's public fund pages (`investments/prices.py`), looked up by ISIN and
fetched once a day; only fund identifiers are sent to the FT. Clicking a holding opens its price chart with my
average cost marked, returns over each period and the position itself.

Trading 212 has an official API, so `investments/t212.py` just uses a read-only key and GET requests to read the cash
balance and the interest paid on it. If it ever refuses the key, it stops and doesn't retry, the same as the HL side.

```sh
.venv/bin/python -m investments setup        # HL details into the macOS Keychain
.venv/bin/python -m investments login        # one login by hand, then it refreshes hourly
.venv/bin/python -m investments setup-t212   # Trading 212 key and secret into the Keychain
```

The fetched holdings go to the central state service as snapshots (`portfolio/hl`, `portfolio/t212`), next to the
sources a Claude session keeps up to date for me, and core merges them into what the Hub shows. Hourly, holdings
written by hand with units and an ISIN are revalued from FT prices, with their price history for the charts.

**Exposure.** Once a week each fund's asset allocation and regional weightings come from its FT factsheet, and core
weights them by what I hold (savings and Premium Bonds count as cash), so the Hub can say how much is in shares,
bonds and cash, and where in the world the shares are.

**Premium Bonds.** NS&I's public prize checker is asked once each month's draw results are out, with only the holder
number, never a sign-in. A win shows on the Hub and raises a quiet notification.

None of it is exposed to Home Assistant's Claude or shown on the screensaver or the widget. `tests/test_investments.py` and
`tests/test_t212.py` run every safety rule against fakes.

</details>

<details>
<summary><b>Photos</b></summary>
<br>

There are about 18,000 photos in my OneDrive camera roll, and almost all of them are screenshots, receipts and
fifteen copies of the same sunset. `photos/` finds the few worth putting on a wall without downloading the library:

1. **List, don't download.** Microsoft Graph's delta query returns every photo's metadata (date, camera, size, lens)
   once, then only what changed. Screenshots, small images and anything without a camera are dropped here.
2. **Look at thumbnails.** A background job looks at 150 new candidates an hour: it fetches the ~800px thumbnail and
   runs face detection and recognition locally with OpenCV (YuNet and SFace). The thumbnail is thrown away; only the
   numbers are kept, in the central state, so the whole library gets looked at once, over a few days.
3. **Score.** Photos of me with other people come first, then other group photos, then everything else. A selfie
   only counts if someone's in it with me, and so does a single big face. Blurry, very dark and blown-out shots are out, and so is anything portrait.
4. **Pick.** About 40, at most two from any day, with a share from this month in past years, chosen at random by
   score so the set changes every few hours.

Only the photos in the current set are downloaded, at full resolution, and each new set avoids the one before.
They're converted from HEIC to JPEG with no location or camera data, and saved under random file names. Sign-in reuses an [rclone](https://rclone.org) remote with read-only scopes, so there's no Azure app to
register and it'll run the same on a Raspberry Pi.

```sh
rclone config                                   # add a OneDrive remote called "onedrive"
.venv/bin/python -m photos learn-me <photo>     # a photo of you, to recognise you
.venv/bin/python -m photos once                 # or let ./home run it, once a day at 05:00
```

</details>

<details>
<summary><b>The central state, background jobs and Claude's tools</b></summary>
<br>

`core/` is one local service that owns the shared state: SQLite behind a FastAPI app on `127.0.0.1:8790`, with
interactive docs at `/docs`. Services report what they know to it, and it mirrors what the screens need into Home
Assistant, retrying until it lands and re-sending after a restart. Portfolio writes are immutable snapshots; other
state is versioned documents; every change is in an audit log that never holds amounts. It backs itself up daily and
checks its own integrity.

Background jobs are a queue in the same database, worked by `python -m core.worker`: leases, heartbeats, retries with
backoff, cancelling, schedules. An `agent` job is a headless `claude -p` in its own folder that can read only what
the job names and write only in its folder, with no shell unless asked and never anything that could touch OneDrive.

```sh
bin/task run "Summarise the spreadsheets in this folder" --dir ~/Documents/Budget
bin/install-skill claude 'doc/*' 'portfolio/*' 'price/*'    # the home-state skill for Claude Code, with a scoped token
bin/install-mcp                                             # the same tools in Claude Desktop's chat
```

[docs/core.md](docs/core.md) has the design, the schema and the API; [docs/telemetry.md](docs/telemetry.md) the
logs and metrics.

</details>

<details>
<summary><b>iPhone widget and Shortcuts</b></summary>
<br>

`widget/home.js` is a [Scriptable](https://scriptable.app) widget, so there's nothing to build or sign, in small,
medium, large and lock screen sizes. The `widget` service writes a small JSON feed every 20 seconds to a file under
Home Assistant's `/local/` folder whose name is a random secret: the three lights, what's playing, the TV, home or
away and the weather, and nothing else. `tests/test_widget.py` checks nothing outside that list can get in.

Tapping a bulb toggles it through a Home Assistant webhook. The webhooks are one automation, built from the same
local key rather than stored in the repo: secret, LAN-only, POST-only, each doing exactly one thing. A leaked address
can flip a lamp from my home network and nothing more, and deleting `data/widget/key` revokes all of them. iOS opens
Scriptable for a moment on every tap, so `python -m widget shortcuts` also makes signed Shortcuts for the lamps,
which run from the Shortcuts widget, the lock screen or Control Center without opening anything.

```sh
.venv/bin/python -m widget install --copy   # fills in the private address and copies the script to the clipboard
.venv/bin/python -m widget shortcuts        # signed Shortcuts, to AirDrop to the phone
```

Run the script once inside Scriptable for a check of what works. `node tests/widget_smoke.js` runs it against a
strict stand-in for Scriptable's API in every size, which catches typos but isn't the same as a real phone.

</details>

<details>
<summary><b>Claude, the calendar, the TV remote and the health card</b></summary>
<br>

**Claude.** Home Assistant's MCP server (`/api/mcp`) gives Claude the usual Assist tools. `homeassistant/voice.json`
decides which entities it can see and what they're called ("TV lamp 1", "desk light", "I'm home", "lights out").

```sh
claude mcp add-json -s user home-assistant \
  '{"type":"http","url":"http://localhost:8123/api/mcp","headersHelper":"'"$PWD"'/bin/ha-mcp-headers"}'
```

**Calendar.** iCloud over CalDAV, added by `homeassistant.apply` once `ICLOUD_USERNAME` and `ICLOUD_APP_PASSWORD` (an
app-specific password) are in `.env`. Google Calendar (or any calendar with an iCal link) through its private
"Secret address in iCal format": copy it, then `bin/add-calendar Google`, which hands it from the clipboard straight to
Home Assistant's Remote calendar integration without printing it. Home Assistant only reads such a link once a day,
so the `calendar_refresh` automation reads it every 15 minutes. Every calendar shows together on the Hub and the TV.
Clicking an event shows its details, with a map link and a join button for video calls.

**TV remote.** The Hub's TV card has a D-pad, back and home, play/pause, mute, volume (hold to repeat), power and
buttons that open Netflix, YouTube, Spotify and the rest.

**Health card.** The supervisor publishes `sensor.system_health` every minute and whenever a service changes state.
The Hub combines it with how recently each feed refreshed and whether the bulbs, TV, weather and calendar are
reachable, and flags anything stale or down.

**Presence** (`python -m presence`, not running yet) would turn everything off when my phone has been off the Wi-Fi
for a while and the Mac is idle. It needs `PRESENCE_PHONE_MAC` in `.env`.

</details>

<details>
<summary><b>Home Assistant config</b></summary>
<br>

The parts of the config I care about are JSON in `homeassistant/`, pushed with `.venv/bin/python -m homeassistant.apply`.
I edit these rather than using the UI so the repo stays the source of truth.

| | |
| --- | --- |
| `helpers.json` | toggles, timers, sliders |
| `templates/` | daylight and desk lamp target sensors |
| `scripts/` | Welcome home, Party, Chill, Movie, Sleep (and its `sleep_lights`), All off, `music_command`, the sleep timer's start / cancel / extend, `spotify_queue` (Up next: add, jump, search) |
| `automations/` | TV lighting, desk lamp, manual hold, away, calendar refresh, the bedside box |
| `dashboards/home.json` | the standard Home Assistant dashboard (`/home-hub`) |
| `voice.json` | what Claude can see and control |

</details>

## Layout

```
home                ./home up | down | reload | status | logs
stack/              the supervisor behind ./home, and the health it reports
common/             what every service shares: the .env loader and the Home Assistant connection
music_sync/         audio capture, analysis, light show, now playing
announce/           the voice: speaks home_say events on the Mac, or on the TV (the server's Piper voice)
backlight/          the Bluetooth LED strip behind the cabinet
photos/             OneDrive photos: index, judge, pick, show
sleep/              the music sleep timer (Spotify on the TV, the room winding down, the TV's own timer)
spotify_queue/      Spotify's Up next for the Hub (the queue, jump, search and add), and what's playing when the Mac's away
hostwatch/          the Hub's Server card: this machine's live logs and vitals, sent only while someone's looking
readlater/          articles shared from the phone: fetched, kept as clean text and read aloud (Piper), for the TV and the Hub
media/              torrents (qBittorrent) into a library Jellyfin streams to the TV: python -m media setup
investments/        Hargreaves Lansdown, Trading 212, FT prices, fund exposure, Premium Bonds
core/               the central state: SQLite, the API, publishing to Home Assistant, the task worker and its jobs
jobs/               the sandbox background jobs run in (a small Python image)
skills/home-state/  the Claude Code skill other sessions use to read and write the state
home_mcp/           the same for Claude: stdio for Desktop (bin/install-mcp), HTTP on the server (--http, token per request)
server/             the always-on Linux box: setup, check-hardware, move-from-mac, use-server, systemd unit
telemetry/          OpenTelemetry setup shared by every service, and the Grafana dashboard
widget/             the iPhone widget, its feed, webhooks and Shortcuts
tv-app/             the Android TV app and screensaver, and the scripts that deploy them
homeassistant/      Home Assistant config as code, and apply.py
frontend/hub/       the Hub (demo.js is its demo mode), plus screenshot.py and readme_images.py
presence/           phone on the Wi-Fi -> home or away
esphome/            the bedside box: an ESP8266 with a dial for the lamps (ESPHome; Wi-Fi set from a phone, not stored here)
bin/                audiotee, ha, add-calendar, task, install-skill, install-mcp, check-commit, ha-mcp-headers
tests/              one suite per part: python -m tests.test_<part>
```

Every picture in this README comes from the Hub's demo mode (`?demo=1`, made-up data, nothing connected) and is
rebuilt with `.venv/bin/python frontend/readme_images.py`. The landscapes are from Wikimedia Commons, each credited on
screen under its own licence.

<p align="center"><sub>Built for one room. Public so others can borrow ideas; <a href="CLAUDE.md">CLAUDE.md</a> has the rules that keep anything personal out of it.</sub></p>
