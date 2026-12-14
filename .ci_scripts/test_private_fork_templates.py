"""Offline tests that the private-fork templates hold no private values and render to valid shell and YAML."""

from __future__ import annotations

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
SHELL_FILES = ("gitlab/sync-upstream.sh", "guard-public-push.sh", "hooks/pre-push")


def render(text: str) -> str:
    for placeholder, value in SAMPLES.items():
        text = text.replace(placeholder, value)
    return text


class TemplatesTest(unittest.TestCase):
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
        self.assertEqual(data["sync-upstream"]["script"], ["bash .private-fork/sync-upstream.sh"])

    @unittest.skipUnless(shutil.which("bash") and shutil.which("sh"), "needs bash and sh")
    def test_shell_templates_render_to_valid_shell(self) -> None:
        for name in SHELL_FILES:
            path = TEMPLATES / name
            shell = "sh" if path.read_text(encoding="utf-8").startswith("#!/bin/sh") else "bash"
            with self.subTest(name=name):
                result = subprocess.run([shell, "-n"], input=render(path.read_text(encoding="utf-8")),
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_guide_renders_without_placeholders(self) -> None:
        text = render((TEMPLATES / "PRIVATE.md.tmpl").read_text(encoding="utf-8"))
        self.assertNotIn("{{", text)


if __name__ == "__main__":
    unittest.main()
