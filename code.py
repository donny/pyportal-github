# PyPortal GitHub Contributions Dashboard
# ----------------------------------------
# Shows GitHub contribution activity for one or two accounts on an Adafruit
# PyPortal, refreshed over Wi-Fi. Each account gets a band with contributions
# in the last year, today's count and current streak, and a contribution
# heatmap of the last few months. When you haven't contributed yet today and a
# streak is on the line, the band counts down the time left before the day
# ends. Tap the screen to swap the heatmaps for a breakdown by commits / pull
# requests / issues / reviews and the repositories you've committed to most.
# Read-only: it only ever runs GraphQL queries that read profiles.
#
# Wi-Fi credentials, the GitHub token and the account list live in
# settings.toml (see settings.toml.example). Everything you'd normally tweak
# is in the CONFIG block just below.

import gc
import time

import board
import displayio
import terminalio
from adafruit_display_text import label

import analogio
from digitalio import DigitalInOut

import adafruit_touchscreen
import adafruit_connection_manager
import adafruit_requests
from adafruit_esp32spi import adafruit_esp32spi

try:
    import bitmaptools  # fast rectangle fills for the heatmap (optional)
except ImportError:
    bitmaptools = None

try:
    from os import getenv
except ImportError:
    from os import environ

    def getenv(key, default=None):
        return environ.get(key, default)

# ============================ CONFIG ============================

# How often to refresh, in seconds. Contribution counts move slowly, and each
# refresh costs about 1 point per account of GitHub's 5000-points-per-hour
# GraphQL budget.
FETCH_INTERVAL = 300
# How often to refresh while a streak is at risk (no contribution yet today),
# so the countdown clears soon after you push something.
FETCH_INTERVAL_AT_RISK = 60

# Countdown color switches from amber to red with this many hours left.
COUNTDOWN_URGENT_HOURS = 2

# Weeks of history covered by the heatmap and the top-repos list. 38 weeks
# fills the screen width with 7-pixel cells; fewer weeks means bigger cells.
# GitHub allows at most 52.
WEEKS = 38

# How many repositories to list in the tap-to-show details view (2 fit).
MAX_REPOS = 2

# Which view to boot into: "activity" (heatmaps) or "details" (breakdown +
# top repos).
START_VIEW = "activity"

# --- Your timezone ---
# GitHub credits a commit to the calendar day in the commit's own timezone
# (and web actions to your browser's), so for someone who works from one
# machine the contribution day ends at *local* midnight. This offset defines
# which day is "today", when the streak countdown ends, and the night-blanking
# hours. Set it to the zone your machine commits in.
UTC_OFFSET_HOURS = -8  # e.g. US Pacific: PST = -8, PDT = -7

# --- Screen blanking / backlight (protects the LED backlight) ---
# Local hours (0-23) to fully blank the screen. Set both to the same value to
# disable blanking.
NIGHT_START = 23
NIGHT_END = 6

# Adaptive backlight from the onboard light sensor.
DIM_WITH_LIGHT = True    # scale brightness with ambient light
MIN_BRIGHTNESS = 0.25    # daytime brightness floor (0.0-1.0)

# --- Colors ---
BG = 0x000000
WHITE = 0xFFFFFF
GRAY = 0x8A8A8A
GREEN = 0x39D353  # GitHub's brightest contribution green
AMBER = 0xFFC400  # streak at risk
RED = 0xFF3B30    # streak at risk, not much time left
# Heatmap cell colors (GitHub dark theme): no contributions, then levels 1-4.
LEVEL_COLORS = (0x1F262E, 0x0E4429, 0x006D32, 0x26A641, 0x39D353)

# ===============================================================

API = "https://api.github.com/graphql"

TOKEN = getenv("GITHUB_TOKEN")
HEADERS = {
    "Authorization": "bearer " + (TOKEN or ""),
    "Accept": "application/json",
}

# Accounts to show, top band first: a comma-separated list in settings.toml.
# Empty means "the account that owns the token", filled in on the first
# refresh. The screen holds two bands.
MAX_ACCOUNTS = 2
ACCOUNTS = [a.strip().lstrip("@")
            for a in (getenv("GITHUB_ACCOUNTS") or "").split(",")
            if a.strip()][:MAX_ACCOUNTS]

# Cheap query used on the first refresh: tells us who owns the token (so no
# account needs configuring) and, like every response, carries a Date header
# that sets the clock.
Q_VIEWER = "{ viewer { login } }"

# Two slices of one account's contributions in one request: the trailing year
# for the headline numbers (what the profile page shows), and a shorter window
# for the heatmap and the top repositories.
Q_CONTRIB = """
query($login: String!, $from: DateTime!, $to: DateTime!, $repos: Int!) {
  user(login: $login) {
    year: contributionsCollection {
      contributionCalendar { totalContributions }
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalPullRequestReviewContributions
      restrictedContributionsCount
    }
    recent: contributionsCollection(from: $from, to: $to) {
      contributionCalendar { weeks { contributionDays { contributionCount } } }
      commitContributionsByRepository(maxRepositories: $repos) {
        repository { nameWithOwner }
        contributions { totalCount }
      }
    }
  }
}
"""

# ----------------------- formatting helpers -----------------------


def num(x):
    """Format an integer with thousands separators."""
    digits = str(int(x))
    out = ""
    while len(digits) > 3:
        out = "," + digits[-3:] + out
        digits = digits[:-3]
    return digits + out


def fit(text, max_chars):
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."


# --------------------------- hardware ---------------------------

display = board.DISPLAY
light_sensor = analogio.AnalogIn(board.LIGHT)

# Resistive touchscreen (whole display). Calibration is the standard PyPortal
# 320x240 profile from Adafruit's examples.
touchscreen = adafruit_touchscreen.Touchscreen(
    board.TOUCH_XL,
    board.TOUCH_XR,
    board.TOUCH_YD,
    board.TOUCH_YU,
    calibration=((5200, 59000), (5800, 57000)),
    size=(display.width, display.height),
)

esp = adafruit_esp32spi.ESP_SPIcontrol(
    board.SPI(),
    DigitalInOut(board.ESP_CS),
    DigitalInOut(board.ESP_BUSY),
    DigitalInOut(board.ESP_RESET),
)

pool = adafruit_connection_manager.get_radio_socketpool(esp)
ssl_context = adafruit_connection_manager.get_radio_ssl_context(esp)
requests = adafruit_requests.Session(pool, ssl_context)


def wifi_connect():
    ssid = getenv("CIRCUITPY_WIFI_SSID")
    password = getenv("CIRCUITPY_WIFI_PASSWORD")
    while not esp.is_connected:
        try:
            print("Connecting to Wi-Fi:", ssid)
            esp.connect_AP(ssid, password)
        except Exception as e:  # noqa: BLE001
            print("Wi-Fi retry:", e)
            time.sleep(2)
    print("Connected. IP:", esp.pretty_ip(esp.ip_address))


# ------------------------------ clock ------------------------------
# Wall-clock time comes from the "Date" header GitHub puts on every response,
# not the ESP32's SNTP: on this nina-fw build esp.get_time() raises "buffer
# size must match format", so it is unusable. We parse the header once per
# request and extrapolate with time.monotonic(), so the UI loop needs no radio.
# The clock is kept in UTC; local_now() shifts it by UTC_OFFSET_HOURS.
_clock_ref = None  # (utc_epoch_seconds, monotonic_at_capture)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _parse_http_date(s):
    """'Wed, 04 Nov 2026 02:56:49 GMT' -> UTC epoch seconds, or None."""
    try:
        p = s.split()
        hh, mm, ss = (int(v) for v in p[4].split(":"))
        t = time.struct_time((int(p[3]), _MONTHS.index(p[2]) + 1, int(p[1]),
                              hh, mm, ss, -1, -1, -1))
        return time.mktime(t)
    except Exception:  # noqa: BLE001
        return None


def set_clock(http_date):
    global _clock_ref
    epoch = _parse_http_date(http_date)
    if epoch is not None:
        _clock_ref = (epoch, time.monotonic())


def utc_now():
    """Current UTC epoch seconds extrapolated from the cached clock, or None."""
    if _clock_ref is None:
        return None
    return _clock_ref[0] + int(time.monotonic() - _clock_ref[1])


def local_now():
    """Current local epoch seconds (UTC shifted by UTC_OFFSET_HOURS), or None.
    Treating this as a UTC timestamp makes time.localtime() yield local
    wall-clock fields, which is all the day math below needs."""
    now = utc_now()
    if now is None:
        return None
    return now + int(UTC_OFFSET_HOURS * 3600)


def local_time():
    """Local (hour, minute), or None."""
    now = local_now()
    if now is None:
        return None
    t = time.localtime(now)
    return (t.tm_hour, t.tm_min)


def day_number(local):
    """Local day number since the epoch; changes at local midnight."""
    return local // 86400


def seconds_left_today(local):
    """Seconds until local midnight, when the contribution day ends."""
    return 86400 - local % 86400


def iso_utc(epoch):
    t = time.localtime(epoch)
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % (
        t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)


def window(local):
    """(from, to) ISO timestamps covering WEEKS calendar weeks ending today.

    The API labels each day by date and credits commits to the date in their
    own timezone, so we feed it *local* wall-clock values formatted as if they
    were UTC: the last day returned is then the local date, i.e. "today".
    (GitHub accepts a 'to' a few hours in the future for zones ahead of UTC.)
    Weeks start on Sunday, so 'from' is the Sunday that starts the oldest week
    and the current week is always the last column."""
    t = time.localtime(local)
    today0 = local - (t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec)
    sunday_based = (t.tm_wday + 1) % 7  # tm_wday: Monday=0 -> Sunday=0
    start = today0 - (sunday_based + (WEEKS - 1) * 7) * 86400
    return iso_utc(start), iso_utc(local)


# -------------------------- GitHub fetching --------------------------


def gql(query, variables=None):
    """POST a GraphQL query and return its "data", or raise on error."""
    resp = requests.post(API, json={"query": query, "variables": variables or {}},
                         headers=HEADERS)
    try:
        http_date = resp.headers.get("date")
        if http_date:
            set_clock(http_date)
        code = resp.status_code
        if code == 401:
            raise RuntimeError("auth (401) - check GITHUB_TOKEN")
        if code == 403:
            raise RuntimeError("forbidden (403) - token scope or rate limit")
        if code == 429:
            raise RuntimeError("rate limited (429)")
        if code != 200:
            raise RuntimeError("HTTP %d" % code)
        body = resp.json()
    finally:
        resp.close()
    errors = body.get("errors")
    if errors:
        raise RuntimeError("GraphQL: " + str(errors[0].get("message", "?")))
    return body["data"]


# ---------------------------- analysis ----------------------------


def level_thresholds(counts):
    """Quartiles of the non-zero day counts, like GitHub's own shading."""
    nz = sorted(c for c in counts if c > 0)
    if not nz:
        return (1, 2, 3)
    n = len(nz)
    return (nz[n // 4], nz[n // 2], nz[(3 * n) // 4])


def level(count, th):
    if count <= 0:
        return 0
    if count <= th[0]:
        return 1
    if count <= th[1]:
        return 2
    if count <= th[2]:
        return 3
    return 4


def current_streak(counts):
    """Consecutive days with a contribution, counted back from today.
    Returns (length, hit_window_start). A zero today doesn't break the streak:
    the day isn't over yet."""
    i = len(counts) - 1
    if i >= 0 and counts[i] == 0:
        i -= 1
    n = 0
    while i >= 0 and counts[i] > 0:
        n += 1
        i -= 1
    return n, i < 0


# ---------------------------- display ----------------------------


def make_label(text, x, y, color=WHITE, scale=1, right=False):
    lbl = label.Label(terminalio.FONT, text=text, color=color, scale=scale)
    # Anchor to a top corner so layout math is predictable.
    lbl.anchor_point = (1.0, 0.0) if right else (0.0, 0.0)
    lbl.anchored_position = (x, y)
    return lbl


def hline(y, color=GRAY):
    bmp = displayio.Bitmap(display.width - 16, 1, 1)
    pal = displayio.Palette(1)
    pal[0] = color
    return displayio.TileGrid(bmp, pixel_shader=pal, x=8, y=y)


# Geometry. The screen is split into two equal bands, one per account; inside
# a band everything is placed relative to its top edge.
BAND_H = display.height // 2
HEAD_Y = 4      # "@login" ... "1,006 LAST YEAR"
LINE_Y = 18     # "Today 26" / countdown ... "23-day streak" (scale 2)
SLOT_Y = 46     # heatmap, or the details view, lives here
HEAT_X = 8
HEAT_PITCH = (display.width - 2 * HEAT_X + 1) // WEEKS  # cell + 1px gap
HEAT_CELL = HEAT_PITCH - 1
HEAT_W = WEEKS * HEAT_PITCH - 1
HEAT_H = 7 * HEAT_PITCH - 1

BREAK_COLS = ("COMMITS", "PULL REQS", "ISSUES", "REVIEWS", "PRIVATE")
BREAK_COL_W = (display.width - 16) // len(BREAK_COLS)
REPO_ROW_H = 14
REPO_NAME_CHARS = (display.width - 16 - 8 * 6) // 6  # leave room for the count


class Band:
    """One account's slice of the screen: header, today/streak line, and a
    slot that shows either the heatmap or the details view."""

    def __init__(self, y0):
        self.y0 = y0
        self.login = None
        self.today = None      # today's count from the last refresh
        self.streak = 0
        self.streak_capped = False
        self._countdown = None  # last countdown text shown

        g = self.group = displayio.Group()

        # Header: account on the left, last-year total on the right.
        self.lbl_user = make_label("", 8, y0 + HEAD_Y, GREEN)
        caption = "LAST YEAR"
        g.append(make_label(caption, display.width - 8, y0 + HEAD_Y, GRAY, right=True))
        self.lbl_total = make_label("--", display.width - 8 - len(caption) * 6 - 6,
                                    y0 + HEAD_Y, WHITE, right=True)
        g.append(self.lbl_user)
        g.append(self.lbl_total)

        # Today's count (green when non-zero) or the countdown, and the streak.
        self.lbl_today = make_label("Today --", 8, y0 + LINE_Y, GRAY, scale=2)
        self.lbl_streak = make_label("", display.width - 8, y0 + LINE_Y, WHITE,
                                     scale=2, right=True)
        g.append(self.lbl_today)
        g.append(self.lbl_streak)

        # Activity view: one bitmap for the whole heatmap. Palette 0 is
        # transparent (the gaps and days that haven't happened yet), 1..5 are
        # LEVEL_COLORS.
        self.view_activity = displayio.Group()
        self.heat_bmp = displayio.Bitmap(HEAT_W, HEAT_H, len(LEVEL_COLORS) + 1)
        pal = displayio.Palette(len(LEVEL_COLORS) + 1)
        pal[0] = BG
        pal.make_transparent(0)
        for i, c in enumerate(LEVEL_COLORS):
            pal[i + 1] = c
        self.view_activity.append(displayio.TileGrid(
            self.heat_bmp, pixel_shader=pal, x=HEAT_X, y=y0 + SLOT_Y))

        # Details view: last-year breakdown by type, then top repositories.
        self.view_details = displayio.Group()
        self.break_vals = []
        for i, cap in enumerate(BREAK_COLS):
            x = 8 + i * BREAK_COL_W
            self.view_details.append(make_label(cap, x, y0 + SLOT_Y, GRAY))
            v = make_label("--", x, y0 + SLOT_Y + 12, WHITE)
            self.view_details.append(v)
            self.break_vals.append(v)
        self.repo_rows = []
        for i in range(MAX_REPOS):
            y = y0 + SLOT_Y + 30 + REPO_ROW_H * i
            name = make_label("", 8, y, WHITE)
            cnt = make_label("", display.width - 8, y, GREEN, right=True)
            self.view_details.append(name)
            self.view_details.append(cnt)
            self.repo_rows.append((name, cnt))

        self.views = {"activity": self.view_activity, "details": self.view_details}
        for v in self.views.values():
            v.hidden = True
            g.append(v)

    def set_login(self, login):
        self.login = login
        self.lbl_user.text = "@" + login

    def show_view(self, name):
        for key, group in self.views.items():
            group.hidden = key != name

    # --- rendering ---

    def render(self, user):
        year = user["year"]
        self.lbl_total.text = num(year["contributionCalendar"]["totalContributions"])
        values = (
            year["totalCommitContributions"],
            year["totalPullRequestContributions"],
            year["totalIssueContributions"],
            year["totalPullRequestReviewContributions"],
            year["restrictedContributionsCount"],
        )
        for lbl, v in zip(self.break_vals, values):
            lbl.text = num(v)
        print("[%s] year %s" % (self.login, year))

        recent = user["recent"]
        self._render_calendar(recent["contributionCalendar"]["weeks"])
        self._render_repos(recent["commitContributionsByRepository"])

    def _render_calendar(self, weeks):
        counts = []
        for week in weeks:
            for day in week["contributionDays"]:
                counts.append(day["contributionCount"])
        self.today = counts[-1] if counts else 0
        self.streak, self.streak_capped = current_streak(counts)
        th = level_thresholds(counts)
        print("[%s] %d days, today %d, streak %d%s, quartiles %s" % (
            self.login, len(counts), self.today, self.streak,
            "+" if self.streak_capped else "", th))
        self.update_streak_line()
        self._draw_heatmap(weeks, th)

    def _render_repos(self, by_repo):
        print("[%s] repos %s" % (self.login, [
            (r["repository"]["nameWithOwner"], r["contributions"]["totalCount"])
            for r in by_repo]))
        for i, (name, cnt) in enumerate(self.repo_rows):
            if i < len(by_repo):
                entry = by_repo[i]
                name.text = fit(entry["repository"]["nameWithOwner"], REPO_NAME_CHARS)
                cnt.text = num(entry["contributions"]["totalCount"])
            else:
                name.text = "" if i or by_repo else "No commits in this window"
                cnt.text = ""

    def _fill_cell(self, col, row, value):
        x = col * HEAT_PITCH
        y = row * HEAT_PITCH
        if bitmaptools:
            bitmaptools.fill_region(self.heat_bmp, x, y, x + HEAT_CELL, y + HEAT_CELL, value)
        else:
            for yy in range(y, y + HEAT_CELL):
                for xx in range(x, x + HEAT_CELL):
                    self.heat_bmp[xx, yy] = value

    def _draw_heatmap(self, weeks, th):
        display.auto_refresh = False
        try:
            self.heat_bmp.fill(0)
            # Right-align so the current week is always the last column, even
            # if GitHub returns fewer weeks than asked for.
            first_col = WEEKS - len(weeks)
            for wi, week in enumerate(weeks):
                col = first_col + wi
                if col < 0:
                    continue
                days = week["contributionDays"]
                # Days within a week are consecutive. Our window starts on a
                # Sunday, so row = weekday; only a partial first week (ending
                # on Saturday) needs shifting down.
                row0 = 7 - len(days) if (wi == 0 and len(weeks) > 1) else 0
                for di, day in enumerate(days):
                    self._fill_cell(col, row0 + di, level(day["contributionCount"], th) + 1)
        finally:
            display.auto_refresh = True

    # --- today / streak line, including the countdown ---

    def at_risk(self):
        """True when a streak is alive but today has no contribution yet."""
        return self.today == 0 and self.streak > 0

    def update_streak_line(self):
        """Repaint the Today/streak line. Called after each refresh and every
        few seconds in between so the countdown keeps ticking offline."""
        if self.today is None:
            return
        if self.at_risk():
            left = seconds_left_today(local_now())
            h, m = divmod(left // 60, 60)
            text = ("%dh%02dm left" % (h, m)) if h else ("%dm left" % m)
            if text != self._countdown:
                self.lbl_today.text = text
                self.lbl_today.color = (RED if left < COUNTDOWN_URGENT_HOURS * 3600
                                        else AMBER)
                self._countdown = text
        else:
            self._countdown = None
            self.lbl_today.text = "Today " + num(self.today)
            self.lbl_today.color = GREEN if self.today > 0 else GRAY

        if self.streak == 0:
            self.lbl_streak.text = "No streak"
            self.lbl_streak.color = GRAY
        else:
            self.lbl_streak.text = "%d%s-day streak" % (
                self.streak, "+" if self.streak_capped else "")
            self.lbl_streak.color = WHITE


root = displayio.Group()

# Solid black background.
_bg_bmp = displayio.Bitmap(display.width, display.height, 1)
_bg_pal = displayio.Palette(1)
_bg_pal[0] = BG
root.append(displayio.TileGrid(_bg_bmp, pixel_shader=_bg_pal))

bands = [Band(0), Band(BAND_H)]
divider = hline(BAND_H - 1)
root.append(divider)
for band in bands:
    root.append(band.group)

# Status line at the very bottom (inside the lower band's spare pixels).
lbl_status = make_label("Starting...", 8, display.height - 12, GRAY)
root.append(lbl_status)

display.root_group = root

current_view = START_VIEW if START_VIEW in bands[0].views else "activity"


def show_view(name):
    global current_view
    current_view = name
    for band in bands:
        band.show_view(name)
    print("[view]", name)


def apply_accounts():
    """Point the bands at ACCOUNTS; hide the lower band if there's only one."""
    for i, band in enumerate(bands):
        if i < len(ACCOUNTS):
            band.set_login(ACCOUNTS[i])
            band.group.hidden = False
        else:
            band.group.hidden = True
    divider.hidden = len(ACCOUNTS) < 2


show_view(current_view)
apply_accounts()
print("[layout] %d bands of %dpx, heatmap %dx%d, %d-week window, %s fill" % (
    len(bands), BAND_H, HEAT_W, HEAT_H, WEEKS,
    "bitmaptools" if bitmaptools else "per-pixel"))


def set_status(msg):
    lbl_status.text = msg
    print("[status]", msg)


def any_at_risk():
    return any(b.at_risk() for b in bands[:len(ACCOUNTS)])


# ------------------------ backlight / blanking ------------------------


def is_night(hour):
    if hour is None or NIGHT_START == NIGHT_END:
        return False
    if NIGHT_START < NIGHT_END:
        return NIGHT_START <= hour < NIGHT_END
    # Window wraps past midnight (e.g. 23 -> 6).
    return hour >= NIGHT_START or hour < NIGHT_END


def update_backlight():
    hm = local_time()
    hour = hm[0] if hm else None
    if is_night(hour):
        display.brightness = 0.0
        return
    if not DIM_WITH_LIGHT:
        display.brightness = 1.0
        return
    # Light sensor: ~0 (dark) to 65535 (bright). Scale into [MIN, 1.0].
    frac = light_sensor.value / 65535.0
    display.brightness = MIN_BRIGHTNESS + (1.0 - MIN_BRIGHTNESS) * min(frac, 1.0)


# ---------------------------- touch ----------------------------

_touch_down = False   # was the screen being touched on the previous poll?
_last_toggle = 0.0    # monotonic time of the last accepted tap


def handle_touch():
    """Switch views on a fresh screen tap (press edge, debounced)."""
    global _touch_down, _last_toggle
    touched = touchscreen.touch_point is not None
    if touched and not _touch_down:
        now = time.monotonic()
        if now - _last_toggle > 0.4:  # ignore contact bounce / double-fires
            show_view("details" if current_view == "activity" else "activity")
            _last_toggle = now
    _touch_down = touched


# ------------------------------ main ------------------------------

_fetch_day = None  # local day number the displayed data belongs to


def refresh():
    """Pull fresh data for every account and repaint."""
    global _fetch_day
    if _clock_ref is None or not ACCOUNTS:
        # First time through: set the clock from the response's Date header
        # and, with no accounts configured, show the token's owner.
        viewer = gql(Q_VIEWER)["viewer"]["login"]
        if not ACCOUNTS:
            ACCOUNTS.append(viewer)
            apply_accounts()
        gc.collect()

    now = local_now()
    start, end = window(now)
    for band in bands[:len(ACCOUNTS)]:
        data = gql(Q_CONTRIB, {"login": band.login, "from": start, "to": end,
                               "repos": MAX_REPOS})
        user = data["user"]
        if user is None:
            raise RuntimeError("no GitHub user named " + band.login)
        band.render(user)
        data = user = None
        gc.collect()
    print("[mem] free after refresh:", gc.mem_free())

    _fetch_day = day_number(now)
    t = time.localtime(now)
    hm = local_time()
    set_status("Updated %02d:%02d   %s %02d" % (hm[0], hm[1], _MONTHS[t.tm_mon - 1], t.tm_mday))


def main():
    if not TOKEN:
        set_status("Missing GITHUB_TOKEN in settings.toml")
        while True:
            update_backlight()
            time.sleep(5)

    set_status("Connecting Wi-Fi...")
    wifi_connect()

    next_fetch = 0.0
    next_tick = 0.0
    while True:
        now = time.monotonic()

        # A new day started since the last refresh: today's count and the
        # streak are stale, so fetch right away instead of waiting the interval.
        local = local_now()
        if local is not None and _fetch_day is not None and day_number(local) != _fetch_day:
            next_fetch = now

        if now >= next_fetch:
            try:
                if not esp.is_connected:
                    wifi_connect()
                set_status("Fetching...")
                refresh()
                interval = FETCH_INTERVAL_AT_RISK if any_at_risk() else FETCH_INTERVAL
            except Exception as e:  # noqa: BLE001
                set_status("Error: " + str(e))
                interval = 30  # back off briefly, then retry
                gc.collect()
            next_fetch = time.monotonic() + interval

        if now >= next_tick:
            update_backlight()
            for band in bands:
                band.update_streak_line()  # keeps the countdowns ticking
            next_tick = now + 2

        # Poll touch frequently so taps feel responsive.
        handle_touch()
        time.sleep(0.03)


main()
