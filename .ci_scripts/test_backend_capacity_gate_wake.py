#!/usr/bin/env python3
"""Tests for the local-vs-cloud agent entry rule, notional gate, launch templates, and wake lines."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, time, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib
from scratch_env import make_temp_dir

backend_usage = lib("backend_usage")
backends = lib("backends")
command_gen = lib("command_gen")
fleet_agents = lib("fleet_agents")
herdr = lib("herdr")
notional_gate = lib("notional_gate")
policy = lib("policy")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
SeatView = backends.SeatView

REGISTRY = [
    {
        "name": "gpu-a",
        "type": "local",
        "endpoint": "http://gpu-a.example:8080",
        "models": ["m1"],
        "lanes": 4,
        "status": "available",
        "load": {"kind": "prometheus", "path": "/metrics", "metric": "req"},
        "lane_limits": [{"holder": "alpha", "lanes": 3, "ruling": "log:1"}],
    },
    {
        "name": "gpu-b",
        "type": "local",
        "endpoint": "http://gpu-b.example:11434",
        "models": ["m2"],
        "lanes": 2,
        "status": "available",
        "load": {"kind": "ollama_ps", "path": "/api/ps"},
        "lane_limits": [{"holder": "alpha", "lanes": 2, "ruling": "log:1"}],
    },
    {
        "name": "example-cloud",
        "type": "cloud",
        "lanes": 6,
        "status": "available",
        "notes": "Slow in the early afternoon.",
        "lane_limits": [{"holder": "alpha", "lanes": 4, "ruling": "log:2"}],
    },
]


class LocalBackendClassificationTests(unittest.TestCase):
    def test_only_readable_local_entry_counts_as_local(self) -> None:
        self.assertEqual(backends.local_backend({"backend": "gpu-a"}, REGISTRY), "gpu-a")
        self.assertIsNone(backends.local_backend({"backend": "example-cloud"}, REGISTRY))
        self.assertIsNone(backends.local_backend({"backend": "missing"}, REGISTRY))
        self.assertIsNone(backends.local_backend({"backend": "gpu-a"}, None))
        self.assertIsNone(backends.local_backend({"kind": "pi"}, REGISTRY))

    def test_wake_and_usage_classify_local_and_cloud_through_local_backend(self) -> None:
        called: list[str] = []
        orig = backends.local_backend

        def spy(entry: object, registry: object) -> str | None:
            called.append(str(entry.get("backend")) if isinstance(entry, dict) else "")
            return orig(entry, registry)

        reg = [
            {"name": "gpu-a", "type": "local", "endpoint": "http://gpu-a.example:8080", "models": ["m1"],
             "lanes": 4, "status": "available", "load": {"kind": "prometheus", "path": "/metrics", "metric": "req"}},
            {"name": "example-cloud", "type": "cloud", "lanes": 6, "status": "available"},
        ]
        orig_fn = backends.local_backend
        backends.local_backend = spy
        try:
            backends.section(
                backends.Reading({}, "alpha", reg, [], {"loc": "gpu-a", "cld": "example-cloud"}),
                lambda _u, _t: b"req 1\n",
                self.fail,
            )
            with tempfile.TemporaryDirectory() as tmp:
                reg_file = Path(tmp) / "backends.yaml"
                reg_file.write_text(yamlio.dump_yaml({"backends": reg}), encoding="utf-8")
                backend_usage.render_usage(
                    [reg_file], [], {"XDG_CONFIG_HOME": tmp},
                    herdr=herdr.Herdr(lambda _a: json.dumps({"result": {"agents": []}})),
                    fetch=lambda _u, _t: b"req 1\n",
                )
        finally:
            backends.local_backend = orig_fn
        self.assertIn("gpu-a", called)
        self.assertIn("example-cloud", called)
        self.assertGreaterEqual(len(called), 4)


class NotionalGateClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_temp_dir(self)
        self.env = dict(NO_XDG_ENV)
        self.policy = copy.deepcopy(policy.DEFAULT_POLICY)
        self.policy["captains"] = [policy.new_captain("work_area", str(self.root), NO_XDG_ENV)]
        (self.root / "agents").mkdir(parents=True, exist_ok=True)
        (self.root / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({
                "agents": {
                    "local-worker": {"purpose": "local", "kind": "pi", "backend": "gpu-a"},
                    "cloud-worker": {"purpose": "cloud", "kind": "pi", "backend": "example-cloud"},
                    "missing-worker": {"purpose": "missing", "kind": "pi", "backend": "ghost"},
                    "unassigned-worker": {"purpose": "none", "kind": "pi"},
                }
            }),
            encoding="utf-8",
        )
        self.reg_path = self.root / "backends.yaml"
        self.reg_path.write_text(yamlio.dump_yaml({"backends": REGISTRY}), encoding="utf-8")

    def _gate(self, seat: str, reg_path: Path | None) -> notional_gate.Decision:
        io = notional_gate.GateIo(
            policy=self.policy,
            now=NOW,
            local_time=time(12, 0),
            entries=lambda: [],
            log_started=lambda: None,
            read_meter=lambda _pool: self.fail("should not read meter"),
            append=lambda _line: None,
            tasks=lambda: [],
            env=self.env,
            registry_path=reg_path,
        )
        return notional_gate.decide(io, notional_gate.Facts(seat=seat, kind="pi", model="m1", effort="low"))

    def test_gate_allows_only_readable_local_entry(self) -> None:
        self.assertTrue(self._gate("local-worker", self.reg_path).allowed)
        self.assertFalse(self._gate("cloud-worker", self.reg_path).allowed)
        self.assertFalse(self._gate("missing-worker", self.reg_path).allowed)
        self.assertFalse(self._gate("unassigned-worker", self.reg_path).allowed)
        # Unreadable or missing registry blocks local notional work.
        self.assertFalse(self._gate("local-worker", self.root / "does-not-exist.yaml").allowed)
        self.reg_path.write_text("backends: [bad\n", encoding="utf-8")
        self.assertFalse(self._gate("local-worker", self.reg_path).allowed)


class CloudBackendLaunchRuleTests(unittest.TestCase):
    def test_cloud_backend_needs_no_template_but_uses_one_when_present(self) -> None:
        no_tmpl = command_gen.Gen(
            name="Coder", herdr_name="coder", kind="claude", pane="%1", home="/w/coder",
            entry={"kind": "claude", "backend": "example-cloud"},
            spec={"setting_args": {"model": ["--model", "{model}"]}},
            session="", fresh=True, backend_is_local=False,
        )
        self.assertEqual(
            command_gen.start_lines(no_tmpl),
            ("herdr agent start coder --pane %1 --kind claude",),
        )
        with_tmpl = command_gen.Gen(
            name="Coder", herdr_name="coder", kind="pi", pane="%1", home="/w/coder",
            entry={"kind": "pi", "backend": "example-cloud"},
            spec={"setting_args": {"backend": ["--backend", "{backend}"]}},
            session="", fresh=True, backend_is_local=False,
        )
        self.assertEqual(
            command_gen.start_lines(with_tmpl),
            ("herdr agent start coder --pane %1 --kind pi -- --backend example-cloud",),
        )

    def test_fleet_agents_entry_add_accepts_cloud_backend_without_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg"
            reg_dir = cfg / "agent-fleet"
            reg_dir.mkdir(parents=True)
            (reg_dir / "backends.yaml").write_text(yamlio.dump_yaml({"backends": REGISTRY}), encoding="utf-8")
            (root / "agents").mkdir(parents=True, exist_ok=True)
            (root / "agents" / "fleet-config.yaml").write_text(
                "kinds:\n  claude:\n    setting_args:\n      model: [--model, '{model}']\n"
                "agents:\n  FleetCaptain:\n    purpose: Captain.\n    kind: claude\n",
                encoding="utf-8",
            )
            env = {"XDG_CONFIG_HOME": str(cfg), "XDG_STATE_HOME": str(root / "state"), "FLEET_MONITOR_FLEET": "alpha"}
            code, _, err = call_main(
                fleet_agents.main,
                ["entry", "add", "Reviewer", "--purpose", "Reviews code.", "--kind", "claude",
                 "--backend", "example-cloud", "--captain", "FleetCaptain"],
                lambda out, err: fleet_agents.Io(env=env, cwd=root, home=root, now=lambda: 1.0, out=out, err=err),
            )
            self.assertEqual(code, 0, err)
            # Local backend still requires a backend template on the kind.
            code, _, err = call_main(
                fleet_agents.main,
                ["entry", "add", "LocalBot", "--purpose", "Local.", "--kind", "claude",
                 "--backend", "gpu-a", "--captain", "FleetCaptain"],
                lambda out, err: fleet_agents.Io(env=env, cwd=root, home=root, now=lambda: 1.0, out=out, err=err),
            )
            self.assertEqual(code, 1)
            self.assertIn("no template for backend", err)


class WakeSectionTests(unittest.TestCase):
    def test_wake_lines_cover_local_ollama_cloud_over_limit_unassigned_and_omit_notes(self) -> None:
        seats = [
            SeatView("loc-1", "pi", "working"),
            SeatView("loc-2", "pi", "working"),
            SeatView("loc-3", "pi", "idle"),
            SeatView("oll-1", "pi", "working"),
            SeatView("cld-1", "claude", "working"),
            SeatView("cld-2", "claude", "working"),
            SeatView("cld-3", "claude", "working"),
            SeatView("cld-4", "claude", "working"),
            SeatView("cld-5", "claude", "working"),
            SeatView("free-1", "claude", "working"),
        ]
        assignments = {
            "loc-1": "gpu-a", "loc-2": "gpu-a", "loc-3": "gpu-a",
            "oll-1": "gpu-b",
            "cld-1": "example-cloud", "cld-2": "example-cloud", "cld-3": "example-cloud",
            "cld-4": "example-cloud", "cld-5": "example-cloud",
        }

        def fetch(url: str, _timeout: float) -> bytes:
            if url.endswith("/metrics"):
                return b"req 3\n"
            return b'{"models": [{"name": "a"}, {"name": "b"}]}'

        reading = backends.Reading({}, "alpha", REGISTRY, seats, assignments)
        lines = backends.section(reading, fetch, self.fail)
        self.assertEqual(lines, [
            backends.WAKE_HEADING,
            "  gpu-a: status available, load 3 of 4, agents 3 (2 working), limit 3, spare 1",
            "  gpu-b: status available, load unknown (2 models loaded), agents 1 (1 working), limit 2, spare 1",
            "  example-cloud: status available, agents 5 (5 working), limit 4 OVER LIMIT",
            "  unassigned: agents 1 (1 working)",
        ])
        self.assertNotIn("afternoon", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
