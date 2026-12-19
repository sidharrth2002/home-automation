---
name: home-state
description: Read and update the user's home "core" state service (their central local database behind the Hub, TV and widget), and run background jobs on their always-on home server. Use when the user asks to update their portfolio or holdings (e.g. HSBC, savings, Premium Bonds), record finance notes, plans or to-dos for the home system, check what the Hub is showing, or otherwise read or write the home state; and when they want something run on their home server / PC / box in the background (a scraper, a long script, a batch job), or ask how such a job is doing. Not for controlling lights or the TV.
---

# Home state (core API)

The user's home system has a central state service ("core") on their machine: a SQLite database behind an HTTP API.
What you write there shows up on their Hub, TV screensaver and phone widget within a second or two.

Talk to it with the helper next to this file (Python 3, no dependencies):

```bash
python3 ~/.claude/skills/home-state/home_state.py me                 # who this token is, what it may write
python3 ~/.claude/skills/home-state/home_state.py get portfolio      # every source + the merged summary
python3 ~/.claude/skills/home-state/home_state.py get portfolio/hsbc
python3 ~/.claude/skills/home-state/home_state.py put portfolio/hsbc file.json   # or - for stdin
python3 ~/.claude/skills/home-state/home_state.py get state/finance/plan
python3 ~/.claude/skills/home-state/home_state.py patch state/finance/plan '{"next_review": "2027-01-17"}'
python3 ~/.claude/skills/home-state/home_state.py post torrents file.json   # POST (or - for stdin; no file: empty body)
python3 ~/.claude/skills/home-state/home_state.py get 'audit?entity=portfolio'   # quote paths with ? (zsh)
python3 ~/.claude/skills/home-state/home_state.py schema             # the full OpenAPI description
```

Paths are the API's, after `/v1/`. The token lives in `~/.config/home-core/token` (never print it or put it in
files you write). The token only writes what its scopes allow (`me` shows them); a 403 means out of scope, so tell
the user rather than working around it.

## Portfolio sources

Each source (`hsbc`, `nsandi`, ...) is one document holding its **full current state**. A PUT replaces it and keeps
the old one as a snapshot, so always send everything for that source, not just what changed: read it first, edit,
write it back.

```json
{"name": "HSBC", "kind": "manual", "as_of": "2026-11-21",
 "accounts": [
   {"name": "GIA", "type": "gia", "cash": 0,
    "holdings": [
      {"name": "Example Index Fund C Inc", "id": "gb00b0000000", "value": 1000.00, "units": 512.3},
      {"name": "Example Fund (buying)", "id": "gb00b0000001", "value": 500.00, "status": "pending", "settles": "2026-11-23"}]},
   {"name": "Regular Saver", "type": "savings", "cash": 1000.00, "interest_pct": 5.0, "matures": "2027-05-01"},
   {"name": "Current account", "type": "current", "cash": 900.00, "in_total": false}]}
```

- Money is GBP. `value` is what a holding is worth now; for a pending buy it's the amount being invested.
- Account `type`: isa, gia, sipp, pension, lisa, savings, premium_bonds, current, cash, other.
- Give a fund its ISIN as `id` and its `units`: core then revalues it daily from fund prices. Without units, the
  value stays what you wrote until you write again.
- `"in_total": false` keeps an account on record but out of the headline total (e.g. a current account).
- Extra fields are kept (e.g. `"notes"`), but put long-form notes in a document instead (below).
- HL (`hl`) and Trading 212 (`t212`) are fetched automatically; never write those.

## Documents

Free-form JSON documents in collections, e.g. `state/finance/plan`, `state/finance/todos`. PUT replaces, PATCH
merges top-level fields (null removes one); each write is a new version (`state/<c>/<k>/versions`). Send
`If-Match: <version>` (helper: `--if-match N`) when editing something you read, to avoid overwriting a newer edit.

## Premium Bonds

Premium Bonds go in `portfolio/nsandi` as an account named "Premium Bonds" with `"type": "premium_bonds"`. For the
prize checks, the user's NS&I holder number (theirs, from the NS&I app or a prize letter; not a bond number) goes in
`state/finance/premium_bonds_holder` as `{"holder": "..."}`: the home system then checks NS&I's public prize
checker straight away and after every monthly draw, and shows results on the Hub. Only store a number the user gave.

## Downloads (torrents on the home server)

`torrents` lists them (active first: name, state downloading/stalled/queued/paused/done/error, progress 0-1, size,
speed, eta_s, folder). To start one, POST `torrents` with `{"url": "<magnet link | https .torrent link |
archive:<id>>", "folder": "downloads"}` (or `movies`, `shows`): `home_state.py post torrents -` with the JSON on stdin.
`get 'torrents/archive?q=...'` searches the Internet Archive (public-domain films, software, books, audio); add a
result with its `link`. Pause, resume: POST `torrents/<hash>/pause|resume`; remove: DELETE `torrents/<hash>`
(`?files=true` also deletes what it downloaded: ask first). The phone is told when one finishes.
Only links the user gives, or Internet Archive items: never search torrent or piracy sites for them.

## Screensaver quotes

The quotes on the Hub's screensaver and the TV (screensaver and home page) are the household's own list, at
`quotes`: `{"quotes": [{"text": "...", "by": "..."}]}`. PUT replaces the whole list, so to add one: get, append, put.
Keep the user's wording exactly (typos are often the joke). `{"quotes": []}` brings back the built-in ones. They're
private (this repo is public): never copy them into code or commits.

## Before writing

Show the user what you're about to change (old vs new figures), then write, then confirm with a `get`. Every write
is recorded with this token's name in the audit log (`get 'audit?entity=portfolio'`).

## Background jobs on the home server

The user's always-on home server (a small Linux box) runs jobs for any Claude Code session: plain compute, no
Claude on it. A job is a Python script or a shell command; it runs in a throwaway Docker container that sees only its
own folder (no home data, secrets or code), with the internet, 1 GB of memory, 2 CPUs and 30 minutes by default
(`--memory` up to 4g, `--minutes` up to 180). Python 3.13 with requests, httpx, beautifulsoup4, lxml and pandas is
there already; `--package` adds more for that run. Jobs share the box with the home, so keep them modest.

```bash
H=~/.claude/skills/home-state/home_state.py
python3 $H job scrape.py --file urls.txt --package playwright --minutes 60 --title "Scrape prices"
python3 $H job --sh 'curl -sL https://example.org -o page.html && wc -c page.html'
python3 $H jobs                 # the latest jobs
python3 $H status 42            # progress, a taste of the output, and the result when done
python3 $H logs 42              # all it has printed so far
python3 $H fetch 42             # what it wrote, into ./job-42/ (or name files: fetch 42 out.csv)
python3 $H cancel 42
```

Write the script to save its results as files in its working directory (e.g. `results.csv`) and print progress as
it goes; `--file` sends inputs alongside (a few MB at most). Tell the user the job's id, check on it with `status`
rather than waiting in a loop, and `fetch` the results when it's done. Only fetch what's public or the user's own:
respect sites' terms and robots.txt, go gently on rate limits, and don't scrape behind logins without the user
saying so.

### Telling the user, and checking again and again

A job can push a notification to the user's iPhone: print a line `NOTIFY: <message>`. Use a key,
`NOTIFY[<key>]: <message>`, for anything a repeating job might find again: the same message under the same key isn't
sent again for 12 hours (a changed message is). At most three per run; silent overnight. Add `--every 30m --name <short-name>`
to `job` to run it on a schedule (`schedules` lists them, `unschedule <name>` stops one). Keep the interval polite
for the site (30 minutes or more for a shop), and stop the schedule once it has done its job.

```python
# ps5.py: python3 $H job ps5.py --every 30m --name ps5 --title "PS5 stock"
import requests
from bs4 import BeautifulSoup

page = requests.get("https://shop.example/ps5", headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
in_stock = "add to basket" in BeautifulSoup(page, "lxml").get_text(" ").lower()
print("in stock" if in_stock else "not yet")
if in_stock:
    print("NOTIFY[ps5]: PS5 is in stock at shop.example: https://shop.example/ps5")
```
