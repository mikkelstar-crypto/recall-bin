#!/usr/bin/env python3
"""Compacts an idle cloud session before its one-hour prompt cache expires.

Claude Code's own idle compaction does not run in cloud sessions. Its auto-compaction does, whenever a turn starts
with more context than the auto-compact window, and a running session re-reads that window from its settings. So a
background task started at the end of a turn sleeps until the session has been idle for IDLE_COMPACT_MINUTES, lowers
the window in the container's own ~/.claude/settings.json and ends, which wakes the session: the live process
compacts itself while its cache is still warm, and the window is put back. It has to be a background task, because
the container of an idle session is replaced within minutes unless one runs; a hook waiting by itself does not hold
it. Guide: claudemd-READMEs/cloud-idle-compaction-guide.md.

Modes (hooks in .claude/settings.json; each reads the hook's JSON on stdin):

    ask       Stop: asks Claude to run `task` as a background command
    task      that background command: `task <transcript>`; its end wakes the session
    restore   PreCompact and Stop: put the window back
    prompt    UserPromptSubmit: put the window back and note the time
    install   an environment's setup script: copy this file to ~/.claude/idle-compact/ and add its hooks to the user
              settings, so that sessions on every repository have it; the copy stands aside where the project has its own

Nothing happens outside a cloud session or below IDLE_COMPACT_MIN_TOKENS of context.
"""
import datetime
import json
import os
import pathlib
import shutil
import sys
import time

IDLE_SECONDS = 60 * float(os.environ.get("IDLE_COMPACT_MINUTES", "45"))
MIN_TOKENS = int(os.environ.get("IDLE_COMPACT_MIN_TOKENS", "150000"))
KEY = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
WAKE_SECONDS = 120
LOWERED, FULL = "100000", "1000000"
STATE = pathlib.Path.home() / ".claude" / "idle-compact"
SETTINGS = pathlib.Path.home() / ".claude" / "settings.json"
COPY = STATE / "cloud_idle_compact.py"
HOOKS = (("Stop", "restore"), ("Stop", "ask"), ("PreCompact", "restore"), ("UserPromptSubmit", "prompt"))
WAKE = ("Idle compaction (cloud_idle_compact.py): this wake exists only so the session compacts while "
        "its prompt cache is warm. Nobody is waiting; end the turn with one short line and start no work.")


def log(text):
    with (STATE / "log").open("a") as out:
        out.write(f"{datetime.datetime.now(datetime.timezone.utc):%H:%M:%S} {text}\n")


def stamp(name):
    path = STATE / name
    return path.stat().st_mtime if path.exists() else 0.0


def window():
    settings = json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}
    return settings, settings.get("env", {}).get(KEY)


def save(settings):
    fresh = SETTINGS.with_suffix(".idle-compact")
    fresh.write_text(json.dumps(settings, indent=2) + "\n")
    fresh.replace(SETTINGS)


def set_window(value, why):
    settings, _ = window()
    settings.setdefault("env", {})[KEY] = value
    save(settings)
    log(f"window={value} ({why})")


def restore(why):
    if window()[1] == LOWERED:
        set_window(FULL, why)


def context_tokens(transcript):
    """Input size of the main thread's last request, from its usage record."""
    with open(transcript, "rb") as src:
        src.seek(max(0, os.path.getsize(transcript) - 2_000_000))
        lines = src.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        if '"usage"' not in line or '"assistant"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        usage = (record.get("message") or {}).get("usage") or {}
        total = sum(usage.get(k) or 0 for k in
                    ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if total and not record.get("isSidechain"):
            return total
    return 0


def due(transcript):
    """Large enough to compact, and not already woken once since a person last typed."""
    return context_tokens(transcript) >= MIN_TOKENS and stamp("woken") <= stamp("typed")


def wait(transcript):
    """Sleeps until the session is idle long enough; false when a newer waiter took over."""
    mine = str(os.getpid())
    (STATE / "waiter").write_text(mine)
    log(f"waiter {mine} started, context {context_tokens(transcript)}")
    while time.time() - os.path.getmtime(transcript) < IDLE_SECONDS:
        time.sleep(15)
        if (STATE / "waiter").read_text() != mine:
            log(f"waiter {mine} superseded")
            return False
    (STATE / "waiter").unlink()
    (STATE / "woken").touch()
    set_window(LOWERED, "idle")
    time.sleep(5)
    return True


def waiter_running():
    try:
        os.kill(int((STATE / "waiter").read_text()), 0)
    except (OSError, ValueError):
        return False
    return True


def install():
    """Copies this file into the user's folder and adds its hooks to the user settings, once however often it runs."""
    STATE.mkdir(parents=True, exist_ok=True)
    if pathlib.Path(__file__).resolve() != COPY.resolve():
        shutil.copyfile(__file__, COPY)
    settings, _ = window()
    hooks = settings.setdefault("hooks", {})
    for event, mode in HOOKS:
        command = f"python3 {COPY} {mode}"
        groups = hooks.setdefault(event, [])
        if not any(hook.get("command") == command for group in groups for hook in group.get("hooks", [])):
            groups.append({"hooks": [{"type": "command", "command": command, "timeout": 15}]})
    save(settings)


def project_has_its_own():
    """The installed copy runs beside the project's hooks: where those already call this script, it stands aside."""
    project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR", ""))
    settings = project / ".claude" / "settings.json"
    return (pathlib.Path(__file__).resolve() == COPY.resolve() and settings.is_file()
            and COPY.name in settings.read_text(encoding="utf-8"))


def main():
    mode = sys.argv[1]
    if mode == "install":
        install()
        return 0
    if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        return 0
    STATE.mkdir(parents=True, exist_ok=True)
    if mode == "task":
        if wait(sys.argv[2]):
            print(WAKE)
        return 0
    if project_has_its_own():
        return 0
    event = json.load(sys.stdin)
    transcript = event.get("transcript_path", "")
    if mode == "restore":
        restore(event.get("hook_event_name", mode))
    elif mode == "prompt":
        # The wake is a prompt too: restoring on it would undo the lowered window before the compaction check.
        if time.time() - stamp("woken") > WAKE_SECONDS:
            restore("prompt")
            (STATE / "typed").touch()
    elif mode == "ask" and due(transcript) and not waiter_running() and not event.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": (
            "Idle compaction for this cloud session: run exactly this with the Bash tool, run_in_background true, "
            f"timeout 7200000, then end the turn: python3 {os.path.abspath(__file__)} task {transcript}")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
