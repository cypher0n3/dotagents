"""Backend Capacity: wakes use recorded backend choices and implicit cloud-kind attribution."""

from __future__ import annotations

from agent_fleet_test_support import lib
from fleet_daemon_test_support import DaemonCase
from test_backend_allocation import backend

yamlio = lib("yamlio")
backend_seats = lib("backend_seats")


class AllocationWakeTests(DaemonCase):
    """Exercise real daemon ticks with fake herdr and disposable allocation records."""

    def configure(self, entry: dict, registry: list[dict]) -> None:
        """Write the worker entry and placeholder backend registry."""
        entries = {"captain": {"purpose": "dispatch", "kind": "pi"},
                   "coder": {"purpose": "code", "kind": "pi", **entry}}
        path = self.root / "agents" / "fleet-config.yaml"
        path.write_text(yamlio.dump_yaml({"agents": entries}), encoding="utf-8")
        self.registry_file.write_text(yamlio.dump_yaml({"backends": registry}), encoding="utf-8")

    def local_registry(self) -> list[dict]:
        """Return two backends with a fleet share each."""
        return [backend(name, lane_limits=[{"holder": "alpha", "lanes": 1, "ruling": "example:1"}])
                for name in ("gpu-a", "gpu-b")]

    def test_wake_counts_a_multi_backend_agent_on_its_recorded_backend(self):
        self.configure({"backend": ["gpu-a", "gpu-b"]}, self.local_registry())
        path = backend_seats.record_path(self.world.env, self.world.home)
        path.parent.mkdir(parents=True)
        row = {"fleet": "alpha", "agent": "coder", "backend": "gpu-b", "started_at": "2026-12-12T12:00:00Z"}
        path.write_text(yamlio.dump_yaml({"seats": [row]}), encoding="utf-8")
        code, error = self.run_ticks()
        self.assertEqual(code, 0, error)
        text = self.wake_text()
        self.assertIn("gpu-a: status available, load unknown, agents 0 (0 working)", text)
        self.assertIn("gpu-b: status available, load unknown, agents 1 (0 working)", text)
        self.assertNotIn("unassigned:", text)

    def test_wake_counts_an_implicit_cloud_kind(self):
        self.configure({}, [{"name": "plan", "type": "cloud", "lanes": 2, "status": "available", "kinds": ["pi"],
                             "lane_limits": [{"holder": "alpha", "lanes": 1, "ruling": "example:1"}]}])
        code, error = self.run_ticks()
        self.assertEqual(code, 0, error)
        self.assertIn("plan: status available, agents 1 (0 working)", self.wake_text())
        self.assertNotIn("unassigned:", self.wake_text())

    def test_wake_marks_an_unrecorded_multi_backend_agent_unassigned(self):
        self.configure({"backend": ["gpu-a", "gpu-b"]}, self.local_registry())
        code, error = self.run_ticks()
        self.assertEqual(code, 0, error)
        self.assertIn("unassigned: agents 1 (0 working)", self.wake_text())
