import base64
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

SCRIPTS = Path(__file__).parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import notify  # noqa: E402

NASTY = """'; Start-Process calc; ' $(whoami) "x" <b>&</b> ñ 🎉"""


class Describe(unittest.TestCase):
    def test_finished(self):
        title, body, key = notify.describe(
            "claude",
            {"hook_event_name": "Stop", "cwd": "/x/proj", "session_id": "s", "last_assistant_message": "a\n b"},
        )
        self.assertEqual((title, body, key), ("Claude finished · proj", "a\n b", "s"))

    def test_only_running_background_tasks_count(self):
        def title(status):
            payload = {"hook_event_name": "Stop", "cwd": "/p", "background_tasks": [{"status": status}]}
            return notify.describe("claude", payload)[0]

        self.assertIn("background work running", title("running"))
        self.assertEqual(title("completed"), "Claude finished · p")

    def test_needs_you_and_error(self):
        title, body, _ = notify.describe("claude", {"hook_event_name": "Notification", "cwd": "/p", "message": "m"})
        self.assertEqual((title, body), ("Claude needs you · p", "m"))
        title, body, _ = notify.describe("claude", {"hook_event_name": "StopFailure", "cwd": "/p", "error": "rate_limit"})
        self.assertEqual((title, body), ("Claude stopped on an error · p", "rate_limit"))

    def test_codex_and_gemini_payloads(self):
        codex = {"type": "agent-turn-complete", "thread-id": "t", "cwd": "/p", "last-assistant-message": "hi"}
        self.assertEqual(notify.describe("codex", codex), ("Codex finished · p", "hi", "t"))
        gemini = {"hook_event_name": "AfterAgent", "session_id": "g", "cwd": "/p", "prompt_response": "yo"}
        self.assertEqual(notify.describe("gemini", gemini), ("Gemini finished · p", "yo", "g"))

    def test_preview_can_be_disabled(self):
        with mock.patch.dict(os.environ, {"AGENT_NOTIFY_PREVIEW": "0"}):
            self.assertEqual(notify.describe("claude", {"cwd": "/p", "last_assistant_message": "secret"})[1], "")


class SessionNames(unittest.TestCase):
    def names(self, *lines):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("\n".join(lines))
            f.flush()
            return notify.session_names({"transcript_path": f.name})

    AI = '{"type":"ai-title","aiTitle":"auto"}'
    AGENT = '{"type":"agent-setting","agentSetting":"orchestrator"}'

    def test_latest_custom_title_wins(self):
        names = self.names('{"type":"user"}', self.AI)
        self.assertEqual((notify.session_title(names), notify.session_label(names)), ("auto", ""))
        old, new = ('{"type":"custom-title","customTitle":"%s"}' % t for t in ("old", "new"))
        names = self.names(old, new, self.AI, self.AGENT)
        self.assertEqual((notify.session_title(names), notify.session_label(names)), ("new", "new"))

    def test_label_falls_back_to_the_agent_then_nothing(self):
        self.assertEqual(notify.session_label(self.names(self.AI, self.AGENT)), "orchestrator")
        self.assertEqual(notify.session_label(self.names(self.AI)), "")

    def test_unknown_title_never_skips(self):
        self.assertEqual(notify.session_title(self.names('{"type":"user"}')), "")
        self.assertEqual(notify.session_names({}), {})
        self.assertEqual(notify.skip_if_watching(""), "")


class Commands(unittest.TestCase):
    def command(self, system, release):
        with mock.patch("platform.system", return_value=system), mock.patch("platform.release", return_value=release):
            return notify.command("T", NASTY, "k")

    def test_windows_text_is_only_present_as_data(self):
        cmd = self.command("Linux", "5.15-microsoft-standard-WSL2")
        script = base64.b64decode(cmd[-1]).decode("utf-16-le")
        self.assertNotIn("calc", script)
        xml = base64.b64decode(re.search(r"FromBase64String\('([^']+)'\)", script)[1]).decode()
        self.assertEqual([t.text for t in ElementTree.fromstring(xml).iter("text")], ["T", NASTY])

    def test_toast_shows_only_the_first_paragraph(self):
        root = ElementTree.fromstring(notify.toast_xml("T", "\nDone.\n\none\ntwo"))
        self.assertEqual([t.text for t in root.iter("text")], ["T", "Done."])
        self.assertEqual(root.find("actions/action").get("arguments"), "dismiss")

    def test_long_text_is_cut_and_fits_windows_limit(self):
        self.assertEqual(len(notify.first_paragraph("a" * 500)), notify.MAX_BODY)
        for text in ("&" * 5000, "🎉" * 5000):
            self.assertLess(len(notify.toast_xml("T", text).encode()), 5000)  # Windows rejects toasts over 5 KB

    def test_markdown_is_removed(self):
        text = "## Hi\n**bold** `code` [link](https://x.y)\n- item\n|---|---|\n```py\nx = 2 * 3\n```"
        self.assertEqual([l for l in notify.plain(text).splitlines() if l], ["Hi", "bold code link", "• item", "x = 2 * 3"])

    def test_windows_header_is_the_agent_and_session(self):
        def script(agent, session="Fix login"):
            with mock.patch("platform.system", return_value="Linux"), \
                 mock.patch("platform.release", return_value="5.15-microsoft-standard-WSL2"), \
                 mock.patch.dict(os.environ, {"WSL_DISTRO_NAME": "Ubuntu", "WT_SESSION": "x"}):
                return base64.b64decode(notify.command("T", "b", "k", agent=agent, label=session)[-1]).decode("utf-16-le")

        def title(script):
            xml = base64.b64decode(re.search(r"LoadXml\(.*FromBase64String\('([^']+)'\)", script)[1]).decode()
            return next(ElementTree.fromstring(xml).iter("text")).text

        claude = script("claude")
        self.assertRegex(claude, r"CreateToastNotifier\('AgentNotify\.claude\.[0-9a-f]{12}'\)")
        self.assertIn("DisplayName 'Claude · Fix login'", claude)
        self.assertIn("\\\\wsl$\\Ubuntu\\", claude)
        self.assertEqual(title(claude), "T")
        self.assertIn("DisplayName 'Claude'", script("claude", ""))
        self.assertIn("DisplayName 'Claude · it''s'", script("claude", "it's"))
        for agent in ("nothing-here", "../claude", ""):
            other = script(agent)
            self.assertIn(f"CreateToastNotifier('{notify.APP_TERMINAL}')", other)
            self.assertEqual(title(other), "T · Fix login")

    def test_macos_text_is_argv(self):
        cmd = self.command("Darwin", "25")
        self.assertEqual(cmd[0], "osascript")
        self.assertEqual(cmd[-2:], ["T", NASTY])
        self.assertNotIn("calc", cmd[2])

    def test_linux(self):
        cmd = self.command("Linux", "6.8-generic")
        self.assertEqual(cmd[0], "notify-send")
        self.assertIn("&lt;b&gt;", cmd[-1])
        with mock.patch("platform.system", return_value="Linux"), mock.patch("platform.release", return_value="6.8"):
            cmd = notify.command("T", "b", "k", agent="claude")
        self.assertIn(f"--icon={notify.ICONS / 'claude.png'}", cmd)


class NeverDisturbsTheAgent(unittest.TestCase):
    def test_bad_payload_is_silent(self):
        for bad in ("", "not json", "[]"):
            run = subprocess.run(
                [sys.executable, SCRIPTS / "notify.py", "--agent", "claude"], input=bad, capture_output=True, text=True
            )
            self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
