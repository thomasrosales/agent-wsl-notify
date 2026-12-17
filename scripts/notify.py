#!/usr/bin/env python3
"""Desktop notification when a coding agent finishes or needs you.

Agent mode (hooks):  notify.py --agent claude < payload.json
                     notify.py --agent codex '<payload json>'
Direct mode:         notify.py --title "Build done" --message "All green"
Check the setup:     notify.py --test

Backends: Windows toast (WSL), osascript (macOS), notify-send (Linux).
Hooks must never disturb the agent, so agent mode always exits 0, prints nothing
and sends from a detached process. --test waits and reports errors.

AGENT_NOTIFY_PREVIEW=0 leaves the agent's text out of the notification.
"""

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape

MAX_BODY = 180
MAX_DETAILS = 600  # Windows rejects toasts over 5 KB
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
# Windows only shows toasts sent under the ID of an installed app.
APP_TERMINAL = "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"
APP_POWERSHELL = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "opencode": "opencode"}


def shorten(text):
    text = " ".join(str(text or "").split())
    # Control characters are invalid in the toast XML and useless elsewhere.
    text = "".join(c for c in text if c.isprintable())
    return text if len(text) <= MAX_BODY else text[: MAX_BODY - 1] + "…"


def plain(text):
    """Drop the Markdown syntax that a notification would show literally."""
    text = str(text or "")
    text = re.sub(r"^\s*(```.*|[|:\s-]*-{3}[|:\s-]*)$", "", text, flags=re.M)  # fences, rules
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^(\s*)[-*]\s+", r"\1• ", text, flags=re.M)
    text = re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", text)
    return text.replace("**", "").replace("`", "").strip()


def split_details(text):
    """Split text into the always visible summary and the smaller text below it."""
    lines = [" ".join("".join(c for c in l if c.isprintable() or c == "\t").split()) for l in text.splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        return "", ""
    summary = lines.pop(0)
    if len(summary) > MAX_BODY:
        cut = summary.rfind(" ", 0, MAX_BODY)
        cut = cut if cut > 0 else MAX_BODY - 1
        lines.insert(0, "…" + summary[cut:].strip())
        summary = summary[:cut] + "…"
    details = "\n".join(lines)
    if len(details) > MAX_DETAILS:
        details = details[: MAX_DETAILS - 1] + "…"
    return summary, details


def describe(agent, payload):
    """Turn an agent's hook payload into (title, body, key), or None to stay quiet.

    key identifies the session: a newer toast replaces the previous one with the same key.
    """
    name = AGENT_NAMES.get(agent, agent)
    event = payload.get("hook_event_name") or payload.get("type") or ""
    cwd = payload.get("cwd") or os.getcwd()
    project = os.path.basename(cwd.rstrip("/")) or cwd
    key = str(payload.get("session_id") or payload.get("thread-id") or cwd)

    if event == "Notification":
        state, text = "needs you", payload.get("message")
    elif event == "StopFailure":
        state = "stopped on an error"
        text = payload.get("last_assistant_message") or payload.get("error")
    else:
        # Stop also fires when the turn ends while subagents or shells are still running.
        running = [
            t for t in payload.get("background_tasks") or []
            if t.get("status") not in ("completed", "failed", "killed", "stopped")
        ]
        state = "finished its turn, background work running" if running else "finished"
        text = (
            payload.get("last_assistant_message")
            or payload.get("last-assistant-message")
            or payload.get("prompt_response")
        )

    if os.environ.get("AGENT_NOTIFY_PREVIEW") == "0":
        text = ""
    return f"{name} {state} · {project}", plain(text), key


def session_title(payload):
    """The title Claude Code gives the terminal tab, or "" if unknown."""
    titles = {}
    try:
        with open(payload.get("transcript_path") or "", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '-title"' in line[:60]:
                    record = json.loads(line)
                    titles[record.get("type")] = record.get("customTitle") or record.get("aiTitle")
    except (OSError, ValueError):
        pass
    return titles.get("custom-title") or titles.get("ai-title") or ""


def skip_if_watching(tab_title):
    """PowerShell that exits when the focused window is Windows Terminal showing that tab.

    Any doubt (other terminal, other tab, unknown title) means notify.
    """
    if not tab_title:
        return ""
    data = base64.b64encode(tab_title.encode()).decode()
    return f"""
try {{
    Add-Type -Namespace AgentNotify -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n);
'@
    $window = [AgentNotify.Win]::GetForegroundWindow()
    $id = 0
    $null = [AgentNotify.Win]::GetWindowThreadProcessId($window, [ref]$id)
    $text = New-Object Text.StringBuilder 1024
    $null = [AgentNotify.Win]::GetWindowText($window, $text, 1024)
    # Claude Code puts a status symbol before the title.
    $symbol = '^[^\\p{{L}}\\p{{N}}]+'
    $shown = $text.ToString() -replace $symbol, ''
    $mine = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data}')) -replace $symbol, ''
    if ($mine -and $shown.Trim() -ceq $mine.Trim() -and (Get-Process -Id $id).ProcessName -eq 'WindowsTerminal') {{ exit 0 }}
}} catch {{ }}
"""


def toast_xml(title, body):
    summary, details = split_details(body)
    # A group may hold more lines than plain text; Windows can collapse it in the panel.
    group = (
        '<group><subgroup><text hint-style="captionSubtle" hint-wrap="true">'
        f"{escape(details)}</text></subgroup></group>"
        if details
        else ""
    )
    return (
        '<toast><visual><binding template="ToastGeneric">'
        f"<text>{escape(title)}</text><text>{escape(summary)}</text>{group}"
        "</binding></visual><actions>"
        '<action activationType="system" arguments="dismiss" content="Dismiss"/>'
        "</actions></toast>"
    )


def windows_script(title, body, key, tab_title=""):
    # Base64 keeps agent-written text out of PowerShell's parser.
    data = base64.b64encode(toast_xml(title, body).encode()).decode()
    app = APP_TERMINAL if os.environ.get("WT_SESSION") else APP_POWERSHELL
    tag = hashlib.sha256(key.encode()).hexdigest()[:16]
    return f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
{skip_if_watching(tab_title)}
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data}')))
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$toast.Tag = '{tag}'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show($toast)
"""


def command(title, body, key, tab_title=""):
    if platform.system() == "Darwin":
        # Text goes in as argv, so it is never parsed as AppleScript.
        script = (
            "on run argv\n"
            "display notification (item 2 of argv) with title (item 1 of argv)\n"
            "end run"
        )
        return ["osascript", "-e", script, title, shorten(body)]
    if "microsoft" in platform.release().lower():
        encoded = base64.b64encode(windows_script(title, body, key, tab_title).encode("utf-16-le")).decode()
        exe = shutil.which("powershell.exe") or POWERSHELL
        return [exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    # Notification servers may render the body as markup.
    return ["notify-send", "--app-name=agent-notify", "--", title, escape(shorten(body))]


def send(title, body, key, wait, tab_title=""):
    cmd = command(title, body, key, tab_title)
    if wait:
        return subprocess.run(cmd, timeout=30).returncode
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Desktop notifications for coding agents.")
    parser.add_argument("--agent", help="read that agent's hook payload (argument or stdin)")
    parser.add_argument("--title", default="Agent notify")
    parser.add_argument("--message", default="")
    parser.add_argument("--test", action="store_true", help="send a test and report errors")
    parser.add_argument("payload", nargs="?")
    args = parser.parse_args(argv)

    if args.agent:
        try:
            payload = json.loads(args.payload or sys.stdin.read())
            send(*describe(args.agent, payload), wait=False, tab_title=session_title(payload))
        except Exception:  # a broken notification must not break the agent
            pass
        return 0

    message = args.message or ("Notifications work." if args.test else "")
    try:
        return send(args.title, message, args.title, wait=True)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"agent-notify: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
