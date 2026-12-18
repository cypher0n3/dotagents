#!/usr/bin/env python3
"""Tests for agent-entry backends, the backend registry, live load reads, and the wake's backend section."""

from __future__ import annotations

import copy
import http.server
import contextlib
import io
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, SKILL, call_main, lib

backends = lib("backends")
policy = lib("policy")
policy_cli = lib("policy_cli")
wakefile = lib("wakefile")
yamlio = lib("yamlio")
errors = lib("errors")

EXAMPLE = SKILL / "references" / "backend-registry-example.yaml"
SeatView = backends.SeatView
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
METRICS = (b"# HELP llamacpp:requests_processing Requests in flight.\n# TYPE llamacpp:requests_processing gauge\n"
           b"llamacpp:prompt_tokens_total 120\nllamacpp:requests_processing{slot=\"all\"} 3\n")


def registry(**changes: object) -> dict:
    """Return one valid backend registry with changes applied to its first backend."""
    backend = {"name": "gpu-a", "type": "local", "endpoint": "http://gpu-server-a.example:8080", "models": ["m1"],
               "lanes": 4, "status": "available", "load": {"kind": "prometheus", "path": "/metrics",
                                                           "metric": "llamacpp:requests_processing"},
               "lane_limits": [{"holder": "alpha", "lanes": 2, "ruling": "example-log:1"}]}
    backend.update(changes)
    return {"backends": [backend]}


class RegistrySchemaTests(unittest.TestCase):
    def test_the_public_example_is_valid_and_names_no_real_host(self) -> None:
        data = yamlio.plain(yamlio.load_yaml(EXAMPLE))
        self.assertEqual(backends.registry_errors(data), [])
        for backend in data["backends"]:
            if backend["type"] == "local":
                self.assertIn(".example", backend["endpoint"])

    def test_bad_input_is_refused(self) -> None:
        bad = {
            "not a mapping": ["gpu-a"],
            "unknown key": {"backends": [], "extra": 1},
            "bad name": registry(name="GPU A"),
            "no models": registry(models=[]),
            "zero lanes": registry(lanes=0),
            "bad status": registry(status="busy"),
            "bad load kind": registry(load={"kind": "vllm", "path": "/x"}),
            "no metric": registry(load={"kind": "prometheus", "path": "/metrics"}),
            "negative limit": registry(lane_limits=[{"holder": "alpha", "lanes": -1, "ruling": "log:1"}]),
            "bad ruling": registry(lane_limits=[{"holder": "alpha", "lanes": 1, "ruling": "because"}]),
            "duplicate holder": registry(lane_limits=[{"holder": "a", "lanes": 1, "ruling": "log:1"},
                                                      {"holder": "a", "lanes": 2, "ruling": "log:2"}]),
            "missing endpoint": {"backends": [{k: v for k, v in registry()["backends"][0].items()
                                               if k != "endpoint"}]},
        }
        for label, data in bad.items():
            with self.subTest(label):
                self.assertTrue(backends.registry_errors(data))
        twice = registry()
        twice["backends"].append(copy.deepcopy(twice["backends"][0]))
        self.assertIn("$.backends: names must be unique", backends.registry_errors(twice))

    def test_malformed_endpoints_are_refused(self) -> None:
        for endpoint in ("gpu-a:8080", "ftp://h.example", "http://", "http://h.example:99999", "http://h.example:x",
                         "http://h.example:0", "http://[::1"):
            with self.subTest(endpoint):
                self.assertTrue(backends.registry_errors(registry(endpoint=endpoint)))
        self.assertEqual(backends.registry_errors(registry(endpoint="https://h.example")), [])

    def test_limits_need_not_sum_to_lanes(self) -> None:
        ollama = {"kind": "ollama_ps", "path": "/api/ps"}
        data = registry(lane_limits=[{"holder": "a", "lanes": 9, "ruling": "log:1"}], load=ollama)
        self.assertEqual(backends.registry_errors(data), [])

    def test_load_registry_names_the_path_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "backends.yaml"
            path.write_text(yamlio.dump_yaml(registry(status="busy")), encoding="utf-8")
            with self.assertRaisesRegex(errors.FleetError, "invalid backend registry"):
                backends.load_registry(path)

    def test_registry_path_default_and_configured(self) -> None:
        env = {"XDG_CONFIG_HOME": "/cfg"}
        self.assertEqual(backends.registry_path({}, env), Path("/cfg/agent-fleet/backends.yaml"))
        self.assertEqual(backends.registry_path({"backends": {"registry": "/etc/b.yaml"}}, env), Path("/etc/b.yaml"))
        self.assertFalse(str(backends.registry_path({"backends": {"registry": "~/b.yaml"}}, env)).startswith("~"))

    def test_a_policy_path_in_an_old_fleet_folder_is_resolved_and_noted_only_once_its_new_place_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            named = Path(tmp) / "fleet-monitor" / "beta" / "local.yaml"
            moved = Path(tmp) / "agent-fleet" / "fleets" / "beta" / "local.yaml"
            named.parent.mkdir(parents=True)
            named.write_text("backends: []\n", encoding="utf-8")
            policy = {"backends": {"registry": str(named)}}
            err = io.StringIO()
            with contextlib.redirect_stderr(err), \
                    mock.patch.object(lib("paths"), "config_dir", side_effect=AssertionError("moved")):
                self.assertEqual(backends.registry_path(policy, env), named)
                self.assertEqual(err.getvalue(), "")
                moved.parent.mkdir(parents=True)
                named.rename(moved)
                self.assertEqual(backends.registry_path(policy, env), moved)
                self.assertEqual(backends.registry_path(policy, env), moved)
            self.assertEqual(err.getvalue(), f"Note: policy key backends.registry names {named}, an old path; "
                                             f"set it to {moved}\n")
            other = {"backends": {"registry": "/etc/b.yaml"}}
            self.assertEqual(backends.registry_path(other, env), Path("/etc/b.yaml"))


def _entry(backend: str | None = None) -> dict:
    item = {"purpose": "writes code", "kind": "pi"}
    if backend:
        item["backend"] = backend
    return item


class EntryReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = dict(NO_XDG_ENV)
        self.policy = {"captains": [{"work_area": str(self.root)}]}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, text: str) -> None:
        (self.root / "agents").mkdir(parents=True, exist_ok=True)
        (self.root / "agents" / "fleet-config.yaml").write_text(text, encoding="utf-8")

    def test_missing_file_is_an_error_and_the_agent_is_cloud(self) -> None:
        entries, error = backends.work_area_entries(self.env, str(self.root))
        self.assertEqual(entries, {})
        self.assertIn("no fleet-config.yaml", error or "")
        self.assertIsNone(backends.agent_backend(self.env, self.policy, "coder"))

    def test_invalid_file_is_named_and_the_agent_is_cloud(self) -> None:
        self.write("agents: []\n")
        _entries, error = backends.work_area_entries(self.env, str(self.root))
        self.assertIn("agents must be a mapping", error or "")
        self.assertIsNone(backends.agent_backend(self.env, self.policy, "coder"))

    def test_name_match_is_case_insensitive_and_no_backend_is_cloud(self) -> None:
        self.write(yamlio.dump_yaml({"agents": {"Coder": _entry("gpu-a"), "scribe": _entry()}}))
        reg = registry()["backends"]
        self.assertEqual(backends.agent_backend(self.env, self.policy, "coder", reg), "gpu-a")
        self.assertIsNone(backends.agent_backend(self.env, self.policy, "scribe", reg))
        self.assertIsNone(backends.agent_backend(self.env, self.policy, "other", reg))

    def test_empty_agents_is_not_an_error(self) -> None:
        self.write("agents: {}\n")
        entries, error = backends.work_area_entries(self.env, str(self.root))
        self.assertEqual((entries, error), ({}, None))

    def test_entry_backend_problems_names_each_unknown_backend_and_the_registry(self) -> None:
        path = Path("/cfg/backends.yaml")
        held = registry()["backends"]
        self.write(yamlio.dump_yaml({"agents": {"local-a": _entry("gpu-a")}}))
        self.assertEqual(backends.entry_backend_problems(self.policy, held, path, self.env), [])
        self.write(yamlio.dump_yaml({"agents": {"local-a": _entry("gpu-a"), "local-b": _entry("gpu-b")}}))
        self.assertEqual(backends.entry_backend_problems(self.policy, held, path, self.env),
                         ["local-b names backend gpu-b not in /cfg/backends.yaml"])


class LoadParsingTests(unittest.TestCase):
    def test_prometheus_reads_the_named_sample(self) -> None:
        self.assertEqual(backends.parse_prometheus(METRICS.decode(), "llamacpp:requests_processing"), 3.0)
        self.assertIsNone(backends.parse_prometheus(METRICS.decode(), "missing"))
        self.assertIsNone(backends.parse_prometheus("m NaNish\n", "m"))

    def test_non_finite_and_negative_values_are_load_unknown(self) -> None:
        for value in ("NaN", "+Inf", "-Inf", "-1", "inf"):
            with self.subTest(value):
                self.assertIsNone(backends.parse_prometheus(f"m {value}\n", "m"))
        self.assertEqual(backends.parse_prometheus("m 0\n", "m"), 0.0)

    def test_ollama_ps_counts_models(self) -> None:
        self.assertEqual(backends.parse_ollama_ps('{"models": [{"name": "a"}, {"name": "b"}]}'), 2)
        for body in ("not json", "[]", '{"models": 3}'):
            self.assertIsNone(backends.parse_ollama_ps(body))

    def test_read_load_with_an_injected_fetcher(self) -> None:
        calls = []

        def fetch(url: str, timeout: float) -> bytes:
            calls.append((url, timeout))
            return METRICS

        backend = registry(endpoint="http://h.example:1/")["backends"][0]
        self.assertEqual(backends.read_load(backend, fetch, 3), 3.0)
        self.assertEqual(calls, [("http://h.example:1/metrics", 3)])

    def test_a_bad_url_in_unvalidated_data_is_load_unknown(self) -> None:
        backend = registry(endpoint="http://h.example:99999")["backends"][0]
        self.assertIsNone(backends.read_load(backend, backends.fetch_url, 1))

    def test_every_failure_is_load_unknown(self) -> None:
        def failing(_url: str, _timeout: float) -> bytes:
            raise TimeoutError("timed out")

        backend = registry()["backends"][0]
        self.assertIsNone(backends.read_load(backend, failing, 3))
        self.assertIsNone(backends.read_load(backend, lambda _u, _t: b"\xff", 3))
        no_load = {key: value for key, value in backend.items() if key != "load"}
        self.assertIsNone(backends.read_load(no_load, failing, 3))


class StubHandler(http.server.BaseHTTPRequestHandler):
    release = threading.Event()

    def do_GET(self) -> None:  # the stdlib handler's method name
        if self.path == "/big":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"m 1\n" + b"#" * (2 * 1024 * 1024))
            return
        if self.path == "/trickle":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"m 1\n")
            for _ in range(20):
                if self.release.wait(0.05):
                    return
                self.wfile.write(b"# x\n")
                self.wfile.flush()
            return
        routes = {"/metrics": (200, METRICS), "/api/ps": (200, b'{"models": [{"name": "a"}]}')}
        if self.path == "/slow":
            self.release.wait(5)
            return
        status, body = routes.get(self.path, (404, b"no"))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


class FetchUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        StubHandler.release.clear()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        StubHandler.release.set()
        self.server.shutdown()
        self.server.server_close()

    def backend(self, kind: str, path: str) -> dict:
        metric = {"metric": "llamacpp:requests_processing"} if kind == "prometheus" else {}
        load = {"kind": kind, "path": path, **metric}
        return registry(endpoint=self.base, load=load)["backends"][0]

    def test_both_endpoint_kinds_over_http(self) -> None:
        self.assertEqual(backends.read_load(self.backend("prometheus", "/metrics"), backends.fetch_url, 2), 3.0)
        self.assertEqual(backends.read_load(self.backend("ollama_ps", "/api/ps"), backends.fetch_url, 2), 1)

    def test_non_success_and_timeout_are_load_unknown(self) -> None:
        self.assertIsNone(backends.read_load(self.backend("ollama_ps", "/nope"), backends.fetch_url, 2))
        self.assertIsNone(backends.read_load(self.backend("ollama_ps", "/slow"), backends.fetch_url, 0.2))

    def metric_backend(self, path: str) -> dict:
        backend = self.backend("prometheus", path)
        backend["load"]["metric"] = "m"
        return backend

    def test_a_body_over_the_cap_is_load_unknown(self) -> None:
        # The body starts with a valid sample, so only the cap makes this load unknown.
        self.assertIsNone(backends.read_load(self.metric_backend("/big"), backends.fetch_url, 5))

    def test_a_trickled_body_past_the_deadline_is_load_unknown(self) -> None:
        # Each chunk arrives well inside the per-read timeout and the body holds a valid sample,
        # so only the whole-request deadline makes this load unknown.
        self.assertIsNone(backends.read_load(self.metric_backend("/trickle"), backends.fetch_url, 0.3))

    def test_only_http_urls_are_fetched(self) -> None:
        for url in ("file:///etc/passwd", "ftp://h.example/x", "http:///x"):
            with self.subTest(url), self.assertRaises(OSError):
                backends.fetch_url(url, 1)


class SectionTests(unittest.TestCase):
    def reading(self, seats: list, policy_extra: dict | None = None, data: dict | None = None):
        assignments = {seat.name.casefold(): "gpu-a" for seat in seats if seat.name.startswith("local-")}
        if not assignments:
            assignments = {"listed": "gpu-a"}
        return backends.Reading({**(policy_extra or {})}, "alpha", (data or registry())["backends"], seats,
                                assignments)

    def test_line_with_load_seats_and_limit(self) -> None:
        seats = [SeatView("local-1", "pi", "working"), SeatView("local-2", "pi", "idle"),
                 SeatView("cloud", "pi", "working")]
        lines = backends.section(self.reading(seats), lambda _u, _t: METRICS, self.fail)
        self.assertEqual(lines, [backends.WAKE_HEADING,
                                 "  gpu-a: status available, load 3 of 4, agents 2 (1 working), limit 2, spare 1",
                                 "  unassigned: agents 1 (1 working)"])

    def test_over_limit_and_load_unknown(self) -> None:
        seats = [SeatView(f"local-{n}", "pi", "working") for n in range(3)]
        lines = backends.section(self.reading(seats), lambda _u, _t: b"", self.fail)
        self.assertEqual(lines[1], "  gpu-a: status available, load unknown, agents 3 (3 working), limit 2 OVER LIMIT")

    def test_holders_and_no_limit_and_unused_backends(self) -> None:
        data = registry()
        data["backends"].append({**data["backends"][0], "name": "gpu-z"})
        held = self.reading([], {"backends": {"holders": ["host-b", "alpha"]}}, data)
        self.assertEqual(backends.section(held, lambda _u, _t: b"", self.fail)[1:],
                         ["  gpu-a: status available, load unknown, agents 0 (0 working), limit 2, spare 2",
                          "  gpu-z: status available, load unknown, agents 0 (0 working), limit 2, spare 2"])
        other = self.reading([], {"backends": {"holders": ["host-b"]}})
        self.assertTrue(backends.section(other, lambda _u, _t: b"", self.fail)[1].endswith("no limit"))

    def test_an_unexpected_failure_gives_load_unknown_and_is_reported(self) -> None:
        def broken(_url: str, _timeout: float) -> bytes:
            raise RuntimeError("never raised by the real fetcher")

        def odd(_url: str, _timeout: float) -> bytes:
            return None  # a fetcher that breaks its contract

        reports: list[str] = []
        lines = backends.section(self.reading([]), odd, reports.append)
        self.assertIn("load unknown", lines[1])
        self.assertEqual(reports, ["backend gpu-a: load read failed: AttributeError"])
        with self.assertRaises(RuntimeError):
            backends.section(self.reading([]), broken, reports.append)

    def test_the_wake_file_places_the_section_and_never_the_endpoint(self) -> None:
        lines = backends.section(self.reading([]), lambda _u, _t: METRICS, self.fail)
        body = wakefile.WakeBody(reasons=["backlog-review"], board_blocked=["t1: waiting"], running_review=True,
                                 duties=True, backends=lines)
        text = wakefile.render(body, {})
        self.assertLess(text.index("t1: waiting"), text.index("Backends:"))
        self.assertLess(text.index("Backends:"), text.index("Backlog review:"))
        self.assertLess(text.index("Backends:"), text.index("Running review:"))
        self.assertNotIn("gpu-server-a", text)
        self.assertNotIn("Backends:", wakefile.render(wakefile.WakeBody(reasons=["work-pending"]), {}))


class PolicyTests(unittest.TestCase):
    def base(self, **extra: object) -> dict:
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        data["captains"] = [policy.new_captain("work_area", "/w", NO_XDG_ENV)]
        data.update(extra)
        return data

    def test_seats_local_is_refused(self) -> None:
        errors = policy.policy_errors(self.base(seats={"local": []}))
        self.assertTrue(any("seats" in error and "not allowed" in error for error in errors))

    def test_backends_settings(self) -> None:
        good = {"registry": "~/b.yaml", "holders": ["alpha"], "timeout_seconds": 1}
        self.assertEqual(policy.policy_errors(self.base(backends=good)), [])
        for bad in ({"timeout_seconds": 0}, {"registry": "relative.yaml"}, {"other": 1}):
            with self.subTest(bad=bad):
                self.assertTrue(policy.policy_errors(self.base(backends=bad)))


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = {"XDG_CONFIG_HOME": str(self.home / "cfg"), "FLEET_MONITOR_FLEET": "alpha"}
        self.dir = self.home / "cfg" / "agent-fleet" / "fleets" / "alpha"
        self.assertEqual(self.cli("set", "captains.0.work_area", str(self.home))[0], 0)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def cli(self, *argv: str) -> tuple[int, str, str]:
        """Run the policy CLI; the note that --fleet defaulted to $FLEET_MONITOR_FLEET is checked and dropped."""
        code, out, err = call_main(policy_cli.main, list(argv), lambda out, err: policy_cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err))
        note = f"Note: defaulted --fleet to {self.env['FLEET_MONITOR_FLEET']}\n" if "--fleet" not in argv and \
            self.env.get("FLEET_MONITOR_FLEET") else ""
        self.assertTrue(err.startswith(note), err)
        return code, out, err.removeprefix(note)


class CliTests(CliCase):
    def write_entries(self, agents: dict) -> None:
        (self.home / "agents").mkdir(parents=True, exist_ok=True)
        (self.home / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": agents}), encoding="utf-8")

    def test_set_refuses_seats_and_does_not_read_the_entry_file(self) -> None:
        (self.home / "agents").mkdir(parents=True, exist_ok=True)
        (self.home / "agents" / "fleet-config.yaml").write_text("agents: []\n", encoding="utf-8")
        code, _, err = self.cli("set", "seats.local.0.backend", "gpu-q")
        self.assertEqual(code, 1)
        self.assertIn("unknown policy key", err)
        self.assertNotIn("seats", policy.PolicyStore(self.dir).load())
        self.assertEqual(self.cli("set", "backends.timeout_seconds", "5")[0], 0)


if __name__ == "__main__":
    unittest.main()
