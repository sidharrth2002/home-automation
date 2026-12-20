# The home server

The always-on half of the home, on a small Linux box (a mini PC on Debian 13; any Debian-based machine works, a
Raspberry Pi included): Home Assistant, core and its worker, the widget feed, photos, presence, investments, the
cabinet strip, the TV's Home button watchdog and telemetry run here, under systemd, so they come back by themselves
after a reboot or a power cut. The Mac runs only what needs a Mac (music sync hears its audio, announcements use its
voices) and talks to this server over the home network. From outside, the Hub is at a subdomain of your own domain
through a Cloudflare Tunnel: no ports opened on the router.

```
            internet ── Cloudflare ══ tunnel (outbound only) ══╗
                                                               ║
   phone / laptop ─── home Wi-Fi ───┬──────────────────────────╨───────┐
                                    │             the server             │
   Mac (when it's on):              │  Home Assistant, core, widget,     │
     music sync, announcements ─────┤  photos, presence, investments,    │
                                    │  strip (Bluetooth), Home button    │
   TV, bulbs, strip ────────────────┤  watchdog (adb), telemetry         │
                                    └────────────────────────────────────┘
```

The order matters: the box is tested before the home depends on it, and the Mac keeps running everything until the
very last step.

## 1. Before wiping anything (while it can still go back)

1. **First boot, as it came**: plug in a screen, keyboard and Ethernet, and let Windows start once. Power, fan and SSD
   work: nothing is dead on arrival.
2. **A Debian test stick, on the Mac.** Download the *live* image (debian.org → Live images → amd64 → the
   `-xfce.iso`), then:
   ```sh
   diskutil list                              # find the USB stick, e.g. /dev/disk4 (check the size!)
   diskutil unmountDisk /dev/diskN
   sudo dd if=~/Downloads/debian-live-13*-amd64-xfce.iso of=/dev/rdiskN bs=4m status=progress
   ```
   `dd` overwrites whatever disk it's given, so check the number twice.
3. **Boot the stick without installing**: power on and tap the boot-menu key (F7 on most of these boxes; else F11,
   F12 or Esc; Del opens the BIOS). In the live desktop: is there Wi-Fi, and a Bluetooth icon? In a terminal,
   `ls /sys/class/bluetooth` should list `hci0`. If Bluetooth is missing here, it's a firmware or hardware question
   to settle before wiping Windows (a ~£10 USB Bluetooth adapter is the fallback).
4. **In the BIOS** (Del at power-on): find *Restore on AC Power Loss* (or *AC Power Recovery*, *State after G3*) and
   set it to **Power On**, so the box starts by itself after a power cut. Leave Secure Boot as it is (Debian
   supports it).

## 2. Install Debian 13

1. Write the **netinst** image (debian.org → the amd64 `netinst` iso) to the stick the same way, and boot it.
2. In the installer (the plain *Install*, not graphical, is fine):
   - hostname: e.g. `homeserver`; domain: blank
   - **root password: leave it empty**, so your user gets `sudo`
   - your name, username and password
   - disk: *Guided – use entire disk* (this removes Windows), all files in one partition
   - software selection: untick the desktop environments; tick **SSH server** and **standard system utilities**
3. After the reboot, give it a **fixed address**: a DHCP reservation on the router for its Ethernet. The TV app and
   the phone widget use that IP.
4. From the Mac: `ssh-copy-id <user>@homeserver.local`, then `ssh <user>@homeserver.local`.

## 3. Set it up and test it (the Mac still runs the home)

On the server:

```sh
git clone https://github.com/sidharrth2002/home-automation.git && cd home-automation
server/setup                     # packages, firmware, Docker, .venv, security updates, systemd (it lists the data
                                 # still missing: that comes in step 4)
# log out and in again once (new groups: docker, bluetooth)
server/check-hardware --stress 60    # memory layout, disk health, network, Bluetooth, video, then an hour at full
                                     # load watching temperatures and checking the memory for errors
```

Anything marked *check* gets looked at before going further. One memory module means single channel: a matching
second one (DDR4 SO-DIMM, same speed) doubles memory speed, which matters for local AI.

## 4. Move the home onto it

On the Mac:

```sh
./home down                                       # Home Assistant stops here, so its database copies whole
server/move-from-mac <user>@homeserver.local      # copies .env, data/, HA's config, rclone, the adb key
```

On the server:

```sh
server/setup                                      # again: now it adds the server's .env keys and HA's proxy setting
server/check-hardware                             # now with .env: does Bluetooth see the strip?
./home up                                         # starts it all, and at every boot from now on
.venv/bin/python -m investments setup             # HL / Trading 212 details (the Mac's stay in its Keychain)
```

Back on the Mac:

```sh
server/use-server homeserver.local                # the Mac: music sync + announcements only, against the server
tv-app/deploy --no-open                           # the TV app, rebuilt for the server's address
.venv/bin/python -m widget install --copy         # the phone widget, pointed at the server (paste into Scriptable)
```

`server/use-server --undo` puts the Mac back to running everything (its data is still there).

## 5. From anywhere: home.<your domain>

A Cloudflare Tunnel needs the domain's DNS on Cloudflare (the free plan is enough). If the domain already serves a
website from elsewhere (e.g. Vercel), it keeps working as long as its records come across.

1. **Cloudflare account** → Add a domain → yours → Free. It scans the existing records: compare them with the
   current DNS (`dig +short A <domain>`, `dig +short CNAME www.<domain>`) and check any MX/TXT records for email
   came across. Records for a host like Vercel stay **DNS only** (grey cloud), as Vercel asks.
2. **At the registrar** (e.g. GoDaddy → the domain → Nameservers → *I'll use my own*) → the two Cloudflare gives
   you. It takes minutes to a few hours; the site stays up throughout.
3. **Cloudflare** → Zero Trust (Free plan) → Networks → Tunnels → Create (cloudflared) → name it `home` → Docker →
   copy the token (after `--token`). Then the tunnel → Add a route → **Published application**: subdomain (e.g.
   `home-server`), your domain, service URL **`http://homeassistant:8123`**. That one address works on both machines:
   on the Mac it's Home Assistant's container, on the server docker-compose.server.yml maps it to this machine.
4. **The token goes in `.env`** (the home-automation one: never a tracked file), without it showing on screen:
   `printf 'TUNNEL_TOKEN=%s\n' "$(pbpaste)" >> .env`, plus `COMPOSE_PROFILES=tunnel` and
   `PUBLIC_URL=https://<subdomain>.<your domain>`, then `./home up`. Home Assistant must trust the tunnel: its web
   settings live in `homeassistant/config/.storage/http` (a YAML `http:` section is ignored once it has migrated), and
   `server/setup` adds `use_x_forwarded_for` and the trusted proxies there (with Home Assistant stopped). Without it,
   every request through the tunnel gets **400**.
   The tunnel can start on the Mac first (it did, 2026-11-28) and simply move: `server/move-from-mac` copies `.env`
   with the token, and `server/use-server` stops it on the Mac.
5. **Lock it down**: Home Assistant is now on the internet, behind its own login. In your HA profile turn on
   **multi-factor authentication**. Optionally put **Cloudflare Access** (Zero Trust → Access → Applications) in
   front of the Hub's pages for a second sign-in, but leave `/api/webhook/*` and `/local/widget/*` outside it so the
   phone's shortcuts and widget keep working.
6. Add `PUBLIC_URL` to the Mac's `.env` too and run `widget install --copy` again: the widget then falls back to it
   when the phone is away from home.

Never commit the token, the server's address or anything from `.env`: the repo is public.

## 6. Claude and the home state (MCP)

The home-state MCP runs on the server next to the core (`home_mcp --http`, port 8792, supervised like the rest).
Every request must carry a core token (`Authorization: Bearer ...`); the core then applies that token's scopes, so a
token made with `python -m core token add <name> <scopes>` limits what that client can touch.

- **Claude Desktop (Mac)**: `server/use-server` already points its home-state tools at the server's core
  (`bin/install-mcp`); quit and reopen Desktop.
- **Claude Code (Mac)**: the home-state skill follows too (`~/.config/home-core/url`). For the MCP itself:
  `claude mcp add --transport http home-state http://<server IP>:8792/mcp --header "Authorization: Bearer $(cat ~/.config/home-core/token)"`
- **From anywhere**: add a second public hostname to the tunnel, `mcp.<your domain>` → `HTTP` → `localhost:8792`,
  and use `https://mcp.<your domain>/mcp` with the same header. Give each device its own token, so one can be
  revoked (`python -m core token revoke <name>`) without touching the others.
- claude.ai's custom connectors (and so the phone app) need OAuth sign-in, which this doesn't do yet: it's the next
  step if the phone should reach the home state.

## 7. Films and shows: torrents to the TV

qBittorrent downloads into a library that Jellyfin streams to the TV (docker-compose.yml, profile `media`). Both stay
on the home network: neither goes through the tunnel.

```sh
# .env: COMPOSE_PROFILES=tunnel,media   (and MEDIA_DIR=/srv/media for a bigger disk; default data/media)
./home up
.venv/bin/python -m media setup      # folders, passwords (data/secrets/), categories, Jellyfin's libraries
```

- Add a torrent or magnet link at `http://<server>:8090` (user `admin`, password in data/secrets/qbittorrent.json).
  Category `movies` lands in Movies, `shows` in Shows, none in downloads/. Seeding stops at a ratio of 1 or a day.
- On the TV: install **Jellyfin for Android TV** from Google Play; it finds the server by itself. Sign in with
  **Quick Connect** (approve the code at `http://<server>:8096`, signed in as the user in data/secrets/jellyfin.json).
  Its tile then shows on the TV app's Home.
- Video the TV can't play as it is gets converted on the Ryzen's graphics (VAAPI, `/dev/dri/renderD128`);
  `python -m media setup` turns that on, and has each library watch its folder so a download shows up at once.
- 256 GB fills quickly: a USB disk mounted at e.g. /srv/media, as MEDIA_DIR, before the first download.
- Torrenting shows this home's IP address to everyone in the swarm, unless qBittorrent goes through the VPN:

### qBittorrent through Proton VPN (docker-compose.vpn.yml)

Only qBittorrent uses the VPN; Home Assistant, the core, backups and the rest stay on the home connection. It shares
a gluetun container's network, so if the tunnel drops its downloads pause rather than leak. Proton forwards one port
for other peers to connect in on; the core keeps qBittorrent listening on it (and on the tunnel's interface only).

1. Proton VPN **Plus** (the free plan doesn't allow P2P). account.proton.me → VPN → WireGuard configuration: any
   name, platform GNU/Linux, **NAT-PMP (Port Forwarding)** on, any P2P server; create. Copy only the `PrivateKey`
   value (the key works for every server; the config file says it expires in a year: renew it there).
2. On the server, with the key on the clipboard of the Mac:
   `pbpaste | ssh <server> 'umask 077; cat > ~/home-automation/data/secrets/wireguard_private_key'`
3. `server/setup` (adds docker-compose.vpn.yml to COMPOSE_FILE and loads WireGuard at boot), then `./home up`.
   `docker logs gluetun` should end with a forwarded port; the Hub's Downloads tile then says "VPN: <country>"
   (amber "VPN reconnecting" while the tunnel is down, when downloads are held).

VPN_COUNTRIES in .env picks where the tunnel comes out (default Netherlands,Switzerland; Proton's P2P servers only).
If gluetun restarts, qBittorrent is left in its old network: server/selfcheck restarts qBittorrent after it.

### Away from home: Tailscale

The tunnel (section 5) only carries the Hub and Home Assistant. Everything else stays on the home network on purpose:
qBittorrent's page can add and delete files, and Cloudflare's terms don't allow streaming video through its free
plan. From away (another country, mobile data) the phone and Mac reach the rest through Tailscale, a private network
between your own devices; nothing is opened to the internet.

```sh
curl -fsSL https://tailscale.com/install.sh -o /tmp/ts.sh && sudo sh /tmp/ts.sh
printf 'net.ipv4.ip_forward=1\nnet.ipv6.conf.all.forwarding=1\n' | sudo tee /etc/sysctl.d/99-tailscale.conf
sudo sysctl -p /etc/sysctl.d/99-tailscale.conf   # NetworkManager handles the Wi-Fi's IPv6, so this doesn't break it
sudo tailscale up --accept-dns=false --advertise-exit-node --hostname=homeserver --operator=$USER
```

- `--accept-dns=false`: Tailscale leaves the server's DNS alone (Docker copies it into the containers; DNS trouble
  took Home Assistant offline for days in 2026-12).
- Open the sign-in link it prints, then in the admin console: Machines → homeserver → Edit route settings → Use as
  exit node. Install Tailscale on the phone and Mac with the same account.
- Then, from anywhere: `ssh <user>@homeserver`, qBittorrent `http://homeserver:8090`, Jellyfin
  `http://homeserver:8096`. Choosing homeserver as the exit node in the app makes the phone browse from home (UK
  apps, banks); leave it off otherwise, it's slower from far away.

### The server's files in Finder (Samba)

The media library (Movies, Shows, downloads) as a drive on the Mac: Finder → the server under Locations, or Go →
Connect to Server → `smb://homeserver` (on Tailscale from away; `smb://homeserver.local` at home). Only the home
network and Tailscale may connect (`hosts allow`); the password is in the Mac's Keychain. Everything else on the
server: Cyberduck (SFTP, `homeserver`, your SSH key).

```sh
sudo apt-get install -y samba
sudo install -m 644 server/smb.conf.example /etc/samba/smb.conf   # fill in the <...>s first
sudo systemctl disable --now samba-ad-dc nmbd; sudo systemctl enable --now smbd
sudo smbpasswd -a $USER
```

For the sidebar, an avahi service file (`/etc/avahi/services/smb.service`, type `_smb._tcp`, port 445).
If Finder says "connection failed": the Mac may be trying the server's IPv6 address, which this router doesn't pass
between Wi-Fi clients. In /etc/avahi/avahi-daemon.conf set `use-ipv6=no` and `publish-aaaa-on-ipv4=no`, restart
avahi-daemon, and wait a couple of minutes for the Mac to forget the old address.

## Day to day

| | |
|---|---|
| `./home status` / `up` / `down` / `reload` | same as on the Mac; on the server they drive systemd (`home-stack`) |
| `./home logs backlight` | a service's log |
| `journalctl -u home-stack -e` | the supervisor itself |
| `server/setup --check` | what's missing, without changing anything |
| `server/check-hardware` | the hardware, again (e.g. after adding memory) |
| `git pull && ./home reload` | ship a change to the server |

## Restoring from the backup

Every night at 03:30 the server backs up what can't be rebuilt (the core's database, Home Assistant's state and
config, the services' state and sign-ins, `.env`, the rclone settings) to Google Drive, encrypted: Google sees only
scrambled names in a `home-backups` folder. The last 14 nights are kept; the Hub's System health shows the last one.

- On the server, while it works: `.venv/bin/python -m backup list`, then
  `.venv/bin/python -m backup restore home-YYYY-MM-DD.tar.zst ~/restored` (never over the live files: it refuses),
  and copy back what's needed (stop the services first: `./home down`).
- On a new machine: the key is in the Mac's Keychain (service `home-backup`, account `rclone-crypt`: password and
  salt). Install rclone, `rclone config` a Google Drive remote `gdrive` (scope `drive.file`) and a crypt remote over
  `gdrive:home-backups` with that password and salt, then `rclone copy gbackup:home-YYYY-MM-DD.tar.zst .` and
  `tar --zstd -xf` it. The archive holds `.config/rclone/rclone.conf` too.


### "Nothing answers: not SSH, not the Hub, not the tunnel (530)", though it pings

It's frozen, not off the network: on 2026-12-05 memory ran out and it swapped for ~10 hours (the log says "Under
memory pressure, flushing caches" over and over) until it was switched off and on. Since then three layers stop that
(server/setup installs them): earlyoom stops the least needed big process first; `server/selfcheck` (every 2 min)
restarts Home Assistant after 6 silent minutes and the machine after 12; the motherboard's watchdog restarts it if
even that can't run. If it still happens: hold the power button 5 s, switch on again; then read what led up to it
with `journalctl -b -1 | tail -50`. Never `du` the whole of data/ on the server: the media library is in it.

Written after an evening of going in circles (2026-11-30), so the next time starts at the answer.

### "The lights work, but calendars / Spotify / weather in Home Assistant are unavailable"

Home Assistant can't reach the internet while the server can. Seen 2026-12-05 to -15: after a power cut it started
before Wi-Fi had an address and kept an empty DNS config (`docker exec homeassistant cat /etc/resolv.conf` shows
no `nameserver`): Docker's boot guard (server/setup) passed on the last session's DNS servers, which were wiped a
moment later. Now Docker waits for a name to actually resolve, `server/selfcheck` repairs an empty one within 2
minutes, and any integration stuck retrying for 30 minutes sends a notification to the phone. By hand: copy `/etc/resolv.conf` over the
file `docker inspect -f '{{.ResolvConfPath}}' homeassistant` names, then `docker restart homeassistant`. It also
restarts any container on Docker's own networks (Whisper, Piper, telemetry, qBittorrent) whose DNS fell back to
the host's loopback (its resolv.conf says "Used default nameservers", `ExtServers: [host(127.0.0.1) ...]`; dockerd
then logs "failed to query external DNS server" twice a second, as it did 2026-12-05 to -19). It also
puts the server's name back when avahi has renamed it `homeserver-2.local` after a Wi-Fi blip (the Mac's `bin/ha`
then says "nodename nor servname provided").

### "The Mac (or phone) can't reach the server, but the home works"

The giveaway: lights, scenes, the Hub through the public address and the alerts all work, because they're started
by the server itself; but `ssh`, `homeserver.local`, the TV app, the phone widget and `http://<server>:8123` from
another device fail. The server is fine; something between it and the other device isn't.

1. **Get in another way first** (it doesn't depend on the home Wi-Fi): SSH through the Cloudflare Tunnel.
   ```sh
   ssh -o ProxyCommand="cloudflared access ssh --hostname %h" <user>@<ssh hostname>
   ```
   One-time setup, in Cloudflare: the tunnel gets a published route `ssh.<domain>` → `ssh://localhost:22`, and Zero
   Trust → Access → Applications gets a self-hosted app on that hostname with an Allow policy for your email (one-time
   PIN). On the Mac: `brew install cloudflared`, `cloudflared access login https://ssh.<domain>` once.
   Without SSH, Home Assistant's websocket over the public address still works for reading state, and the Server
   card's stream (`hostwatch_watch`) shows the server's logs. Cloudflare's bot filter rejects scripts' plain HTTP
   (403); the websocket gets through.
2. **Did its address change?** Its Wi-Fi log, or the router's *Connected Devices* page, shows the address it has now.
   Everything else (the TV app, the widget, the Mac's `.env`) points at the reserved one. Fix: the router's
   **MAC-IP Bind** (Advanced Settings → Router → MAC-IP Bind on the ZTE hub; enable it, add the MAC and address, then
   *Restart Device*, which takes the house offline for ~3 minutes).
3. **Does the other device get an answer at all?** On the Mac, `arp -an | grep <server>`: `(incomplete)` means the
   server never answered "who has this address". From the server, `ip neigh show <mac's address>` after a ping:
   `FAILED` the same way round. If the router, bulbs and TV answer both of them, the router is keeping these two apart.
4. **Which band are they on?** On the server: `iw dev wlan0 link` (freq 24xx = 2.4 GHz, 5xxx = 5 GHz). On the Mac:
   `system_profiler SPAirPortDataType` (Channel). **This router keeps devices on its 5 GHz radio from seeing each
   other** (there's no setting for it; "AP isolation" under Wi-Fi Settings → Main SSID is off and isn't it) but
   bridges 5 GHz to 2.4 GHz fine. So the server stays on 2.4 GHz (`freq_list` below), and the Mac and phone reach it
   across bands, as they reach the bulbs.
5. **Is the Wi-Fi card dozing?** `iw dev wlan0 get power_save` must say `off`: with it on, the Realtek RTL8822CE
   misses broadcasts (those "who has" questions).

Both settings live in the `wlan0` stanza of `/etc/network/interfaces`, so they come back after every restart and
every reconnect:
```
	post-up /usr/sbin/iw dev wlan0 set power_save off
	post-up /usr/sbin/wpa_cli -i wlan0 set_network 0 freq_list "2412 2417 2422 2427 2432 2437 2442 2447 2452 2457 2462 2467 2472" >/dev/null && /usr/sbin/wpa_cli -i wlan0 reassociate >/dev/null
```
Try a Wi-Fi change live first with an automatic undo, so a mistake can't strand the server off the network:
`sudo systemd-run --on-active=180 --unit=wifi-rollback sh -c 'wpa_cli -i wlan0 set_network 0 freq_list "" && wpa_cli -i wlan0 reassociate'`,
then the change; if it's still reachable, `sudo systemctl stop wifi-rollback.timer`.

What didn't help, so you needn't: restarting the server (it came back on the same radio, with a new address);
turning the Mac's Wi-Fi off and on (it rejoined 5 GHz); static ARP entries on the Mac (the frames still didn't
arrive); router "AP isolation" (already off).

### Other things that look alike

- **"Now playing" stuck, the music card missing, no spoken "Welcome home":** those came from the Mac (music sync
  reads its Spotify app; announcements use its voices). Is the Mac's stack running (`./home status` there)?
- **The cabinet strip doesn't respond after a restart:** the backlight service releases a link BlueZ kept from the old
  process (`release_stale`); `bluetoothctl devices Connected` shows who holds it.
- **The phone shows an old Hub:** fixed for good (index.html is a loader); re-add it to the home screen once from
  `/local/hub/index.html?app` if it was added before 2026-11-30.
- **The TV app won't install, the Home button watchdog or the sleep timer's TV backup stopped:** the TV's debugging
  is off (`adb connect <tv>` says *Connection refused*). Android switches wireless debugging off whenever the TV's
  Wi-Fi drops (a router restart did it); turn it on again on the TV (Settings → System → Developer options →
  Wireless debugging, and USB debugging). The phone gets an alert when it's been off for 15 minutes.
- **Weather, calendars or Spotify stop updating, Jellyfin has no artwork, qBittorrent finds no peers, or the Server
  card fills with red `dockerd ... [resolver] failed to query external DNS server ... 127.0.0.1:53`:** containers that
  started before the server had its DNS servers can't look anything up. Check them all:
  `for c in $(docker ps --format '{{.Names}}'); do echo $c; docker exec $c getent hosts github.com; done`, and
  `docker restart <name>` the ones that fail. Docker now waits for DNS at boot (a systemd drop-in from server/setup),
  which should stop it happening.
- **A deploy didn't show up:** `homeassistant.apply` runs on the server (it writes Home Assistant's config there).
