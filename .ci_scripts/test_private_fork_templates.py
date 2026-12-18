"""Offline tests that the private-fork templates hold no private values and render to valid shell and YAML."""

from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
import unittest

from private_fork_test_support import TEMPLATES
from tracked_skills import is_stray
from yaml_lite_test_support import yaml_lite

SAMPLES = {
    "{{UPSTREAM_URL}}": "https://public.example/owner/dotagents.git",
    "{{PUBLIC_REMOTE}}": "origin",
    "{{PRIVATE_REMOTE}}": "priv",
    "{{PRIVATE_BRANCH}}": "priv",
    "{{MIRROR_BRANCH}}": "main",
}
# A URL with a host, an email address or user@host, and a bare domain name.
FORBIDDEN = {
    "URL": re.compile(r"[a-z][a-z0-9+.-]*://[^\s/\"'{}]+", re.IGNORECASE),
    "email or user@host": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE),
    "domain": re.compile(r"\b[\w-]+\.(?:com|org|net|io|dev|app|cloud|co|me|example)\b", re.IGNORECASE),
}
SHELL_FILES = ("guard-public-push.sh", "hooks/pre-push")
SCHEDULE_SAMPLES = {
    "{{LABEL}}": "com.dotagents.private-fork-sync.0123456789ab",
    "{{SCRIPT}}": "/home/me/.agents/scripts/private_fork_sync.sh",
    "{{PATH}}": "/usr/bin:/bin",
    "{{HOUR}}": "07",
    "{{MINUTE}}": "30",
    "{{LOG}}": "/home/me/Library/Logs/dotagents-private-fork-sync.0123456789ab.log",
}


def render(text: str) -> str:
    """Fill the setup placeholders with sample values."""
    for placeholder, value in SAMPLES.items():
        text = text.replace(placeholder, value)
    return text


class TemplatesTest(unittest.TestCase):
    """The templates hold no private values and render to valid files."""

    def test_no_template_holds_a_host_user_or_email(self) -> None:
        files = [path for path in TEMPLATES.rglob("*") if path.is_file() and not is_stray(path)]
        self.assertGreaterEqual(len(files), 6)
        for path in files:
            text = path.read_text(encoding="utf-8")
            for kind, pattern in FORBIDDEN.items():
                with self.subTest(path=path.name, kind=kind):
                    self.assertEqual(pattern.findall(text), [])

    def test_the_patterns_catch_private_values(self) -> None:
        sample = "push to https://git.host.example/x and mail someone@corp.example on code.org"
        self.assertTrue(all(pattern.search(sample) for pattern in FORBIDDEN.values()))

    def test_pipeline_renders_to_yaml(self) -> None:
        text = render((TEMPLATES / "gitlab" / "private-ci.yml.tmpl").read_text(encoding="utf-8"))
        self.assertNotIn("{{", text)
        data = yaml_lite.loads(text)
        self.assertEqual(data["variables"]["UPSTREAM_URL"], SAMPLES["{{UPSTREAM_URL}}"])
        self.assertIn("guard:no-public-push", data)
        self.assertIn("bash scripts/private_fork_sync.sh --runner gitlab", data["sync-upstream"]["script"])
        trigger = data["sync-upstream"]["script"][-1]
        self.assertIn("trigger/pipeline", trigger)
        self.assertIn("CI_JOB_TOKEN", trigger)
        self.assertNotIn("just", " ".join(data["sync-upstream"]["script"] + data["sync-upstream"]["before_script"]))

    def test_github_workflow_renders_to_yaml(self) -> None:
        text = render((TEMPLATES / "github" / "private-fork-sync.yml.tmpl").read_text(encoding="utf-8"))
        self.assertEqual(re.findall(r"(?<!\$)\{\{[^}]*\}\}", text), [])
        data = yaml_lite.loads(text)
        self.assertEqual(set(data["on"]), {"schedule", "workflow_dispatch"})
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertEqual(data["concurrency"]["cancel-in-progress"], False)
        checkout, sync = data["jobs"]["sync-upstream"]["steps"]
        self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
        self.assertEqual(checkout["with"]["persist-credentials"], False)
        self.assertEqual(sync["run"], "bash scripts/private_fork_sync.sh --runner github")
        self.assertEqual(sync["env"]["UPSTREAM_URL"], SAMPLES["{{UPSTREAM_URL}}"])
        self.assertEqual(sync["env"]["SYNC_TOKEN"], "${{ secrets.SYNC_TOKEN }}")

    @unittest.skipUnless(shutil.which("bash") and shutil.which("sh"), "needs bash and sh")
    def test_shell_templates_render_to_valid_shell(self) -> None:
        for name in SHELL_FILES:
            path = TEMPLATES / name
            shell = "sh" if path.read_text(encoding="utf-8").startswith("#!/bin/sh") else "bash"
            with self.subTest(name=name):
                result = subprocess.run([shell, "-n"], input=render(path.read_text(encoding="utf-8")),
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_schedule_templates_render_with_every_placeholder_filled(self) -> None:
        texts = {}
        for path in sorted((TEMPLATES / "schedule").glob("*.tmpl")):
            text = path.read_text(encoding="utf-8")
            for placeholder, value in SCHEDULE_SAMPLES.items():
                text = text.replace(placeholder, value)
            self.assertNotIn("{{", text, path.name)
            texts[path.name] = text
        plist = plistlib.loads(texts["launchd.plist.tmpl"].encode("utf-8"))
        self.assertEqual(plist["ProgramArguments"][1:], [SCHEDULE_SAMPLES["{{SCRIPT}}"], "--runner", "local", "run"])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 7, "Minute": 30})
        self.assertEqual(plist["EnvironmentVariables"]["DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED"], "1")
        self.assertIn("--runner local run", texts["systemd.service.tmpl"])
        self.assertIn("DOTAGENTS_PRIVATE_FORK_SYNC_SCHEDULED=1", texts["systemd.service.tmpl"])
        self.assertIn("OnCalendar=*-*-* 07:30:00", texts["systemd.timer.tmpl"])
        self.assertIn("Persistent=true", texts["systemd.timer.tmpl"])

    def test_guide_renders_without_placeholders(self) -> None:
        text = render((TEMPLATES / "PRIVATE.md.tmpl").read_text(encoding="utf-8"))
        self.assertNotIn("{{", text)


if __name__ == "__main__":
    unittest.main()
