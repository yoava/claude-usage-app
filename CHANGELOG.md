# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] — 2026-07-08

First public release.

### Added
- Always-on-top, frameless, draggable Windows desktop widget
  (`claude_usage_widget.pyw`) — single file, zero third-party dependencies
  (standard-library `tkinter` + `urllib` only).
- **Usage view** — for each limit window your plan exposes (session 5h, weekly
  all-models, weekly per-model), shows a color-coded bar with percent used,
  percent left, and time until reset. Data comes from the same
  `api.anthropic.com/api/oauth/usage` endpoint that Claude Code's `/usage` uses.
- **Automatic credential discovery** — finds Claude Code's `.credentials.json`
  in the native Windows profile and across every installed WSL distro (via the
  `\\wsl.localhost` share), preferring the freshest non-expired token. The
  token is only ever read, never refreshed or written.
- **Sessions panel** — lists running Claude Code sessions (terminal and IDE)
  and each one's state: working, your-turn, or needs-you (permission/question),
  with a `⚠` count badge in the title bar. Fed by lightweight Claude Code hooks
  (`hooks/claude_widget_hook.py`) that record session state to
  `~/.claude/widget-sessions.json`; the hook always exits 0 and cannot disrupt
  Claude Code.
- Rate-limit handling (`Retry-After` backoff) and graceful offline / expired-
  token states that keep showing the last known numbers.
- Always-on-top toggle (pin), draggable window with remembered position, and a
  right-click menu (Refresh / Always on top / Quit).
- Configuration via environment variables: `CLAUDE_USAGE_POLL_SECONDS`,
  `CLAUDE_SESSION_POLL_SECONDS`, `CLAUDE_WIDGET_SESSIONS`, `CLAUDE_CREDENTIALS`.
- `run.bat` launcher, `README.md`, `LICENSE` (MIT), and `SECURITY.md`.

[1.0.0]: https://github.com/OWNER/claude-usage-app/releases/tag/v1.0.0
