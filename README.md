# agent-wsl-notify

Desktop notification when a coding agent finishes, fails, or needs you.
Windows toast from WSL, Notification Center on macOS, `notify-send` on Linux.
Needs only `python3` (plus `notify-send`, package `libnotify-bin`, on native Linux).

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

Subagents finishing do not notify. On Windows the notification shows the first paragraph, then more of the message in smaller text, and a Dismiss button.
A new one replaces the previous one of the same session.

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
