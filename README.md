# Claude Usage Widget

A tiny, always-on-top Windows desktop widget that shows your current Claude
usage at a glance — how much of each limit window you've spent, how much
remains, when each window resets — plus your **running Claude Code sessions**
and which ones are **waiting for your feedback**.

It reads the OAuth token that Claude Code already stores on your machine and
queries the same usage endpoint that Claude Code's `/usage` command uses. No
API key, no login, no third-party services, and **zero dependencies** beyond a
standard Python 3 install.

```
┌─────────────────────────────────┐
│ ◆ Claude Usage · 1⚠       📌  ✕  │
│                                  │
│ Session · 5h              ↻ 1h46m│
│ ███████░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│ 38% used              62% left   │
│                                  │
│ Weekly · all models       ↻ 4d20h│
│ █████████████░░░░░░░░░░░░░░░░░░░░ │
│ 48% used              52% left   │
│                                  │
│ Weekly · Opus             ↻ 4d20h│
│ █░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│ 5% used               95% left   │
│ ──────────────────────────────  │
│ SESSIONS              1 waiting  │
│ ● api-server          needs you  │
│   Claude needs permission to …   │
│ ● claude-usage-app     working…  │
│ Max 5×                  14:32:07 │
└─────────────────────────────────┘
```

Usage bars are color-coded green under 50%, amber 50–85%, red above 85%. When a
session needs you, the title shows a `⚠` badge with the count.

## Requirements

- **Windows** (it renders a native Windows window).
- **Python 3** with `tkinter` — the standard installer from
  [python.org](https://www.python.org/downloads/windows/) includes it. Verify with:
  ```
  python -c "import tkinter; print('ok')"
  ```
- **Claude Code**, logged in — either installed natively on Windows or running
  inside **WSL**. The widget finds the credentials automatically in both cases.

## Quick start

1. Copy `claude_usage_widget.pyw` anywhere on your Windows machine (or leave it
   where it is).
2. **Double-click `claude_usage_widget.pyw`.** Windows runs `.pyw` files with
   `pythonw`, so it launches with no console window.

   Alternatively, double-click **`run.bat`**, or run from a terminal:
   ```
   pythonw claude_usage_widget.pyw
   ```

The widget appears in the top-right corner of your screen and refreshes every
5 minutes.

## Using it

| Action | How |
| --- | --- |
| **Move it** | Drag the title bar. Its position is remembered. |
| **Toggle always-on-top** | Click the 📌 / 📍 pin, or right-click → *Always on top*. Remembered between runs. |
| **Refresh now** | Double-click the title bar, or right-click → *Refresh now*. |
| **Quit** | Click ✕, press `Esc`, or right-click → *Quit*. |

## What each row means

The endpoint returns whichever limit windows apply to your plan:

- **Session · 5h** — the rolling 5-hour usage window.
- **Weekly · all models** — your weekly cap across all models.
- **Weekly · &lt;model&gt;** — a weekly cap scoped to a specific model (e.g. Opus),
  when your plan has one.

Each row shows the percent used, the percent left, and the time until that
window resets. The footer shows your plan tier, any extra-usage credits spent,
and the time of the last successful update.

## Running sessions & "waiting for feedback"

The **Sessions** panel lists your live Claude Code sessions (terminal and IDE)
and each one's state:

| Dot | State | Meaning |
| --- | --- | --- |
| 🔵 `working…` | working | Claude is actively working. |
| 🟠 `your turn` | waiting | The turn finished — it's your move. |
| 🔴 `needs you` | input | Claude is blocked on a permission prompt or question. The row shows the message. |

Sessions that need you (`your turn` / `needs you`) are counted in the `⚠` badge
in the title bar, so you can tell at a glance without reading the list.

### How this is tracked — the hooks

Claude Code doesn't keep a reliable, live "is this session waiting?" flag on
disk for IDE sessions, so the widget is fed by a few small **hooks**. On each
session lifecycle event, Claude Code runs
[`hooks/claude_widget_hook.py`](hooks/claude_widget_hook.py), which records that
session's state into `~/.claude/widget-sessions.json`. The widget reads that
file every few seconds. The hook always exits 0 and can never disrupt Claude
Code.

**Installing the hooks** (already done on this machine, for both WSL and
native Windows). Each Claude Code install reads its own `~/.claude/settings.json`,
so install the hooks in **every environment you run Claude Code in** — each
hook writes its own environment's state file, and the widget merges them all.

**WSL / Linux** — add this to `~/.claude/settings.json` *inside the distro*,
adjusting the path to where you cloned this repo:

```json
{
  "hooks": {
    "SessionStart":     [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py SessionStart" }] }],
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py UserPromptSubmit" }] }],
    "Notification":     [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py Notification" }] }],
    "Stop":             [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py Stop" }] }],
    "SubagentStop":     [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py SubagentStop" }] }],
    "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "python3 /path/to/claude-usage-app/hooks/claude_widget_hook.py SessionEnd" }] }]
  }
}
```

**Native Windows** — the hook script is portable (it handles Windows file
locking and process checks itself). Copy it somewhere Windows-local first, so
it keeps working even when WSL isn't running:

```
mkdir %USERPROFILE%\.claude\hooks
copy hooks\claude_widget_hook.py %USERPROFILE%\.claude\hooks\
```

Then add the same `hooks` block to `C:\Users\<you>\.claude\settings.json`,
with each command as:

```
python C:\\Users\\<you>\\.claude\\hooks\\claude_widget_hook.py <EventName>
```

Notes:
- Hooks apply only to sessions started **after** they're installed. Open
  `/hooks` in Claude Code (or restart it) to load them, then start a session.
- On WSL the command uses `python3` and a Linux path; on native Windows it
  uses `python` and a Windows path. If you update this repo, re-copy the hook
  script to `%USERPROFILE%\.claude\hooks\` on Windows.
- To review or disable them later, run `/hooks` in Claude Code, or delete the
  `hooks` block from that environment's `~/.claude/settings.json`. To hide the
  panel without touching hooks, set `CLAUDE_WIDGET_SESSIONS=0` for the widget.

## Configuration

Everything works out of the box. To tweak:

| Environment variable | Effect | Default |
| --- | --- | --- |
| `CLAUDE_USAGE_POLL_SECONDS` | Seconds between usage refreshes | `300` |
| `CLAUDE_SESSION_POLL_SECONDS` | Seconds between session-state refreshes | `4` |
| `CLAUDE_WIDGET_SESSIONS` | Set to `0` to hide the Sessions panel | `1` |
| `CLAUDE_CREDENTIALS` | Full path to a specific `.credentials.json`, bypassing auto-discovery | *(auto)* |

Window position and pin state are saved to `~/.claude-usage-widget.json`.

## Start automatically on login (optional)

1. Press `Win`+`R`, type `shell:startup`, press Enter.
2. Right-click `claude_usage_widget.pyw` → **Create shortcut**, and move the
   shortcut into that Startup folder.

## How it works

- **Credential discovery.** It looks for Claude Code's `.credentials.json` in
  the native Windows profile and inside every installed WSL distro (over the
  `\\wsl.localhost` share). If more than one is found, it picks the token that
  hasn't expired and was refreshed most recently.
- **It never refreshes the token itself.** Claude Code keeps the OAuth token
  fresh; the widget only ever *reads* it. This deliberately avoids racing
  Claude Code's own token rotation.
- **Usage query.** Each poll it calls
  `GET https://api.anthropic.com/api/oauth/usage` with the token and renders the
  `limits` it returns. It honors `Retry-After` on rate limits and keeps showing
  the last good numbers while offline or throttled.
- **Sessions.** The hook script maintains a `widget-sessions.json` in its own
  install's `.claude` directory (upserting on each event, pruning sessions
  whose process has exited). Each install — native Windows and each WSL
  distro — keeps its own file; the widget reads and **merges all of them**
  every few seconds. No network, no rate limit.

## Privacy & security

The OAuth token never leaves your machine except in the `Authorization` header
of the request to `api.anthropic.com` — the same host Claude Code already talks
to. Nothing is logged, stored, or sent anywhere else.

## Troubleshooting

- **"No Claude credentials found."** Claude Code isn't logged in on this
  machine, or (WSL) the distro isn't running. Log in with Claude Code, then
  right-click → *Refresh now*. You can also point `CLAUDE_CREDENTIALS` straight
  at the file.
- **"Token expired. Open Claude Code to refresh it."** The stored token lapsed
  (Claude Code refreshes it roughly every 8 hours of use). Open/use Claude Code
  once to refresh it; the widget picks up the new token automatically.
- **"Rate limited — retrying later."** The usage endpoint is throttled; the
  widget backs off and keeps showing the last known numbers. This resolves on
  its own.
- **Nothing happens on double-click.** Confirm `.pyw` is associated with
  `pythonw` (reinstall Python with *Add to PATH* checked), or launch via
  `run.bat`.

## Contributing & reporting issues

Bug reports and pull requests are welcome. For anything security-related, see
[SECURITY.md](SECURITY.md) and report privately rather than in a public issue.

## License

Released under the [MIT License](LICENSE) © 2026 Yoav Aharoni.

This is an unofficial tool and is not affiliated with or endorsed by Anthropic.
It relies on an undocumented usage endpoint that may change without notice. See
[CHANGELOG.md](CHANGELOG.md) for version history.
