# Setup Guide

Step-by-step instructions to get the GitHub contributions dashboard running on
your PyPortal.

## 1. Install CircuitPython 10.2.1

This project targets **CircuitPython 10.2.1** on the PyPortal (SAMD51).

1. Download the PyPortal build of CircuitPython 10.2.1 from
   [circuitpython.org/board/pyportal](https://circuitpython.org/board/pyportal/).
2. Double-tap the **reset** button on the back of the PyPortal to enter the
   bootloader — a drive named `PORTALBOOT` appears.
3. Drag the `.uf2` file onto `PORTALBOOT`. The board reboots and a `CIRCUITPY`
   drive appears.

Verify the version by opening `boot_out.txt` on the `CIRCUITPY` drive; it should
read `Adafruit CircuitPython 10.2.1 ... Adafruit PyPortal with samd51j20`.

## 2. Copy the libraries

The libraries are bundled in this repo's `lib/` folder (already the correct
`.mpy` builds for CircuitPython 10.x). Copy the **contents** of `lib/` into
`CIRCUITPY/lib/` so you end up with:

```
CIRCUITPY/lib/
├── adafruit_esp32spi/
├── adafruit_bus_device/
├── adafruit_connection_manager.mpy
├── adafruit_requests.mpy
├── adafruit_display_text/
└── adafruit_touchscreen.mpy
```

No separate download is needed. (If you ever rebuild them, use the
[Adafruit CircuitPython Bundle](https://github.com/adafruit/Adafruit_CircuitPython_Bundle/releases)
for the **10.x** series.)

## 3. Copy the program

Copy `code.py` from this repo to the root of the `CIRCUITPY` drive.

## 4. Create a GitHub token

1. Go to [github.com/settings/tokens](https://github.com/settings/tokens) and
   choose **Generate new token (classic)**.
2. Give it a name like `pyportal`, pick an expiry, and tick the **`read:user`**
   scope. Add **`repo`** only if you want private repositories to show up in
   the details view's top-repos list.
3. Click **Generate token** and copy it — GitHub shows it **only once**.

## 5. Configure Wi-Fi and the token

Copy `settings.toml.example` to `settings.toml` on the `CIRCUITPY` drive and
edit it:

```toml
CIRCUITPY_WIFI_SSID = "your-network-name"
CIRCUITPY_WIFI_PASSWORD = "your-password"

GITHUB_TOKEN = "ghp_your-token"
GITHUB_ACCOUNTS = ""   # optional: up to three accounts, e.g. "donny, donny-fluxon, third-account"
```

Leave `GITHUB_ACCOUNTS` empty to show the token's owner alone. The first
account takes the top half of the screen; a second takes the bottom half, or
shares it with a third.

> `settings.toml` holds your Wi-Fi password **and** your GitHub token — it is
> **git-ignored** and must never be committed. Only `settings.toml.example`
> (with placeholders) belongs in the repo.

## 6. Set your preferences

Open `code.py` and edit the `CONFIG` block near the top:

- `UTC_OFFSET_HOURS` — your timezone offset from UTC (e.g. US Pacific winter
  = `-8`). It defines which date is "today", when the streak countdown ends,
  and when night blanking happens. See "When does a contribution day end?" in
  the README.
- `NIGHT_START` / `NIGHT_END` — hours (0–23, local time) to blank the screen.
- `WEEKS` — how much history the heatmap covers (up to 52). Fewer weeks means
  bigger cells.
- `FETCH_INTERVAL` — seconds between refreshes (default 5 minutes).

Save the file. CircuitPython auto-reloads and the dashboard starts running.
The first refresh takes a few seconds: it connects to Wi-Fi, asks GitHub who
owns the token, then loads the contribution data.

## Troubleshooting

- **Serial console** (to see logs and errors): connect at 115200 baud to the
  board's USB serial port. On Linux/macOS use `screen /dev/ttyACM0 115200` or
  the Mu editor; on Windows use the matching COM port.
- **`Missing GITHUB_TOKEN in settings.toml`** — `settings.toml` has no
  `GITHUB_TOKEN` entry (recheck step 5).
- **`Error: auth (401)`** on screen — the token is wrong, expired, or revoked.
- **`Error: forbidden (403)`** — the token lacks a needed scope, or you've hit
  GitHub's rate limit. The default refresh interval is far below the limit.
- **`Error: no GitHub user named ...`** — a login in `GITHUB_ACCOUNTS` doesn't
  exist (check for typos; the `@` is optional).
- **Another account shows far fewer contributions than its profile** — its
  private contributions are hidden from the token. That account must enable
  "Include private contributions on my profile" in its own settings.
- **`ImportError` on boot** — a library is missing; recheck step 2.
- **Wi-Fi never connects** — verify `settings.toml` values; watch the serial
  console for `Wi-Fi retry` messages.
- **`Expected 01 but got 00` / HTTPS failures** — the ESP32 firmware is too old
  for modern TLS. GitHub is HTTPS-only, so you **must** update it — see
  [FIRMWARE.md](FIRMWARE.md).
- **"Today" shows 0 even though you just pushed** — the board refreshes every
  minute while the countdown is showing, so give it a moment. If it stays at 0,
  check that the commit's author email is linked to your GitHub account and
  that it went to the default branch. Commits with a UTC timestamp (CI,
  containers) are credited by UTC — see "When does a contribution day end?"
  in the README.
- **Blank screen at night** — that's the scheduled night blanking. Adjust
  `NIGHT_START` / `NIGHT_END`, or set them equal to disable it.
