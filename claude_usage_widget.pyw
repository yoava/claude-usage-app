#!/usr/bin/env python3
"""Claude Usage Widget.

A small, always-on-top Windows widget that shows your current Claude usage:
how much of each limit window you've used, how much remains, and the time
until each window resets.

It reads the OAuth access token that Claude Code stores locally and queries the
same usage endpoint that the `/usage` command uses. It deliberately NEVER
refreshes the token itself -- Claude Code keeps the token fresh, and we just
read whatever is on disk each poll. This avoids racing Claude Code's own token
rotation.

Zero third-party dependencies: standard-library tkinter + urllib only.

Run on Windows with:  pythonw claude_usage_widget.pyw
(or just double-click the .pyw file).
"""

import glob
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import tkinter as tk

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
__version__ = "1.0.0"

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
# Usage numbers change gradually, and the endpoint is rate-limited, so poll
# gently. Override with the CLAUDE_USAGE_POLL_SECONDS environment variable.
POLL_SECONDS = int(os.environ.get("CLAUDE_USAGE_POLL_SECONDS") or 300)
NET_TIMEOUT = 15
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".claude-usage-widget.json")

# Where to look for Claude Code's stored credentials. We check the native
# install plus every WSL distro (Claude Code running inside WSL keeps its
# credentials on the Linux filesystem, reachable over the \\wsl.localhost UNC
# share). Override discovery entirely with the CLAUDE_CREDENTIALS env var.
NATIVE_CREDS = os.path.join(os.path.expanduser("~"), ".claude", ".credentials.json")
WSL_UNC_ROOTS = [r"\\wsl.localhost", r"\\wsl$"]  # current + legacy UNC prefixes

# GitHub-dark-inspired palette.
BG = "#0d1117"
STRIP = "#161b22"
FG = "#e6edf3"
MUTED = "#8b949e"
TRACK = "#21262d"
ACCENT = "#58a6ff"
GREEN = "#3fb950"
AMBER = "#d29922"
RED = "#f85149"

UI_FONT = ("Segoe UI", 9)
UI_FONT_BOLD = ("Segoe UI Semibold", 9)
UI_FONT_SMALL = ("Segoe UI", 8)
UI_FONT_TITLE = ("Segoe UI Semibold", 10)

WIDTH = 300  # minimum widget width in px (logical)

# Running-sessions panel. A state file is written by the hook script
# (hooks/claude_widget_hook.py) into each install's own .claude dir (native
# Windows and/or each WSL distro); the widget reads and merges all of them.
WIDGET_STATE_FILENAME = "widget-sessions.json"
SESSION_POLL_SECONDS = float(os.environ.get("CLAUDE_SESSION_POLL_SECONDS") or 4)
SESSIONS_STALE_SECONDS = 2 * 86400  # hide entries older than this (crash net)
SHOW_SESSIONS = os.environ.get("CLAUDE_WIDGET_SESSIONS", "1") != "0"
MAX_SESSIONS_SHOWN = 6

# Session status -> (label, color). Sort order puts what needs you on top.
SESSION_STATUS_META = {
    "input": ("needs you", RED),
    "waiting": ("your turn", AMBER),
    "working": ("working…", ACCENT),
    "idle": ("idle", MUTED),
}
STATUS_SORT = {"input": 0, "waiting": 1, "working": 2, "idle": 3}
ATTENTION = ("input", "waiting")  # statuses that mean "waiting for feedback"


# --------------------------------------------------------------------------- #
# Data layer
# --------------------------------------------------------------------------- #
def _wsl_distros():
    """List installed WSL distro names via `wsl.exe -l -q`, or [] if none.

    The output is UTF-16 on most Windows builds. Returns [] cleanly when not
    on Windows or when WSL isn't installed.
    """
    try:
        raw = subprocess.run(
            ["wsl.exe", "-l", "-q"],
            capture_output=True, timeout=10, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    for encoding in ("utf-16-le", "utf-8"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        names = [n.strip() for n in text.replace("\x00", "").splitlines() if n.strip()]
        if names:
            return names
    return []


CLAUDE_DIR_RESCAN_SECONDS = 300  # how often to re-enumerate WSL distros
_dirs_cache = {"at": 0.0, "dirs": None}


def _claude_dirs():
    """Every .claude directory on this machine: the native profile's plus one
    per WSL distro (over the UNC share).

    Enumerating distros spawns wsl.exe and globbing UNC paths isn't free, and
    this is called from the fast session-poll loop, so the result is cached
    and only refreshed every few minutes.
    """
    now = time.monotonic()
    if _dirs_cache["dirs"] is not None and \
            now - _dirs_cache["at"] < CLAUDE_DIR_RESCAN_SECONDS:
        return _dirs_cache["dirs"]

    candidates = [os.path.dirname(NATIVE_CREDS)]
    for distro in _wsl_distros():
        for root in WSL_UNC_ROOTS:
            found = []
            for pattern in (rf"{root}\{distro}\home\*\.claude",
                            rf"{root}\{distro}\root\.claude"):
                try:
                    found.extend(glob.glob(pattern))
                except OSError:
                    pass
            if found:  # don't re-add the same dirs via the legacy UNC prefix
                candidates.extend(found)
                break

    dirs, seen = [], set()
    for path in candidates:
        if path not in seen and os.path.isdir(path):
            seen.add(path)
            dirs.append(path)
    _dirs_cache["at"], _dirs_cache["dirs"] = now, dirs
    return dirs


def _candidate_paths():
    override = os.environ.get("CLAUDE_CREDENTIALS")
    if override and os.path.exists(override):
        return [override]
    paths = (os.path.join(d, ".credentials.json") for d in _claude_dirs())
    return [p for p in paths if os.path.exists(p)]


_cached_cred_path = None


def find_credentials():
    """Pick the best credentials file, or None.

    Several Claude installs (native Windows + one per WSL distro) can each keep
    their own credentials. Prefer a token that hasn't expired, then the one
    whose token expires latest -- the most recently refreshed, active install.
    Picking an expired token only earns a 401 plus auth-failure throttling, so
    this ordering matters.

    The chosen path is cached while its token stays valid, so we avoid spawning
    `wsl.exe` on every poll.
    """
    global _cached_cred_path
    now_ms = int(time.time() * 1000)

    if _cached_cred_path and os.path.exists(_cached_cred_path):
        try:
            _token, expires_at, _tier = read_credentials(_cached_cred_path)
            if (expires_at or 0) > now_ms:
                return _cached_cred_path
        except (OSError, ValueError):
            pass

    best_key = best_path = None
    for path in _candidate_paths():
        try:
            _token, expires_at, _tier = read_credentials(path)
        except (OSError, ValueError):
            continue
        exp = expires_at or 0
        key = (1 if exp > now_ms else 0, exp)
        if best_key is None or key > best_key:
            best_key, best_path = key, path

    _cached_cred_path = best_path
    return best_path


def read_credentials(path):
    """Return (access_token, expires_at_ms, rate_limit_tier)."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    oauth = data.get("claudeAiOauth", {}) or {}
    return (
        oauth.get("accessToken"),
        oauth.get("expiresAt"),
        oauth.get("rateLimitTier"),
    )


def fetch_usage(token):
    """Call the OAuth usage endpoint and return the parsed JSON dict."""
    req = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "anthropic-version": "2023-06-01",
            "User-Agent": f"claude-usage-widget/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=NET_TIMEOUT) as resp:
        return json.load(resp)


def _retry_after_seconds(exc, default=300):
    try:
        value = exc.headers.get("Retry-After")
        return max(1, int(value)) if value else default
    except (TypeError, ValueError):
        return default


def collect():
    """Fetch everything the UI needs. Returns (kind, payload).

    kind is one of:
      "ok"    -> payload is the usage dict
      "retry" -> payload is (message, seconds_to_wait)  [rate limited]
      "error" -> payload is a message string
    """
    path = find_credentials()
    if not path:
        return "error", "No Claude credentials found.\nIs Claude Code installed?"
    try:
        token, expires_at, tier = read_credentials(path)
    except (OSError, ValueError) as exc:
        return "error", f"Can't read credentials:\n{exc}"
    if not token:
        return "error", "Credentials file has no access token."
    try:
        usage = fetch_usage(token)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return "error", "Token expired.\nOpen Claude Code to refresh it."
        if exc.code == 429:
            return "retry", ("Rate limited — retrying later.", _retry_after_seconds(exc))
        return "error", f"HTTP {exc.code} from usage API."
    except urllib.error.URLError as exc:
        return "error", f"Offline / network error:\n{exc.reason}"
    except Exception as exc:  # noqa: BLE001 - surface anything else to the UI
        return "error", f"Unexpected error:\n{exc}"
    usage["_tier"] = tier
    usage["_expires_at"] = expires_at
    return "ok", usage


def _state_files():
    """Paths of every widget-sessions.json that may exist (one per install)."""
    override = os.environ.get("CLAUDE_CREDENTIALS")
    if override and os.path.exists(override):
        dirs = [os.path.dirname(os.path.abspath(override))]
    else:
        dirs = _claude_dirs()
    return [os.path.join(d, WIDGET_STATE_FILENAME) for d in dirs]


def read_sessions_state():
    """Return active Claude sessions across every install, most-urgent first.

    Each Claude Code install (native Windows, each WSL distro) has its own
    hook-maintained state file; all of them are read and merged so sessions
    from both environments show together. Cheap and network-free, so it's
    polled often.
    """
    if not SHOW_SESSIONS:
        return []
    now = time.time()
    merged = {}
    for state_file in _state_files():
        try:
            with open(state_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        entries = list(data.values()) if isinstance(data, dict) else (data or [])
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict) or entry.get("status") == "ended":
                continue
            try:  # a corrupt file may carry a non-numeric "updated"
                updated = float(entry.get("updated") or 0)
            except (TypeError, ValueError):
                updated = 0.0
            entry["updated"] = updated
            if now - updated > SESSIONS_STALE_SECONDS:
                continue
            key = entry.get("sessionId") or "%s#%d" % (state_file, index)
            best = merged.get(key)
            if best is None or updated >= best["updated"]:
                merged[key] = entry
    return sorted(merged.values(),
                  key=lambda s: (STATUS_SORT.get(s.get("status"), 9), -s["updated"]))


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #
def parse_iso(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def fmt_reset(resets_at):
    dt = parse_iso(resets_at)
    if dt is None:
        return "reset ?"
    secs = (dt - datetime.now(timezone.utc)).total_seconds()
    if secs <= 0:
        return "resetting…"
    days, rem = divmod(int(secs), 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def label_for(limit):
    kind = limit.get("kind")
    if kind == "session":
        return "Session · 5h"
    if kind == "weekly_all":
        return "Weekly · all models"
    if kind == "weekly_scoped":
        model = (limit.get("scope") or {}).get("model") or {}
        return f"Weekly · {model.get('display_name') or 'scoped'}"
    return (kind or "limit").replace("_", " ").title()


def color_for(percent):
    if percent >= 85:
        return RED
    if percent >= 50:
        return AMBER
    return GREEN


def pretty_tier(tier):
    if not tier:
        return ""
    mapping = {
        "default_claude_max_5x": "Max 5×",
        "default_claude_max_20x": "Max 20×",
        "default_claude_pro": "Pro",
    }
    return mapping.get(tier, tier.replace("default_claude_", "").replace("_", " ").title())


def money(minor, exponent=2, currency="USD"):
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{symbol}{minor / (10 ** exponent):.2f}"


def session_name(entry):
    name = entry.get("name")
    if name:
        return name
    cwd = (entry.get("cwd") or "").rstrip("/\\")
    return os.path.basename(cwd) or cwd or "session"


def ellipsize(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --------------------------------------------------------------------------- #
# Widget
# --------------------------------------------------------------------------- #
class UsageWidget:
    def __init__(self):
        self.cfg = self._load_config()
        self.root = tk.Tk()
        self.root.title("Claude Usage")
        self.root.configure(bg=BG)
        self.root.overrideredirect(True)
        self.topmost = bool(self.cfg.get("topmost", True))
        self.root.attributes("-topmost", self.topmost)

        self._drag = {"x": 0, "y": 0}
        self._build_chrome()
        self._context_menu()

        # Position: restore or default to top-right corner.
        self.pos_x = self.cfg.get("x")
        self.pos_y = self.cfg.get("y")

        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.bind("<Escape>", lambda _e: self.quit())

        self._last_good = None
        self.render(None, None, [])  # initial "Loading…" frame
        self._start_poller()
        self.root.after(100, self._drain_queue)

    # ---- config persistence ------------------------------------------------ #
    def _load_config(self):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _save_config(self):
        self.cfg.update(
            {"topmost": self.topmost, "x": self.pos_x, "y": self.pos_y}
        )
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(self.cfg, fh)
        except OSError:
            pass

    # ---- static chrome ------------------------------------------------------ #
    def _build_chrome(self):
        self.strip = tk.Frame(self.root, bg=STRIP)
        self.strip.pack(fill="x")

        title = self.title_lbl = tk.Label(
            self.strip, text="◆ Claude Usage", bg=STRIP, fg=FG, font=UI_FONT_TITLE,
            padx=8, pady=5,
        )
        title.pack(side="left")

        self.close_btn = tk.Label(
            self.strip, text="✕", bg=STRIP, fg=MUTED, font=UI_FONT_BOLD,
            padx=8, pady=5, cursor="hand2",
        )
        self.close_btn.pack(side="right")
        self.close_btn.bind("<Button-1>", lambda _e: self.quit())
        self._hover(self.close_btn, RED)

        self.pin_btn = tk.Label(
            self.strip, bg=STRIP, font=UI_FONT_BOLD, padx=6, pady=5, cursor="hand2",
        )
        self.pin_btn.pack(side="right")
        self.pin_btn.bind("<Button-1>", lambda _e: self.toggle_topmost())
        self._render_pin()
        self._hover(self.pin_btn, ACCENT)

        # Dragging: grab anywhere on the title strip.
        for w in (self.strip, title):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<Double-Button-1>", lambda _e: self.refresh_now())

        # Body gets rebuilt on every update.
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True)

    def _render_pin(self):
        self.pin_btn.config(
            text="📌" if self.topmost else "📍",
            fg=ACCENT if self.topmost else MUTED,
        )

    def _hover(self, widget, color):
        base = widget.cget("fg")
        widget.bind("<Enter>", lambda _e: widget.config(fg=color), add="+")
        widget.bind("<Leave>", lambda _e: widget.config(fg=base), add="+")

    def _context_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bg=STRIP, fg=FG,
                            activebackground=ACCENT, activeforeground=BG)
        self.menu.add_command(label="Refresh now", command=self.refresh_now)
        self._topmost_var = tk.BooleanVar(value=self.topmost)
        self.menu.add_checkbutton(
            label="Always on top", variable=self._topmost_var,
            command=self.toggle_topmost,
        )
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=self.quit)
        self.root.bind("<Button-3>", self._popup_menu)

    def _popup_menu(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # ---- window geometry ---------------------------------------------------- #
    def _apply_geometry(self):
        self.root.update_idletasks()
        w = max(WIDTH, self.root.winfo_reqwidth())
        h = self.root.winfo_reqheight()
        if self.pos_x is None or self.pos_y is None:
            sw = self.root.winfo_screenwidth()
            self.pos_x = sw - w - 24
            self.pos_y = 24
        # Keep the widget on-screen.
        self.pos_x = max(0, self.pos_x)
        self.pos_y = max(0, self.pos_y)
        self.root.geometry(f"{w}x{h}+{self.pos_x}+{self.pos_y}")

    def _drag_start(self, event):
        self._drag["x"] = event.x
        self._drag["y"] = event.y

    def _drag_move(self, event):
        self.pos_x = self.root.winfo_x() + event.x - self._drag["x"]
        self.pos_y = self.root.winfo_y() + event.y - self._drag["y"]
        self.root.geometry(f"+{self.pos_x}+{self.pos_y}")

    # ---- actions ------------------------------------------------------------ #
    def toggle_topmost(self):
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)
        self._topmost_var.set(self.topmost)
        self._render_pin()
        self._save_config()

    def refresh_now(self):
        self._force_usage = True
        self._wake.set()

    def quit(self):
        self._save_config()
        self._stop.set()
        self.root.destroy()

    # ---- rendering ---------------------------------------------------------- #
    def _clear_body(self):
        for child in self.body.winfo_children():
            child.destroy()

    def render(self, usage, note, sessions):
        """Rebuild the whole body: usage rows (or loading/error) + sessions."""
        self._clear_body()
        if usage is not None:
            self._render_usage_rows(usage)
        elif note:
            tk.Label(self.body, text="⚠ " + note, bg=BG, fg=AMBER, font=UI_FONT,
                    justify="left", wraplength=WIDTH - 24, padx=12, pady=12).pack(anchor="w")
        else:
            tk.Label(self.body, text="Loading usage…", bg=BG, fg=MUTED,
                    font=UI_FONT, padx=12, pady=16).pack()

        if SHOW_SESSIONS:
            self._render_sessions(sessions)

        self._footer(data=usage, note=note if usage is not None else None)
        self._update_title(sessions)
        self._apply_geometry()

    def _render_usage_rows(self, data):
        limits = data.get("limits") or []
        # Fall back to the top-level windows if `limits` is absent.
        if not limits:
            for key, kind in (("five_hour", "session"), ("seven_day", "weekly_all")):
                win = data.get(key)
                if win:
                    limits.append({
                        "kind": kind,
                        "percent": win.get("utilization", 0),
                        "resets_at": win.get("resets_at"),
                    })
        for limit in limits:
            self._render_row(limit)
        if not limits:
            tk.Label(self.body, text="No limit data returned.", bg=BG, fg=MUTED,
                    font=UI_FONT, padx=12, pady=12).pack(anchor="w")

    def _render_sessions(self, sessions):
        tk.Frame(self.body, bg=TRACK, height=1).pack(fill="x", padx=12, pady=(11, 0))
        header = tk.Frame(self.body, bg=BG)
        header.pack(fill="x", padx=12, pady=(7, 1))
        tk.Label(header, text="SESSIONS", bg=BG, fg=MUTED,
                font=UI_FONT_SMALL).pack(side="left")
        waiting = sum(1 for s in sessions if s.get("status") in ATTENTION)
        if waiting:
            tk.Label(header, text=f"{waiting} waiting", bg=BG, fg=AMBER,
                    font=UI_FONT_SMALL).pack(side="right")

        if not sessions:
            tk.Label(self.body, text="none active", bg=BG, fg=MUTED,
                    font=UI_FONT_SMALL, padx=12).pack(anchor="w", pady=(0, 2))
            return

        for entry in sessions[:MAX_SESSIONS_SHOWN]:
            self._render_session_row(entry)
        extra = len(sessions) - MAX_SESSIONS_SHOWN
        if extra > 0:
            tk.Label(self.body, text=f"+{extra} more", bg=BG, fg=MUTED,
                    font=UI_FONT_SMALL, padx=12).pack(anchor="w")

    def _render_session_row(self, entry):
        status = entry.get("status", "idle")
        label, color = SESSION_STATUS_META.get(status, (status, MUTED))
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", padx=12, pady=(4, 0))
        top = tk.Frame(row, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="●", bg=BG, fg=color, font=UI_FONT_SMALL).pack(side="left")
        tk.Label(top, text=" " + ellipsize(session_name(entry), 26), bg=BG, fg=FG,
                font=UI_FONT_BOLD).pack(side="left")
        tk.Label(top, text=label, bg=BG, fg=color,
                font=UI_FONT_SMALL).pack(side="right")
        detail = entry.get("message") if status == "input" else entry.get("cwd")
        if detail:
            tk.Label(row, text=ellipsize(detail, 46), bg=BG, fg=MUTED,
                    font=UI_FONT_SMALL, anchor="w").pack(fill="x")

    def _update_title(self, sessions):
        waiting = sum(1 for s in sessions if s.get("status") in ATTENTION)
        if waiting:
            self.title_lbl.config(text=f"◆ Claude Usage · {waiting}⚠", fg=AMBER)
        else:
            self.title_lbl.config(text="◆ Claude Usage", fg=FG)

    def _render_row(self, limit):
        percent = float(limit.get("percent") or 0)
        percent = max(0.0, min(100.0, percent))
        color = color_for(percent)

        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", padx=12, pady=(9, 0))

        head = tk.Frame(row, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text=label_for(limit), bg=BG, fg=FG,
                font=UI_FONT_BOLD).pack(side="left")
        tk.Label(head, text="↻ " + fmt_reset(limit.get("resets_at")), bg=BG,
                fg=MUTED, font=UI_FONT_SMALL).pack(side="right")

        track = tk.Frame(row, bg=TRACK, height=7)
        track.pack(fill="x", pady=(3, 2))
        track.pack_propagate(False)
        fill = tk.Frame(track, bg=color)
        fill.place(x=0, y=0, relheight=1, relwidth=percent / 100.0)

        stats = tk.Frame(row, bg=BG)
        stats.pack(fill="x")
        tk.Label(stats, text=f"{percent:.0f}% used", bg=BG, fg=color,
                font=UI_FONT_SMALL).pack(side="left")
        tk.Label(stats, text=f"{100 - percent:.0f}% left", bg=BG, fg=MUTED,
                font=UI_FONT_SMALL).pack(side="right")

    def _footer(self, data=None, status="ok", note=None):
        bar = tk.Frame(self.body, bg=BG)
        bar.pack(fill="x", padx=12, pady=(10, 10))

        left_bits = []
        if data is not None:
            tier = pretty_tier(data.get("_tier"))
            if tier:
                left_bits.append(tier)
            spend = data.get("spend") or {}
            used = spend.get("used") or {}
            if spend.get("enabled") and used.get("amount_minor"):
                left_bits.append(
                    "extra " + money(used["amount_minor"],
                                    used.get("exponent", 2),
                                    used.get("currency", "USD"))
                )
        tk.Label(bar, text=" · ".join(left_bits), bg=BG, fg=MUTED,
                font=UI_FONT_SMALL).pack(side="left")

        if note:
            stamp, stamp_color = note, AMBER
        elif status == "error":
            stamp, stamp_color = "error", AMBER
        else:
            stamp, stamp_color = datetime.now().strftime("%H:%M:%S"), MUTED
        tk.Label(bar, text=stamp, bg=BG, fg=stamp_color,
                font=UI_FONT_SMALL).pack(side="right")

    # ---- background polling ------------------------------------------------- #
    def _start_poller(self):
        self._queue = []
        self._force_usage = False
        self._queue_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def _poll_loop(self):
        """One thread: read sessions every tick, fetch usage on its own slower
        cadence (with rate-limit backoff). All I/O stays off the UI thread."""
        next_usage_at = 0.0
        usage_state = (None, None)
        while not self._stop.is_set():
            try:
                clock = time.monotonic()
                if self._force_usage or clock >= next_usage_at:
                    self._force_usage = False
                    kind, payload = collect()
                    usage_state = (kind, payload)
                    back = min(payload[1], 3600) if kind == "retry" else POLL_SECONDS
                    next_usage_at = time.monotonic() + back
                sessions = read_sessions_state()
                with self._queue_lock:
                    self._queue.append((usage_state, sessions))
            except Exception:  # never let the poll thread die silently
                pass
            self._wake.wait(SESSION_POLL_SECONDS)
            self._wake.clear()

    def _drain_queue(self):
        with self._queue_lock:
            latest = self._queue[-1] if self._queue else None
            self._queue = []
        if latest is not None:
            self._apply_tick(*latest)
        if not self._stop.is_set():
            self.root.after(200, self._drain_queue)

    def _apply_tick(self, usage_state, sessions):
        kind, payload = usage_state
        note = None
        if kind == "ok":
            self._last_good = payload
            usage = payload
        elif kind == "retry":
            note, usage = payload[0], self._last_good
        elif kind == "error":
            note, usage = payload.replace("\n", " "), self._last_good
        else:  # None: usage not fetched yet this run
            usage = self._last_good
        self.render(usage, note, sessions)

    def run(self):
        self.root.mainloop()


def _enable_dpi_awareness():
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001 - non-Windows or unsupported; ignore
        pass


if __name__ == "__main__":
    _enable_dpi_awareness()
    UsageWidget().run()
