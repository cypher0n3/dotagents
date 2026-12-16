#!/usr/bin/env python3
"""Tests for local seats in the policy, the backend registry, live load reads, and the wake's backend section."""

from __future__ import annotations

import copy
import http.server
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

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
    backend = {"name": "gpu-a", "endpoint": "http://gpu-server-a.example:8080", "models": ["m1"], "lanes": 4,
               "status": "available", "load": {"kind": "prometheus", "path": "/metrics",
                                               "metric": "llamacpp:requests_processing"},
               "lane_limits": [{"holder": "alpha", "lanes": 2, "ruling": "example-log:1"}]}
    backend.update(changes)
    return {"backends": [backend]}


class RegistrySchemaTests(unittest.TestCase):
    def test_the_public_example_is_valid_and_names_no_real_host(self) -> None:
        data = yamlio.plain(yamlio.load_yaml(EXAMPLE))
        self.assertEqual(backends.registry_errors(data), [])
        for backend in data["backends"]:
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
        directory = Path("/cfg/fleet-monitor/alpha")
        self.assertEqual(backends.registry_path({}, directory), directory / "backends.yaml")
        self.assertEqual(backends.registry_path({"backends": {"registry": "/etc/b.yaml"}}, directory),
                         Path("/etc/b.yaml"))
        self.assertFalse(str(backends.registry_path({"backends": {"registry": "~/b.yaml"}}, directory))
                         .startswith("~"))


class SeatMatchTests(unittest.TestCase):
    ENTRIES = [{"backend": "gpu-a", "kind": "pi", "model": "m1"},
               {"backend": "gpu-b", "name_pattern": "local-*"}]

    def test_first_matching_entry_wins(self) -> None:
        cases = [
            (SeatView("coder", "pi", "idle", "m1"), "gpu-a"),
            (SeatView("local-coder", "pi", "idle", "m1"), "gpu-a"),
            (SeatView("local-coder", "pi", "idle", "m2"), "gpu-b"),
            (SeatView("coder", "codex", "idle", "m1"), None),
            (SeatView("coder", "pi", "idle", "m2"), None),
        ]
        for seat, expected in cases:
            with self.subTest(seat=seat):
                self.assertEqual(backends.seat_backend(self.ENTRIES, seat), expected)

    def test_unknown_model_matches_only_a_name_pattern(self) -> None:
        self.assertIsNone(backends.seat_backend(self.ENTRIES, SeatView("coder", "pi", "idle")))
        self.assertEqual(backends.seat_backend(self.ENTRIES, SeatView("local-x", "pi", "idle")), "gpu-b")

    def test_unmarked_seat_is_cloud(self) -> None:
        self.assertIsNone(backends.seat_backend([], SeatView("coder", "pi", "idle", "m1")))

    def test_require_known_backends_names_each_unknown_backend_and_the_registry(self) -> None:
        path = Path("/cfg/backends.yaml")
        held = registry()["backends"]
        backends.require_known_backends({"seats": {"local": self.ENTRIES[:1]}}, held, path)
        with self.assertRaises(errors.FleetError) as caught:
            backends.require_known_backends({"seats": {"local": self.ENTRIES}}, held, path)
        self.assertEqual(str(caught.exception), "seats.local names backends not in /cfg/backends.yaml: gpu-b")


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
        local = {"seats": {"local": [{"backend": "gpu-a", "name_pattern": "local-*"}]}}
        return backends.Reading({**local, **(policy_extra or {})}, "alpha", (data or registry())["backends"], seats)

    def test_line_with_load_seats_and_limit(self) -> None:
        seats = [SeatView("local-1", "pi", "working"), SeatView("local-2", "pi", "idle"),
                 SeatView("cloud", "pi", "working")]
        lines = backends.section(self.reading(seats), lambda _u, _t: METRICS, self.fail)
        self.assertEqual(lines, ["Backends:", "  gpu-a: status available, load 3 of 4, seats 2 (1 working), limit 2"])

    def test_over_limit_and_load_unknown(self) -> None:
        seats = [SeatView(f"local-{n}", "pi", "working") for n in range(3)]
        lines = backends.section(self.reading(seats), lambda _u, _t: b"", self.fail)
        self.assertEqual(lines[1], "  gpu-a: status available, load unknown, seats 3 (3 working), limit 2 OVER LIMIT")

    def test_holders_and_no_limit_and_unused_backends(self) -> None:
        data = registry()
        data["backends"].append({**data["backends"][0], "name": "gpu-z"})
        held = self.reading([], {"backends": {"holders": ["host-b", "alpha"]}}, data)
        self.assertEqual(backends.section(held, lambda _u, _t: b"", self.fail)[1:],
                         ["  gpu-a: status available, load unknown, seats 0 (0 working), limit 2"])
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
        data["leads"] = [policy.new_lead("work_area", "/w", NO_XDG_ENV)]
        data.update(extra)
        return data

    def test_seat_entries_need_name_pattern_or_kind_and_model(self) -> None:
        good = [{"backend": "a", "name_pattern": "x*"}, {"backend": "a", "kind": "pi", "model": "m"}]
        self.assertEqual(policy.policy_errors(self.base(seats={"local": good})), [])
        for entry in ({"backend": "a"}, {"backend": "a", "kind": "pi"},
                      {"backend": "a", "kind": "pi", "model": "m", "name_pattern": "x"}, {"name_pattern": "x"},
                      {"backend": "a", "name_pattern": "x", "extra": 1}):
            with self.subTest(entry=entry):
                self.assertTrue(policy.policy_errors(self.base(seats={"local": [entry]})))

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
        self.dir = self.home / "cfg" / "fleet-monitor" / "alpha"
        self.assertEqual(self.cli("set", "leads.0.work_area", str(self.home))[0], 0)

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
    def add_seat_entry(self, backend: str) -> None:
        store = policy.PolicyStore(self.dir)
        data = yamlio.plain(store.load())
        data["seats"] = {"local": [{"backend": backend, "name_pattern": "local-*"}]}
        store.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def test_set_refuses_a_backend_the_registry_does_not_hold(self) -> None:
        self.add_seat_entry("gpu-a")
        code, _, err = self.cli("set", "seats.local.0.backend", "gpu-q")
        self.assertEqual(code, 1)
        self.assertIn("backends.yaml", err)
        (self.dir / "backends.yaml").write_text(yamlio.dump_yaml(registry()), encoding="utf-8")
        code, _, err = self.cli("set", "seats.local.0.backend", "gpu-q")
        self.assertEqual(code, 1)
        self.assertIn("seats.local names backends not in", err)
        self.assertEqual(self.cli("set", "seats.local.0.backend", "gpu-a")[0], 0)
        self.assertEqual(self.cli("set", "backends.timeout_seconds", "5")[0], 0)

    def test_backends_show_and_check(self) -> None:
        self.add_seat_entry("gpu-a")
        self.assertEqual(self.cli("backends", "check")[0], 1)
        (self.dir / "backends.yaml").write_text(yamlio.dump_yaml(registry()), encoding="utf-8")
        code, out, _ = self.cli("backends", "show")
        self.assertEqual(code, 0)
        self.assertIn("gpu-a", out)
        self.assertEqual(self.cli("backends", "check"), (0, f"backend registry OK: {self.dir / 'backends.yaml'}\n",
                                                         ""))
        self.add_seat_entry("gpu-q")
        code, _, err = self.cli("backends", "check")
        self.assertEqual(code, 1)
        self.assertIn("gpu-q", err)


class LocalCommandTests(CliCase):
    def setUp(self) -> None:
        super().setUp()
        (self.dir / "backends.yaml").write_text(yamlio.dump_yaml(registry()), encoding="utf-8")

    def test_add_list_remove(self) -> None:
        self.assertEqual(self.cli("local", "list"), (0, "[]\n", ""))
        self.assertEqual(self.cli("local", "add", "--backend", "gpu-a", "--name-pattern", "local-*")[0], 0)
        self.assertEqual(self.cli("local", "add", "--backend", "gpu-a", "--kind", "pi", "--model", "m1")[0], 0)
        code, out, _ = self.cli("local", "list")
        self.assertEqual(code, 0)
        self.assertEqual(yamlio.plain(lib("policy").yaml_lite.loads(out)),
                         [{"index": 0, "backend": "gpu-a", "name_pattern": "local-*"},
                          {"index": 1, "backend": "gpu-a", "kind": "pi", "model": "m1"}])
        self.assertEqual(self.cli("local", "remove", "0")[0], 0)
        self.assertEqual(policy.PolicyStore(self.dir).load_valid()["seats"]["local"],
                         [{"backend": "gpu-a", "kind": "pi", "model": "m1"}])
        code, _, err = self.cli("local", "remove", "5")
        self.assertEqual(code, 1)
        self.assertIn("no entry 5", err)

    def test_add_refuses_bad_entries(self) -> None:
        cases = [(["--backend", "gpu-q", "--name-pattern", "x"], "gpu-q"),
                 (["--backend", "gpu-a", "--kind", "pi"], "the following arguments are required: --model"),
                 (["--backend", "gpu-a", "--name-pattern", "x", "--model", "m"], "--model goes with --kind")]
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, _, err = self.cli("local", "add", *argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
        self.assertNotIn("seats", policy.PolicyStore(self.dir).load())

    def test_set_on_a_new_entry_points_to_local_add(self) -> None:
        code, _, err = self.cli("set", "seats.local.0.backend", "gpu-a")
        self.assertEqual(code, 1)
        self.assertIn("local add", err)
        self.assertNotIn("work_area", err)


if __name__ == "__main__":
    unittest.main()
