# Security

## What this tool touches

Claude Usage Widget reads data that Claude Code already stores on your machine
and talks to the same server Claude Code talks to. Specifically:

- It **reads** your Claude OAuth access token from `.credentials.json` (native
  Windows profile or a WSL distro). It **never** writes, refreshes, or logs the
  token, and never stores it anywhere.
- The token is sent **only** in the `Authorization` header of an HTTPS request
  to the hardcoded endpoint `https://api.anthropic.com/api/oauth/usage`. TLS
  certificate validation is on (Python's default). There is no other network
  activity and no user-controllable URL.
- The optional hooks write **session metadata only** (session id, working
  directory, a derived name, status) to `~/.claude/widget-sessions.json`, which
  is created with `0600` (owner-only) permissions. No tokens or message content
  beyond a permission-prompt title are written there.
- Local UI state (window position, pin) is stored in
  `~/.claude-usage-widget.json`.

Nothing is transmitted to any third party. The `hooks/claude_widget_hook.py`
script always exits `0` and swallows its own errors, so it cannot disrupt or
block Claude Code.

## Caveats

- The usage endpoint is **not a documented, stable public API**. It may change
  or stop working without notice.
- Because the tool reads your OAuth token, only run it from a copy you trust.
  Review `claude_usage_widget.pyw` and `hooks/claude_widget_hook.py` before use.

## Do not commit machine state

The `.claude/` directory holds per-machine Claude Code settings and is
`.gitignore`d. Do not commit it — it contains local paths and, potentially,
commands that read your credentials file.

## Reporting a vulnerability

Please report security issues privately to **yoav.aharoni@cytoreason.com**
rather than opening a public issue. You'll get an acknowledgement within a few
business days. Once a fix is available it will be released and credited (unless
you prefer to remain anonymous).
