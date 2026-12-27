"""Shared fixture for the fleet_search tests: offline fleets of decision, work log, board, and inbox files."""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from agent_fleet_test_support import call_main, lib
from scratch_env import make_temp_dir

policy = lib("policy")
search_cli = lib("search_cli")
yaml_lite = lib("yamlio").yaml_lite
yamlio = lib("yamlio")


class SearchWorld(unittest.TestCase):
    """Fleets built under a temporary base; holds no tests of its own."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.home = self.base / "home"
        self.config = self.base / "cfg"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config),
                    "XDG_DATA_HOME": str(self.base / "data"), "XDG_STATE_HOME": str(self.base / "state")}
        self.cwd = self.base
        self.saved_to: Path | None = None

    def fleet(self, name: str, todos: str = "", policy_file: bool = True) -> Path:
        """Create the fleet's work root with agents, empty records, and, by default, a policy; return the root."""
        root = self.base / name
        text = f'fleet: "{name}"\nagents:\n  Captain:\n    purpose: Leads.\n    kind: codex\n' \
               '  coder:\n    purpose: Builds.\n    kind: codex\n'
        for agent in ("captain", "coder"):
            for folder in ("", "read", "dead"):
                (root / "agents" / agent / "_inbox" / folder).mkdir(parents=True, exist_ok=True)
        (root / "agents" / "fleet-config.yaml").write_text(text, encoding="utf-8")
        if policy_file:
            data = copy.deepcopy(policy.DEFAULT_POLICY)
            data["captains"] = [{"name": "captain", "work_area": str(root), "inbox": str(root / "i"),
                                 "workspace_id": "w1", "worker_workspace_id": "w1"}]
            if todos:
                data["work"]["todos"] = todos
            target = self.config / "agent-fleet" / "fleets" / name / "policy.yaml"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(yamlio.dump_yaml(policy.with_defaults(data)), encoding="utf-8")
        return root

    def write(self, path: Path, data: object) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml_lite.dumps(data), encoding="utf-8")
        return path

    def decisions(self, root: Path, open_cards: list[dict], answered: list[dict] | None = None) -> Path:
        """Write the fleet's decision log; a card is given by its fields."""
        return self.write(root / "agents" / "_data" / "decisions.yaml",
                          {"open": [self.card(card) for card in open_cards],
                           "answered": [self.card(card) for card in answered or []]})

    @staticmethod
    def card(fields: dict) -> dict:
        return {"type": "decision", "status": "open", "created": "2026-12-01T10:00:00Z", **fields}

    def board(self, root: Path, tasks: list[dict], name: str = "agents/_data/todos.yaml") -> Path:
        return self.write(root / name, {"todos": tasks})

    def day(self, root: Path, date: str, entries: list[dict], code: str = "usnyc") -> Path:
        """Write one work log day file; an entry is given by its fields and numbered in order."""
        numbered = [{"id": number, "kind": "done", "created": f"{date}T09:00:00-05:00", **entry}
                    for number, entry in enumerate(entries, 1)]
        return self.write(root / "agents" / "_data" / "worklog" / f"{date[:7]}-{code}" / f"{date}.yaml",
                          {"meta": {"id": date, "timezone": "America/New_York"}, "entries": numbered})

    def message(self, root: Path, agent: str, stem: str, text: str, *, folder: str = "",
                sent: str = "2026-12-05T10:00:00Z", subject: str = "") -> Path:
        """Write one message file in the agent's inbox, or its read/ or dead/ folder, as `agent_mail.py` would."""
        fields = {"from": "captain", "to": agent, "sent": sent, "subject": subject}
        head = "".join(f'{key}: "{value}"\n' for key, value in fields.items() if value)
        path = root / "agents" / agent / "_inbox" / folder / f"{stem}.md"
        path.write_text(f"---\n{head}---\n{text}\n", encoding="utf-8")
        return path

    def search(self, *argv: str, cwd: Path | None = None, env: dict | None = None) -> tuple[int, dict, str]:
        """Run fleet_search in the given directory; return the exit code, the parsed output, and stderr.

        Output over 200 lines is saved to a file and its path printed, so that file is read instead.
        """
        code, out, err = call_main(search_cli.main, list(argv), lambda stdout, stderr: search_cli.Io(
            env=env if env is not None else self.env, cwd=cwd or self.cwd, out=stdout, err=stderr))
        self.saved_to = None
        if out.startswith("Output: "):
            self.saved_to = Path(out.splitlines()[0].split(" saved to ", 1)[1])
            out = self.saved_to.read_text(encoding="utf-8")
        return code, (yaml_lite.loads(out) if out.strip() else {}), err

    def ok(self, *argv: str, cwd: Path | None = None, env: dict | None = None) -> dict:
        code, document, err = self.search(*argv, cwd=cwd, env=env)
        self.assertEqual(code, 0, err)
        return document

    @staticmethod
    def ids(document: dict) -> list[str]:
        return [f"{hit['source']}:{hit['id']}" for hit in document["hits"]]
