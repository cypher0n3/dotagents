"""Backend Capacity: Allocation at Seat Start and Counting Use, offline checks."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib

backends = lib("backends")
allocation = lib("backend_allocation")


def backend(name="gpu-a", lanes=2, **extra):
    """Make a public placeholder registry entry."""
    return {"name": name, "type": "local", "lanes": lanes, "status": "available",
            "endpoint": "http://gpu.example:8080", "models": ["example"],
            "lane_limits": [{"holder": "alpha", "lanes": lanes}], **extra}


class AllocationTests(unittest.TestCase):
    """Selection, attribution, schema, and refusal contracts."""

    def test_balances_starts_and_ties_by_global_room_then_order(self):
        registry = [backend(), backend("gpu-b")]
        entry = {"backend": ["gpu-a", "gpu-b"]}
        self.assertEqual(allocation.choose(entry, registry, ["alpha"], {}, {}), "gpu-a")
        self.assertEqual(allocation.choose(entry, registry, ["alpha"], {"gpu-a": 1}, {"gpu-a": 1}), "gpu-b")
        registry[0]["lane_limits"] = [{"holder": "alpha", "lanes": 1, "agents": 2}]
        self.assertEqual(allocation.choose(entry, registry, ["alpha"], {}, {"gpu-a": 1}), "gpu-b")

    def test_full_refusal_names_allocation_live_and_quartermaster(self):
        with self.assertRaisesRegex(allocation.Refused, "gpu-a.*allocation 2.*live 2.*quartermaster") as caught:
            allocation.choose({"backend": "gpu-a"}, [backend()], ["alpha"], {"gpu-a": 2}, {"gpu-a": 2})
        self.assertEqual(caught.exception.exit_code, 3)

    def test_away_backend_and_relaunch_discount(self):
        with self.assertRaises(allocation.Refused):
            allocation.choose({"backend": "gpu-a"}, [backend(status="away")], ["alpha"], {}, {})
        self.assertEqual(allocation.choose({"backend": "gpu-a"}, [backend()], ["alpha"],
                                           {"gpu-a": 2}, {"gpu-a": 2}, current="gpu-a"), "gpu-a")

    def test_cloud_kinds_are_ambiguous_only_without_explicit_backend(self):
        registry = [{"name": "plan-a", "type": "cloud", "lanes": 1, "status": "available", "kinds": ["codex"]}]
        self.assertEqual(allocation.candidates({"kind": "codex"}, registry), ["plan-a"])
        registry.append({**registry[0], "name": "plan-b"})
        self.assertEqual(backends.registry_errors({"backends": registry}), [])
        with self.assertRaisesRegex(Exception, "backend.*plan-a.*plan-b"):
            allocation.candidates({"kind": "codex"}, registry)
        self.assertEqual(allocation.candidates({"kind": "codex", "backend": "plan-b"}, registry), ["plan-b"])

    def test_count_idle_and_working_once_with_unassigned(self):
        seats = [backends.SeatView("One", "codex", "idle"), backends.SeatView("Two", "codex", "working"),
                 backends.SeatView("Other", "pi", "idle")]
        self.assertEqual(allocation.count_live(seats, {"one": "gpu-a", "two": "gpu-a"}),
                         {"gpu-a": 2, None: 1})

    def test_registry_agents_and_local_kinds_validation(self):
        item = backend(lane_limits=[{"holder": "alpha", "lanes": 1, "agents": 3, "ruling": "example:1"}])
        self.assertEqual(backends.registry_errors({"backends": [item]}), [])
        item["lane_limits"][0]["agents"] = -1
        self.assertTrue(backends.registry_errors({"backends": [item]}))
        self.assertTrue(backends.registry_errors({"backends": [backend(kinds=["pi"])]}))


class AttributionTests(unittest.TestCase):
    """Attribution remains honest when external starts cannot identify a backend."""

    def test_implicit_accounts_and_unrecorded_multiple_backends(self):
        registry = [{"name": name, "type": "cloud", "lanes": 2, "status": "available", "kinds": ["codex"]}
                    for name in ("plan-a", "plan-b")]
        entries = {"Ambiguous": {"kind": "codex"}, "Multiple": {"backend": ["gpu-a", "gpu-b"]},
                   "Single": {"backend": "gpu-a"}, "None": {"kind": "pi"}}
        assigned = allocation.assignments(entries, registry, [], "alpha")
        self.assertEqual(assigned, {"single": "gpu-a"})
        self.assertIsNone(allocation.choose({"kind": "pi"}, registry, ["alpha"], {}, {}))
        with self.assertRaisesRegex(Exception, "not in the registry"):
            allocation.choose({"backend": "missing"}, registry, ["alpha"], {}, {})

    def test_first_matching_holder_sets_allocation_with_lanes_as_default(self):
        item = backend(lane_limits=[{"holder": "host", "lanes": 2, "agents": 3}, {"holder": "alpha", "lanes": 1}])
        self.assertEqual(allocation.allocation(item, ["host", "alpha"]), 3)
        self.assertEqual(allocation.allocation(item, ["alpha", "host"]), 1)
        self.assertEqual(allocation.names(None), [])

    def test_cloud_kind_matching_uses_the_entry_kinds_case_rule(self):
        registry = [{"name": "plan", "type": "cloud", "kinds": ["codex"]}]
        self.assertEqual(allocation.candidates({"kind": "CODEX"}, registry), ["plan"])

    def test_unassigned_agents_do_not_consume_a_backend_named_unassigned(self):
        seats = [backends.SeatView("One", "pi", "idle"), backends.SeatView("Two", "pi", "idle")]
        self.assertEqual(allocation.count_live(seats, {"one": "unassigned"}), {"unassigned": 1, None: 1})


if __name__ == "__main__":
    unittest.main()
