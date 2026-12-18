# agent-wsl-notify

Desktop notification when a coding agent finishes, fails, or needs you.
Windows toast from WSL, Notification Center on macOS, `notify-send` on Linux.
Needs only `python3` (plus `notify-send`, package `libnotify-bin`, on native Linux).

![Windows toast: "Claude finished" with the session name, the first paragraph of the reply, and a Dismiss button](docs/windows-toast.png)

Check that notifications reach your desktop, from a clone of this repo:

```bash
python3 scripts/notify.py --test
```

## Claude Code

```bash
claude plugin marketplace add thomasrosales/agent-wsl-notify
claude plugin install agent-wsl-notify@agent-wsl-notify
```

Then `/reload-plugins`, or start a new session. Notifies on:

- `Stop`: Claude finished. The title says so if background work is still running.
- `StopFailure`: the turn ended on an API error (rate limit, auth...).
- `Notification`: Claude waits for a permission or an answer.

Subagents finishing do not notify. On Windows the notification shows the first paragraph of the message and a Dismiss button.
A new one replaces the previous one of the same session.

On Windows the notification comes from "Claude · <session>" with Claude's icon, not from the terminal.
`<session>` is the name given with `--name` or `/rename`, else the agent given with `--agent`; with neither,
the header is just "Claude". Each session's notifications are grouped. To do that it copies the icon to `%LOCALAPPDATA%\agent-notify\`
and registers one `AgentNotify.claude.<id>` per session under `HKCU\Software\Classes\AppUserModelId`;
entries unused for 7 days are removed. Elsewhere `<session>` ends the title. Clicking the notification only closes it.

### Only when you are not watching

On Windows Terminal, nothing is shown if the focused window is already on that session's tab.
Another app, another tab or another terminal program still notifies. The tab is recognised by its
title, so two open sessions with the same name count as the same tab.

macOS, Linux and the other agents always notify.

## Other agents

Clone the repo first; the examples below assume `~/agent-wsl-notify`:

```bash
git clone git@github.com:thomasrosales/agent-wsl-notify.git ~/agent-wsl-notify
```

### Codex

`~/.codex/config.toml`, at the top level (before any `[table]`):

```toml
notify = ["python3", "/home/YOU/agent-wsl-notify/scripts/notify.py", "--agent", "codex"]
```

### opencode

```bash
mkdir -p ~/.config/opencode/plugins
ln -s ~/agent-wsl-notify/opencode/agent-notify.js ~/.config/opencode/plugins/
```

### Gemini CLI

`~/.gemini/settings.json`:

```json
{
  "hooks": {
    "AfterAgent": [
      { "hooks": [{ "name": "agent-notify", "type": "command", "command": "python3 ~/agent-wsl-notify/scripts/notify.py --agent gemini", "timeout": 5000 }] }
    ]
  }
}
```

### Icons

An agent with an icon at `icons/<agent>.png` (the name given to `--agent`) gets its own name and icon
in Windows notifications, and the icon on Linux. Add a PNG there, and the display name to `AGENT_NAMES`
in `scripts/notify.py`, to do the same for Codex, Gemini or opencode. Agents without an icon notify as the terminal.

### Anything else

```bash
make build; python3 ~/agent-wsl-notify/scripts/notify.py --title "Build done" --message "exit $?"
```

## Privacy

The notification shows the start of the agent's last message. Set `AGENT_NOTIFY_PREVIEW=0` to show only the title.

## Tests

```bash
python3 -m unittest discover tests
```

## License

[MIT](LICENSE)
