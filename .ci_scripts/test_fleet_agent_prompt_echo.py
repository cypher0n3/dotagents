#!/usr/bin/env python3
"""The start echo and the quit line are found behind any shell prompt (R-FLEET-224)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib

trust = lib("trust")
kinds = lib("kinds")

OLD = "005b9866-3342-4877-b3f0-cf1446230aa8"
NEW = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
PROMPTS = ("", "$ ", "➜  name git:(branch) ", "➜  name ", "user@host ~/src/app % ",
           "\ue0b0 ~/src/app \ue0b0 main !2 \ue0b0 3.12 \ue0b0 ", "[12:30] ~/src/app on main via v3.12 ❯ ")
NOT_PROMPTS = ("To continue this session, run ", "• Resume with: ", "$ man ", "me@host:~$ npm install -g ", "$ my-")


class PromptEchoTests(unittest.TestCase):
    """Read recorded grok and codex histories directly; no herdr is involved."""

    def session(self, *history: str, kind: str = "grok", started: str | None = None) -> str:
        spec = kinds.load_kinds(None)[kind]
        return trust.session_after_exit(spec, {"kind": kind}, list(history), None, started=started)

    def test_fresh_echo_is_found_after_any_prompt(self) -> None:
        for prompt in PROMPTS:
            for started in ("", None):
                with self.subTest(prompt=prompt, started=started):
                    self.assertEqual(self.session(f"grok --resume {OLD}", f"{prompt}grok --trust ",
                                                  f"grok --resume {NEW}", started=started), NEW)

    def test_resume_echo_is_found_after_any_prompt(self) -> None:
        for prompt in PROMPTS:
            echo = f"{prompt}grok --trust --resume {OLD}"
            with self.subTest(prompt=prompt):
                self.assertEqual(self.session(f"grok --resume {NEW}", echo, started=OLD), OLD)
                self.assertEqual(self.session(echo, f"grok --resume {NEW}", started=OLD), NEW)
                self.assertEqual(self.session(echo, f"grok --resume {NEW}"), NEW)

    def test_quit_line_is_found_after_any_prompt(self) -> None:
        for prompt in PROMPTS:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.session("$ grok --trust", f"{prompt}grok --resume {NEW}", started=""), NEW)

    def test_the_last_echo_behind_a_prompt_is_the_anchor(self) -> None:
        prompt = "➜  name git:(branch) "
        self.assertEqual(self.session(f"{prompt}grok --trust", f"grok --resume {OLD}", f"{prompt}grok --trust",
                                      started=""), "")

    def test_text_that_is_no_prompt_does_not_make_an_echo(self) -> None:
        for text in NOT_PROMPTS:
            with self.subTest(text=text):
                self.assertEqual(self.session("$ codex", f"codex resume {NEW}", f"{text}codex", kind="codex",
                                              started=""), NEW)

    def test_a_sentence_that_ends_in_the_quit_line_is_not_the_anchor(self) -> None:
        self.assertEqual(self.session("➜  name codex", f"To continue this session, run codex resume {NEW}",
                                      kind="codex"), NEW)

    def test_a_longer_command_behind_a_prompt_is_not_an_echo(self) -> None:
        self.assertEqual(self.session("➜  name codex --help", f"codex resume {NEW}", kind="codex", started=""), "")


if __name__ == "__main__":
    unittest.main()
