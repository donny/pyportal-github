# PyPortal GitHub Contributions Dashboard

A self-contained desk dashboard for the **Adafruit PyPortal**, written in
CircuitPython. It shows **GitHub** contribution activity for up to three
accounts at a glance — contributions in the last year, today's count and
current streak, and a contribution heatmap per account — refreshed over
Wi-Fi. Tap the screen to switch to a breakdown by type and the repositories
each account commits to most.

It is **read-only**: the only thing it ever sends GitHub is a GraphQL query
that reads your profile's contribution counts.

## Features

- **One to three accounts** — the primary account takes the top half of the
  screen. A second account takes the bottom half; with a third, the two
  secondaries share the bottom half side by side. Each panel is
  self-contained: header, today/streak line, and heatmap. With a single
  account the bottom half is left blank.
- **Headline count** — contributions in the last year, the same number the
  GitHub profile shows.
- **Today and streak** — today's contribution count (green when you've shipped
  something) and your current streak in days. A zero so far today doesn't
  break the streak: the day isn't over yet.
- **Streak countdown** — when a streak is alive but you haven't contributed
  yet today, the "Today" slot turns into a countdown to midnight (amber, then
  red in the last two hours). It ticks every minute without touching the
  network, refreshes more often so it clears soon after you push, and fetches
  fresh data the moment a new day starts.
- **Contribution heatmap** — the last 38 weeks (configurable, up to 52) drawn
  in GitHub's dark-theme greens, shaded by quartile like the profile graph.
  The current week is always the right-most column.
- **Tap for details** — touch the screen and each heatmap gives way to a
  breakdown by type (commits, pull requests, issues, reviews, private) over
  the last year plus the two repositories with the most commits in the
  heatmap window; tap again to go back.
- **Adaptive backlight** driven by the onboard light sensor — dims in the dark
  to protect the LCD backlight and stay comfortable at night.
- **Scheduled night blanking** — the screen turns fully off during configurable
  quiet hours (default 23:00–06:00).
- **No image files needed** — the whole UI, heatmaps included, is drawn from
  the built-in font and one palette bitmap per panel.
- Runs standalone on any 5V USB power source; no computer required.

## Hardware

- [Adafruit PyPortal](https://www.adafruit.com/product/4116) (the regular
  PyPortal or PyPortal Titano/Pynt — anything with the ESP32 Wi-Fi
  co-processor and a display).
- A micro-USB cable and any 5V USB power source (wall adapter, battery, or computer).

No wiring or extra components required — display, resistive touchscreen, Wi-Fi
co-processor, and light sensor are all built into the PyPortal. See
[`docs/HARDWARE.md`](docs/HARDWARE.md).

## Software requirements

| Component | Version |
|-----------|---------|
| **CircuitPython** | **10.2.1** (SAMD51 build for `pyportal`) |
| ESP32 Wi-Fi firmware (nina-fw) | **1.7.1 or later** (developed on **3.3.0**) — **required**, see below |
| CircuitPython libraries | Adafruit bundle for CircuitPython **10.x** (see `lib/`) |

> **HTTPS is mandatory.** GitHub's API is served **only** over HTTPS — there
> is no plain-HTTP fallback. Older PyPortals shipped with ESP32 firmware (e.g.
> 1.2.2) whose TLS stack cannot complete a modern handshake and fails every
> request with `Expected 01 but got 00`. If that happens, update the ESP32
> firmware — see [`docs/FIRMWARE.md`](docs/FIRMWARE.md).

The required libraries are **committed in [`lib/`](lib/)** (the correct `.mpy`
builds for CircuitPython 10.x), so the project is self-contained — just copy the
whole folder to the board's `CIRCUITPY/lib/`. The set is:

- `adafruit_esp32spi` (Wi-Fi co-processor)
- `adafruit_bus_device` (SPI device wrapper — dependency of `adafruit_esp32spi`)
- `adafruit_connection_manager`, `adafruit_requests` (networking)
- `adafruit_display_text` (on-screen labels)
- `adafruit_touchscreen` (tap to switch views)

If you ever rebuild from scratch, take these from the
[Adafruit CircuitPython Bundle](https://github.com/adafruit/Adafruit_CircuitPython_Bundle/releases)
for the **10.x** series.

## Repository layout

```
pyportal-github/
├── code.py                 # the main program (runs on the PyPortal)
├── settings.toml.example   # template for Wi-Fi, GitHub token, account list
├── lib/                    # CircuitPython libraries (copy folder to the board)
└── docs/
    ├── SETUP.md            # step-by-step setup guide
    ├── HARDWARE.md         # onboard hardware notes
    └── FIRMWARE.md         # how to update the ESP32 Wi-Fi firmware
```

## Quick start

1. Install **CircuitPython 10.2.1** on the PyPortal.
2. Copy the libraries listed above into `CIRCUITPY/lib/`.
3. Copy `code.py` to the board.
4. Copy `settings.toml.example` to `settings.toml` and fill in your Wi-Fi
   credentials, a GitHub personal access token, and (optionally) the one to
   three accounts to show.
5. Adjust the `CONFIG` block at the top of `code.py` (timezone, night hours,
   heatmap weeks) and save. The board reloads and starts automatically.

Full details in **[`docs/SETUP.md`](docs/SETUP.md)**.

## Getting a GitHub token

1. Go to [github.com/settings/tokens](https://github.com/settings/tokens) and
   choose **Generate new token (classic)**.
2. Tick the **`read:user`** scope. That is enough for your contribution
   calendar. Add **`repo`** only if you want private repositories to appear in
   the top-repos list.
3. Copy the token into `settings.toml` as `GITHUB_TOKEN`. GitHub shows it
   **only once**.

By default the dashboard shows the account that owns the token. To show up
to three specific accounts, list them in `settings.toml`, primary first:

```toml
GITHUB_ACCOUNTS = "donny, donny-fluxon, third-account"
```

The first account takes the top half. Any public account can be listed; another
account's *private* contributions only show up if that profile has
**"Include private contributions on my profile"** enabled in its settings,
because the token can't see another user's private repositories.

## Configuration

All the knobs live in a clearly-marked `CONFIG` block at the top of `code.py`:

| Constant | Default | Meaning |
|----------|---------|---------|
| `FETCH_INTERVAL` | `300` | Seconds between refreshes |
| `FETCH_INTERVAL_AT_RISK` | `60` | Seconds between refreshes while the countdown is showing |
| `COUNTDOWN_URGENT_HOURS` | `2` | Countdown turns red with this many hours left |
| `WEEKS` | `38` | Weeks of history in the heatmap and top-repos list (max 52) |
| `COMPACT_WEEKS` | `24` | Weeks drawn in the two small heatmaps when three accounts are shown |
| `MAX_REPOS` | `2` | Repositories listed per account in the details view (2 fit) |
| `START_VIEW` | `"activity"` | View shown at boot: `"activity"` (heatmaps) or `"details"` |
| `UTC_OFFSET_HOURS` | `-8` | Your timezone offset: defines "today", the countdown, and night blanking |
| `NIGHT_START` / `NIGHT_END` | `23` / `6` | Screen-blank window (local time) |
| `MIN_BRIGHTNESS` | `0.25` | Daytime brightness floor |
| `DIM_WITH_LIGHT` | `True` | Scale brightness with ambient light |
| `LEVEL_COLORS` | GitHub greens | Heatmap colors: no activity, then levels 1–4 |

The heatmap cell size follows `WEEKS`: 38 weeks gives 7-pixel cells, 52 weeks
gives 4-pixel cells, 26 weeks gives 10-pixel cells.

## When does a contribution day end?

GitHub's docs say contributions are "timestamped according to UTC", but what
the API actually does is more useful: a **commit is credited to the calendar
date in its own timestamp's timezone**, and web actions (issues, pull
requests) to the date in your browser's timezone. Verified against this
account: commits authored at 4–6 pm Pacific (`-08:00`), which is already the
next day in UTC, all landed on the *local* date.

So if you commit from one machine in one timezone, **your contribution day
ends at local midnight**, and that's what the dashboard assumes:
`UTC_OFFSET_HOURS` defines which date is "today", when the countdown hits
zero, and when the board fetches fresh data for the new day. The header shows
that date (e.g. `Nov 03`).

Two caveats:

- Commits with a **UTC** author timestamp — from CI, a container, a server,
  or a machine whose clock is set to UTC — are credited by UTC, so after
  4 pm Pacific they count for *tomorrow*. If that's your situation, set
  `UTC_OFFSET_HOURS = 0` and the board will count down to midnight UTC instead.
- The public profile graph can differ from the API by a contribution or two
  around midnight; the board shows what the API reports.

## Security notes

- The program only ever issues GraphQL **read** queries against
  `https://api.github.com/graphql`. It never writes anything.
- Your token lives in `settings.toml`, which is git-ignored and should
  **never** be committed. A token with only `read:user` can't do much harm,
  but treat it like a password anyway, and don't give the display gadget more
  scopes than it needs.

## Views

Each panel always shows its header (account and last-year total) and its
today/streak line. **Tap anywhere on the screen** to toggle what the rest of
the panel shows:

- **Activity** (default): the contribution heatmap.
- **Details**: the last year's contributions by type (commits, pull requests,
  issues, reviews, private) and the repositories with the most commits in the
  heatmap window.

With three accounts, the two secondary panels are half the width: the streak
and last-year total move to their own line, the heatmap shows the last
`COMPACT_WEEKS` weeks, and the details view abbreviates the types (`COMM`,
`PRS`, `ISS`, `REV`, `PRIV`) and drops the owner from repository names. Streaks
are still counted over the full `WEEKS` window.

Set `START_VIEW = "details"` in `code.py` to boot into the details view.

## Credits & license

- Project code: MIT License — see [`LICENSE`](LICENSE).
- Bundled Adafruit libraries in `lib/` are © Adafruit Industries and
  contributors, distributed under the MIT License.
- Contribution data from the [GitHub GraphQL API](https://docs.github.com/en/graphql).
  Not affiliated with or endorsed by GitHub.
- Built for the [Adafruit PyPortal](https://learn.adafruit.com/adafruit-pyportal).
- Sibling projects: [pyportal-alpaca](https://github.com/donny/pyportal-alpaca)
  and [pyportal-weather-station](https://github.com/donny/pyportal-weather-station).
