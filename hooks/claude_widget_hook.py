#!/usr/bin/env python3
"""Claude Code hook that records per-session state for the Claude Usage Widget.

Wired into several hook events (SessionStart, UserPromptSubmit, Notification,
Stop, SubagentStop, SessionEnd). On each event it upserts the session's state
into ~/.claude/widget-sessions.json, which the widget reads to show running
sessions and whether any is waiting for your input.

Design goal: never disrupt Claude Code. It swallows every error, always exits 0,
and does its tiny read-modify-write under a short-lived file lock. The event
name is read from the hook's stdin JSON (`hook_event_name`); an optional argv[1]
overrides it.

Runs wherever Claude Code runs: inside WSL (the widget reads the file over the
\\wsl.localhost share) or on native Windows. Each environment maintains its own
state file; the widget reads and merges all of them.
"""

import json
import os
import sys
import time

# File locking and pid liveness are the two platform-specific pieces.
if os.name == "nt":
    import ctypes
    import msvcrt

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.restype = ctypes.c_void_p
    _kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    _kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p,
                                             ctypes.POINTER(ctypes.c_ulong))
    _kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    def _lock(fd):  # msvcrt locks a byte range starting at the file position
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)

    def _unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

    def _pid_alive(pid):
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        handle = _kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED  # exists, not ours
        try:
            code = ctypes.c_ulong()
            if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True  # can't tell -> keep; the age filter is the backstop
            return code.value == STILL_ACTIVE
        finally:
            _kernel32.CloseHandle(handle)
else:
    import fcntl

    def _lock(fd):
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)

    def _pid_alive(pid):
        return os.path.exists("/proc/%s" % pid)

HOME = os.path.expanduser("~")
STATE_FILE = os.path.join(HOME, ".claude", "widget-sessions.json")
SESSIONS_DIR = os.path.join(HOME, ".claude", "sessions")
MAX_AGE_SECONDS = 2 * 86400  # crash safety net: drop entries older than this

# Hook event -> the status the widget shows.
#   working -> Claude is actively working
#   waiting -> turn finished; it's your move
#   input   -> Claude needs your input / permission right now
#   idle    -> session started, nothing happening yet
EVENT_STATUS = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "SubagentStop": "working",
    "Notification": "input",
    "Stop": "waiting",
    "SessionEnd": "ended",
}


def _registry_lookup(session_id):
    """Find (pid, name) for a session from ~/.claude/sessions/<pid>.json."""
    try:
        names = os.listdir(SESSIONS_DIR)
    except OSError:
        return None, None
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(SESSIONS_DIR, name), encoding="utf-8") as fh:
                reg = json.load(fh)
        except (OSError, ValueError):
            continue
        if reg.get("sessionId") == session_id:
            return reg.get("pid"), reg.get("name")
    return None, None


def _alive(pid):
    if not pid:
        return True  # unknown pid -> keep; the age filter is the backstop
    try:
        return _pid_alive(pid)
    except (OSError, ValueError):
        return True


def update_state(event):
    session_id = event.get("session_id") or event.get("sessionId")
    if not session_id:
        return
    hook_name = (sys.argv[1] if len(sys.argv) > 1 else None) or \
        event.get("hook_event_name") or ""
    status = EVENT_STATUS.get(hook_name, "working")
    now = int(time.time())

    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    fd = os.open(STATE_FILE,
                 os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        _lock(fd)
        try:
            raw = os.read(fd, 4 << 20).decode("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if not isinstance(data, dict):
                data = {}
        except (ValueError, OSError):
            data = {}

        if status == "ended":
            data.pop(session_id, None)
        else:
            entry = data.get(session_id, {})
            pid, name = _registry_lookup(session_id)
            entry.update({
                "sessionId": session_id,
                "cwd": event.get("cwd") or entry.get("cwd"),
                "name": name or entry.get("name"),
                "pid": pid if pid is not None else entry.get("pid"),
                "status": status,
                "updated": now,
            })
            if hook_name == "Notification":
                entry["message"] = event.get("message")
            elif status == "working":
                entry.pop("message", None)
            data[session_id] = entry

        # Prune dead processes and ancient entries.
        for sid in list(data.keys()):
            item = data[sid]
            if now - item.get("updated", 0) > MAX_AGE_SECONDS or not _alive(item.get("pid")):
                data.pop(sid, None)

        payload = json.dumps(data).encode("utf-8")
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, payload)
    finally:
        try:
            _unlock(fd)
        except OSError:
            pass
        os.close(fd)


def main():
    raw = ""
    try:
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
    except OSError:
        raw = ""
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        event = {}
    if isinstance(event, dict):
        update_state(event)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never let a hook failure disrupt Claude Code
        pass
    sys.exit(0)
