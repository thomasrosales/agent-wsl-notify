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
icons/<agent>.png, if present, is the notification's icon (Windows and Linux).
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
from pathlib import Path
from xml.sax.saxutils import escape

MAX_BODY = 180
MAX_SESSION = 60
APP_LIFETIME_DAYS = 7
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
# Windows only shows toasts sent under the ID of an installed app.
APP_TERMINAL = "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"
APP_POWERSHELL = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "opencode": "opencode"}
ICONS = Path(__file__).resolve().parent.parent / "icons"


def agent_icon(agent):
    """icons/<agent>.png, or None if that agent has no icon."""
    if not agent or not re.fullmatch(r"[a-z0-9_-]+", agent):
        return None
    icon = ICONS / f"{agent}.png"
    return icon if icon.is_file() else None


def ps_string(text):
    return "'" + str(text).replace("'", "''") + "'"


def with_session(title, session):
    session = shorten(session)[:MAX_SESSION]
    return f"{title} · {session}" if session else title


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


def first_paragraph(text):
    return next(filter(None, map(shorten, text.splitlines())), "")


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


NAME_RECORDS = {
    "custom-title": "customTitle",  # --name or /rename
    "ai-title": "aiTitle",  # generated after the first exchange
    "agent-name": "agentName",  # --name
    "agent-setting": "agentSetting",  # --agent
}


def session_names(payload):
    """The latest value of each NAME_RECORDS record in Claude Code's transcript."""
    names = {}
    try:
        with open(payload.get("transcript_path") or "", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if any(f'"type":"{kind}"' in line[:40] for kind in NAME_RECORDS):
                    record = json.loads(line)
                    kind = record.get("type")
                    names[kind] = record.get(NAME_RECORDS.get(kind, "")) or names.get(kind)
    except (OSError, ValueError, AttributeError):
        pass
    return names


def session_title(names):
    """The title Claude Code gives the terminal tab, or "" if unknown."""
    return names.get("custom-title") or names.get("ai-title") or ""


def session_label(names):
    """What names the session in the notification: its name, else its agent, else ""."""
    return names.get("custom-title") or names.get("agent-name") or names.get("agent-setting") or ""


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
    return (
        '<toast><visual><binding template="ToastGeneric">'
        f"<text>{escape(title)}</text><text>{escape(first_paragraph(body))}</text>"
        "</binding></visual><actions>"
        '<action activationType="system" arguments="dismiss" content="Dismiss"/>'
        "</actions></toast>"
    )


def register_app(agent, icon, key, session):
    """PowerShell that registers the session as a toast sender named "<Agent> · <session label>".

    Windows shows that name and the agent's icon in the toast header instead of the terminal's,
    and groups each session's toasts. One app per session, so they are pruned after
    APP_LIFETIME_DAYS unused. The icon is copied out of WSL because Windows reads it lazily,
    from its own disk.
    """
    distro = os.environ.get("WSL_DISTRO_NAME")
    if not icon or not distro:
        return None, ""
    source = f"\\\\wsl$\\{distro}" + str(icon).replace("/", "\\")
    app = f"AgentNotify.{agent}.{hashlib.sha256(key.encode()).hexdigest()[:12]}"
    return app, f"""
$icon = Join-Path $env:LOCALAPPDATA ('agent-notify\\' + {ps_string(agent)} + '.png')
$null = New-Item -ItemType Directory -Force (Split-Path $icon)
Copy-Item -LiteralPath {ps_string(source)} -Destination $icon -Force
$apps = 'HKCU:\\Software\\Classes\\AppUserModelId'
$cutoff = (Get-Date).AddDays(-{APP_LIFETIME_DAYS}).ToFileTimeUtc()
Get-ChildItem $apps | Where-Object {{ $_.PSChildName -like 'AgentNotify.*' -and $_.GetValue('LastUsed', 0) -lt $cutoff }} | Remove-Item -Recurse
$key = "$apps\\{app}"
$null = New-Item -Force $key
Set-ItemProperty $key DisplayName {ps_string(with_session(AGENT_NAMES.get(agent, agent), session))}
Set-ItemProperty $key IconUri $icon
$null = New-ItemProperty $key LastUsed -PropertyType QWord -Value (Get-Date).ToFileTimeUtc() -Force
"""


def windows_script(title, body, key, tab_title="", agent="", label=""):
    app, register = register_app(agent, agent_icon(agent), key, label)
    if not app:  # no header of our own: the session goes in the title
        app = APP_TERMINAL if os.environ.get("WT_SESSION") else APP_POWERSHELL
        title = with_session(title, label)
    # Base64 keeps agent-written text out of PowerShell's parser.
    data = base64.b64encode(toast_xml(title, body).encode()).decode()
    tag = hashlib.sha256(key.encode()).hexdigest()[:16]
    return f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
{skip_if_watching(tab_title)}
{register}
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data}')))
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$toast.Tag = '{tag}'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show($toast)
"""


def command(title, body, key, tab_title="", agent="", label=""):
    if platform.system() == "Darwin":
        # Text goes in as argv, so it is never parsed as AppleScript.
        script = (
            "on run argv\n"
            "display notification (item 2 of argv) with title (item 1 of argv)\n"
            "end run"
        )
        return ["osascript", "-e", script, with_session(title, label), shorten(body)]
    if "microsoft" in platform.release().lower():
        encoded = base64.b64encode(windows_script(title, body, key, tab_title, agent, label).encode("utf-16-le")).decode()
        exe = shutil.which("powershell.exe") or POWERSHELL
        return [exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    # Notification servers may render the body as markup.
    icon = agent_icon(agent)
    return ["notify-send", "--app-name=agent-notify", *([f"--icon={icon}"] if icon else []),
            "--", with_session(title, label), escape(shorten(body))]


def send(title, body, key, wait, tab_title="", agent="", label=""):
    cmd = command(title, body, key, tab_title, agent, label)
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
            names = session_names(payload)
            send(*describe(args.agent, payload), wait=False, tab_title=session_title(names),
                 agent=args.agent, label=session_label(names))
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
