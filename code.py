# PyPortal GitHub Contributions Dashboard
# ----------------------------------------
# Shows GitHub contribution activity for up to three accounts on an Adafruit
# PyPortal, refreshed over Wi-Fi. Each account gets a panel with contributions
# in the last year, today's count and current streak, and a contribution
# heatmap of the last few months: the primary account across the top, the
# others below it (two secondaries share the bottom half). When you haven't contributed yet today and a
# streak is on the line, the panel counts down the time left before the day
# ends. Tap the screen to swap the heatmaps for a breakdown by commits / pull
# requests / issues / reviews and the repositories you've committed to most.
# Read-only: it only ever runs GraphQL queries that read profiles.
#
# Wi-Fi credentials, the GitHub token and the account list live in
# settings.toml (see settings.toml.example). Everything you'd normally tweak
# is in the CONFIG block just below.

import array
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

# Weeks drawn in the small heatmaps when two secondary accounts share the
# bottom half. Only affects drawing: streaks and top repos still use WEEKS.
COMPACT_WEEKS = 24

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

# Accounts to show, primary first: a comma-separated list in settings.toml.
# Empty means "the account that owns the token", filled in on the first
# refresh.
MAX_ACCOUNTS = 3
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


def short_num(x):
    """Format an integer in at most 4 characters (up to 999,999)."""
    x = int(x)
    if x < 10000:
        return str(x)
    return "%dk" % (x // 1000)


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
        # The session holds on to its last response and the response to its
        # parsed JSON; unhook it or the whole tree outlives the caller's use.
        resp._cached = None
    errors = body.get("errors")
    if errors:
        raise RuntimeError("GraphQL: " + str(errors[0].get("message", "?")))
    return body["data"]


# ---------------------------- analysis ----------------------------


# Day counts of the account being rendered, oldest first, and a scratch copy
# for sorting. Allocated once and reused: growing lists while a response is in
# memory fails with three accounts, because the heap is too fragmented to find
# even a 1 KB hole. One spare week in case GitHub returns an extra partial one.
MAX_DAYS = (WEEKS + 1) * 7
_counts = array.array("H", [0] * MAX_DAYS)
_sorted = [0] * MAX_DAYS


def unpack_calendar(weeks):
    """Copy the API's weeks into _counts. Returns (days, row0): row0 is the
    weekday row of the first day. Weeks start on Sunday, so it is 0 unless the
    first week is a partial one (ending on Saturday)."""
    n = 0
    for week in weeks:
        for day in week["contributionDays"]:
            if n < MAX_DAYS:
                _counts[n] = min(day["contributionCount"], 65535)
                n += 1
    row0 = 7 - len(weeks[0]["contributionDays"]) if len(weeks) > 1 else 0
    return n, row0


def level_thresholds(n):
    """Quartiles of the non-zero day counts, like GitHub's own shading."""
    for i in range(MAX_DAYS):
        _sorted[i] = _counts[i] if i < n else 0
    _sorted.sort()  # in place; zeros come first
    z = 0
    while z < MAX_DAYS and _sorted[z] == 0:
        z += 1
    nz = MAX_DAYS - z
    if not nz:
        return (1, 2, 3)
    return (_sorted[z + nz // 4], _sorted[z + nz // 2], _sorted[z + (3 * nz) // 4])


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


def current_streak(n):
    """Consecutive days with a contribution, counted back from today.
    Returns (length, hit_window_start). A zero today doesn't break the streak:
    the day isn't over yet."""
    i = n - 1
    if i >= 0 and _counts[i] == 0:
        i -= 1
    streak = 0
    while i >= 0 and _counts[i] > 0:
        streak += 1
        i -= 1
    return streak, i < 0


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


def vline(x, y, height, color=GRAY):
    bmp = displayio.Bitmap(1, height, 1)
    pal = displayio.Palette(1)
    pal[0] = color
    return displayio.TileGrid(bmp, pixel_shader=pal, x=x, y=y)


# Geometry. The screen is split into two equal rows. The primary account takes
# the top one; the bottom one holds one full-width secondary or two compact
# ones side by side. Inside a panel everything is relative to its top-left.
ROW_H = display.height // 2
HALF_W = display.width // 2
MARGIN = 8
CHAR_W = 6      # terminalio.FONT glyph width at scale 1
HEAD_Y = 4      # "@login" ... "1,006 LAST YEAR" (compact: just "@login")
LINE_Y = 18     # "Today 26" / countdown ... "23-day streak" (scale 2)
SLOT_Y = 46     # heatmap, or the details view, lives here
STATUS_Y = display.height - 12

# Compact panels are too narrow for the streak and the total to share the
# lines above, so those get a row of their own and the slot moves down.
COMPACT_LINE2_Y = 44   # "23-day streak" ... "1,006 YR" (scale 1)
COMPACT_SLOT_Y = 59

BREAK_COLS = ("COMMITS", "PULL REQS", "ISSUES", "REVIEWS", "PRIVATE")
COMPACT_BREAK_COLS = ("COMM", "PRS", "ISS", "REV", "PRIV")


class Panel:
    """One account's slice of the screen: header, today/streak line, and a
    slot that shows either the heatmap or the details view. Full-width by
    default; compact panels are half the width."""

    def __init__(self, x0, y0, compact=False):
        self.compact = compact
        self.login = None
        self.today = None      # today's count from the last refresh
        self.streak = 0
        self.streak_capped = False
        self._countdown = None  # last countdown text shown

        left = x0 + MARGIN
        right = x0 + (HALF_W if compact else display.width) - MARGIN
        inner_w = right - left
        slot_y = y0 + (COMPACT_SLOT_Y if compact else SLOT_Y)

        g = self.group = displayio.Group()

        # Account on the left; last-year total on the right (compact: below).
        caption = "YR" if compact else "LAST YEAR"
        total_y = y0 + (COMPACT_LINE2_Y if compact else HEAD_Y)
        total_right = right - (len(caption) + 1) * CHAR_W
        self.lbl_user = make_label("", left, y0 + HEAD_Y, GREEN)
        g.append(self.lbl_user)
        g.append(make_label(caption, right, total_y, GRAY, right=True))
        self.lbl_total = make_label("--", total_right, total_y, WHITE, right=True)
        g.append(self.lbl_total)
        # Full-width headers leave room for a total like "12,345 ".
        head_w = inner_w if compact else total_right - left - 7 * CHAR_W
        self.user_chars = head_w // CHAR_W

        # Today's count (green when non-zero) or the countdown, and the streak.
        self.lbl_today = make_label("Today --", left, y0 + LINE_Y, GRAY, scale=2)
        if compact:
            self.lbl_streak = make_label("", left, y0 + COMPACT_LINE2_Y, WHITE)
        else:
            self.lbl_streak = make_label("", right, y0 + LINE_Y, WHITE,
                                         scale=2, right=True)
        g.append(self.lbl_today)
        g.append(self.lbl_streak)

        # Activity view: one bitmap for the whole heatmap. Palette 0 is
        # transparent (the gaps and days that haven't happened yet), 1..5 are
        # LEVEL_COLORS.
        self.weeks = min(WEEKS, COMPACT_WEEKS) if compact else WEEKS
        self.pitch = (inner_w + 1) // self.weeks  # cell + 1px gap
        if compact:
            # Few weeks would mean cells too tall for the space above the
            # status line; cap them.
            self.pitch = min(self.pitch, (STATUS_Y - slot_y + 1) // 7)
        self.cell = self.pitch - 1
        self.view_activity = displayio.Group()
        self.heat_bmp = displayio.Bitmap(self.weeks * self.pitch - 1,
                                         7 * self.pitch - 1, len(LEVEL_COLORS) + 1)
        pal = displayio.Palette(len(LEVEL_COLORS) + 1)
        pal[0] = BG
        pal.make_transparent(0)
        for i, c in enumerate(LEVEL_COLORS):
            pal[i + 1] = c
        self.view_activity.append(displayio.TileGrid(
            self.heat_bmp, pixel_shader=pal, x=left, y=slot_y))

        # Details view: last-year breakdown by type, then top repositories.
        self.view_details = displayio.Group()
        self.break_vals = []
        cols = COMPACT_BREAK_COLS if compact else BREAK_COLS
        for i, cap in enumerate(cols):
            x = left + i * (inner_w // len(cols))
            self.view_details.append(make_label(cap, x, slot_y, GRAY))
            v = make_label("--", x, slot_y + 12, WHITE)
            self.view_details.append(v)
            self.break_vals.append(v)
        # Leave room for the commit count on the right.
        self.repo_chars = inner_w // CHAR_W - (6 if compact else 8)
        repo_y, repo_row_h = (27, 12) if compact else (30, 14)
        self.repo_rows = []
        for i in range(MAX_REPOS):
            y = slot_y + repo_y + repo_row_h * i
            name = make_label("", left, y, WHITE)
            cnt = make_label("", right, y, GREEN, right=True)
            self.view_details.append(name)
            self.view_details.append(cnt)
            self.repo_rows.append((name, cnt))

        self.views = {"activity": self.view_activity, "details": self.view_details}
        for v in self.views.values():
            v.hidden = True
            g.append(v)

    def set_login(self, login):
        self.login = login
        self.lbl_user.text = fit("@" + login, self.user_chars)

    def show_view(self, name):
        for key, group in self.views.items():
            group.hidden = key != name

    # --- rendering ---

    def render(self, total, breakdown, repos, days, row0):
        """Repaint everything from the unpacked values and _counts."""
        self.lbl_total.text = num(total)
        for lbl, v in zip(self.break_vals, breakdown):
            lbl.text = short_num(v) if self.compact else num(v)
        print("[%s] year %d, breakdown %s" % (self.login, total, breakdown))
        self._render_repos(repos)

        self.today = _counts[days - 1] if days else 0
        self.streak, self.streak_capped = current_streak(days)
        th = level_thresholds(days)
        print("[%s] %d days, today %d, streak %d%s, quartiles %s" % (
            self.login, days, self.today, self.streak,
            "+" if self.streak_capped else "", th))
        self.update_streak_line()
        self._draw_heatmap(days, row0, th)

    def _render_repos(self, repos):
        print("[%s] repos %s" % (self.login, repos))
        for i, (name, cnt) in enumerate(self.repo_rows):
            if i < len(repos):
                repo, commits = repos[i]
                if self.compact:
                    repo = repo.split("/")[-1]  # no room for the owner
                name.text = fit(repo, self.repo_chars)
                cnt.text = num(commits)
            else:
                name.text = "" if i or repos else (
                    "No recent commits" if self.compact else "No commits in this window")
                cnt.text = ""

    def _fill_cell(self, col, row, value):
        x = col * self.pitch
        y = row * self.pitch
        if bitmaptools:
            bitmaptools.fill_region(self.heat_bmp, x, y, x + self.cell, y + self.cell, value)
        else:
            for yy in range(y, y + self.cell):
                for xx in range(x, x + self.cell):
                    self.heat_bmp[xx, yy] = value

    def _draw_heatmap(self, days, row0, th):
        display.auto_refresh = False
        try:
            self.heat_bmp.fill(0)
            # Right-align so the current week is always the last column, even
            # if GitHub returns fewer weeks than asked for. Compact panels
            # draw only the newest weeks; older ones get a negative column.
            first_col = self.weeks - (row0 + days + 6) // 7
            for i in range(days):
                col, row = divmod(row0 + i, 7)
                col += first_col
                if col >= 0:
                    self._fill_cell(col, row, level(_counts[i], th) + 1)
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

# One panel per account. With no accounts configured there is still one, for
# the token's owner, named on the first refresh.
if len(ACCOUNTS) >= 3:
    panels = [Panel(0, 0), Panel(0, ROW_H, compact=True),
              Panel(HALF_W, ROW_H, compact=True)]
    root.append(vline(HALF_W - 1, ROW_H, STATUS_Y - ROW_H - 2))
elif len(ACCOUNTS) == 2:
    panels = [Panel(0, 0), Panel(0, ROW_H)]
else:
    panels = [Panel(0, 0)]
if len(panels) > 1:
    root.append(hline(ROW_H - 1))
for panel in panels:
    root.append(panel.group)

# Status line at the very bottom (below the lower panels).
lbl_status = make_label("Starting...", MARGIN, STATUS_Y, GRAY)
root.append(lbl_status)

display.root_group = root

current_view = START_VIEW if START_VIEW in panels[0].views else "activity"


def show_view(name):
    global current_view
    current_view = name
    for panel in panels:
        panel.show_view(name)
    print("[view]", name)


def apply_accounts():
    """Put each account's name on its panel."""
    for panel, login in zip(panels, ACCOUNTS):
        panel.set_login(login)


show_view(current_view)
apply_accounts()
for panel in panels:
    print("[layout] %s: heatmap %dx%d, %d weeks, %dpx cells" % (
        "compact" if panel.compact else "full", panel.heat_bmp.width,
        panel.heat_bmp.height, panel.weeks, panel.cell))
print("[layout] %d-week window, %s fill" % (
    WEEKS, "bitmaptools" if bitmaptools else "per-pixel"))


def set_status(msg):
    lbl_status.text = msg
    print("[status]", msg)


def any_at_risk():
    return any(p.at_risk() for p in panels)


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

_fetch_day = None  # local day number of the last refresh attempt


def fetch_account(login, start, end):
    """Query one account. Day counts go to _counts; returns the rest as
    (total, breakdown, repos, days, row0), Panel.render()'s arguments."""
    user = gql(Q_CONTRIB, {"login": login, "from": start, "to": end,
                           "repos": MAX_REPOS})["user"]
    if user is None:
        raise RuntimeError("no GitHub user named " + login)
    year = user["year"]
    breakdown = (
        year["totalCommitContributions"],
        year["totalPullRequestContributions"],
        year["totalIssueContributions"],
        year["totalPullRequestReviewContributions"],
        year["restrictedContributionsCount"],
    )
    recent = user["recent"]
    repos = [(r["repository"]["nameWithOwner"], r["contributions"]["totalCount"])
             for r in recent["commitContributionsByRepository"]]
    days, row0 = unpack_calendar(recent["contributionCalendar"]["weeks"])
    return (year["contributionCalendar"]["totalContributions"], breakdown,
            repos, days, row0)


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
    _fetch_day = day_number(now)
    start, end = window(now)
    for panel in panels:
        # Unpack first, then drop the response before touching the display:
        # labels allocated around a live JSON tree fragment the heap.
        unpacked = fetch_account(panel.login, start, end)
        gc.collect()
        panel.render(*unpacked)
        gc.collect()
    print("[mem] free after refresh:", gc.mem_free())

    t = time.localtime(now)
    hm = local_time()
    set_status("Updated %02d:%02d   %s %02d" % (hm[0], hm[1], _MONTHS[t.tm_mon - 1], t.tm_mday))


def main():
    global _fetch_day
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
            # Recorded up front so a failed first fetch of the day waits out
            # the back-off below instead of retrying on every pass.
            if local is not None:
                _fetch_day = day_number(local)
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
            for panel in panels:
                panel.update_streak_line()  # keeps the countdowns ticking
            next_tick = now + 2

        # Poll touch frequently so taps feel responsive.
        handle_touch()
        time.sleep(0.03)


main()
