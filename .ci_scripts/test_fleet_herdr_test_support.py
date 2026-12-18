"""Offline checks of the real-herdr dependency and isolation contract."""

import contextlib
import io
import json
import os
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fleet_herdr_test_support as support


def setUpModule():
    """Let these tests build sessions in any subset; the main subset's refusal has its own test."""
    unittest.enterModuleContext(mock.patch.dict(os.environ, {support.SUBSET_ENV: "all"}))


class DependencyTests(unittest.TestCase):
    def tearDown(self):
        support.dependency.cache_clear()

    def test_host_binary_wins_without_running_a_container(self):
        with mock.patch.object(support.shutil, "which", return_value="/tools/herdr"), \
                mock.patch.object(support, "_run") as run:
            self.assertEqual(support.dependency(), ("/tools/herdr", None))
        run.assert_not_called()

    def test_no_binary_or_engine_has_an_explicit_reason(self):
        with mock.patch.object(support.shutil, "which", return_value=None):
            program, reason = support.dependency()
        self.assertEqual(program, "")
        self.assertIn("neither podman nor docker", reason)

    def test_existing_image_is_not_rebuilt(self):
        with mock.patch.object(support.shutil, "which", side_effect=[None, "/tools/podman"]), \
                mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(support.dependency(), ("/tools/podman", None))
        self.assertEqual(run.call_args.args[0], ["/tools/podman", "image", "inspect", support.IMAGE])

    def test_absent_image_builds_locally_and_reports_a_failed_build(self):
        for code in (0, 1):
            with self.subTest(code=code):
                support.dependency.cache_clear()
                with mock.patch.object(support.shutil, "which", side_effect=[None, "/tools/podman"]), \
                        mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 1)), \
                        mock.patch.object(support.subprocess, "run",
                                          return_value=subprocess.CompletedProcess([], code, "", "build error")) as run:
                    program, reason = support.dependency()
                argv = run.call_args.args[0]
                self.assertIn("build", argv)
                self.assertIn(support.IMAGE, argv)
                self.assertTrue(any(value.endswith("herdr.Containerfile") for value in argv))
                self.assertNotIn("push", argv)
                if code:
                    self.assertEqual(program, "")
                    self.assertIn("build error", reason)
                else:
                    self.assertEqual((program, reason), ("/tools/podman", None))

    def test_build_timeout_is_reported(self):
        with mock.patch.object(support.shutil, "which", side_effect=[None, "/tools/podman"]), \
                mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 1)), \
                mock.patch.object(support.subprocess, "run", side_effect=subprocess.TimeoutExpired("build", 900)):
            self.assertIn("build failed", support.dependency()[1])

    def test_failed_inspection_still_attempts_the_required_local_build(self):
        with mock.patch.object(support.shutil, "which", side_effect=[None, "/tools/podman"]), \
                mock.patch.object(support, "_run", side_effect=OSError("inspection failed")), \
                mock.patch.object(support.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            self.assertEqual(support.dependency(), ("/tools/podman", None))
        self.assertIn("build", run.call_args.args[0])


class AvailabilityTests(unittest.TestCase):
    """Default unittest output exposes skips; required runs cannot pass through them."""

    def setUp(self):
        patch = mock.patch.object(support, "_REPORTED_SKIPS", set())
        patch.start()
        self.addCleanup(patch.stop)

    def unavailable_run(self, flag):
        reason = "local herdr image build failed:\nnetwork unavailable"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            class Missing(unittest.TestCase):
                def runTest(self):
                    support.Session(self, root)

            class OtherMissing(Missing):
                """A different class gets its own visible reason."""

            suite = unittest.TestSuite([Missing(), Missing(), OtherMissing()])
            output = io.StringIO()
            with mock.patch.dict(os.environ, {"FLEET_REQUIRE_REAL_HERDR": flag}), \
                    mock.patch.object(support, "dependency", return_value=("", reason)), \
                    mock.patch.object(support, "isolated_env") as isolated, contextlib.redirect_stderr(output):
                result = unittest.TextTestRunner(stream=output).run(suite)
            isolated.assert_not_called()
        return result, output.getvalue(), reason

    def test_default_runner_prints_one_reason_per_skipped_class(self):
        result, output, reason = self.unavailable_run("")
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(len(result.skipped), 3)
        self.assertEqual([item[1] for item in result.skipped], [reason] * 3)
        summaries = [line for line in output.splitlines() if line.startswith("SKIP real-herdr ")]
        self.assertEqual(len(summaries), 2)
        self.assertIn(".Missing: local herdr image build failed: network unavailable", summaries[0])
        self.assertIn(".OtherMissing: local herdr image build failed: network unavailable", summaries[1])
        self.assertIn("OK (skipped=3)", output)

    def test_only_the_literal_one_requires_the_dependency(self):
        result, output, _reason = self.unavailable_run("0")
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(len(result.skipped), 3)
        self.assertEqual(output.count("SKIP real-herdr "), 2)

    def test_required_runner_fails_before_attempting_a_skip(self):
        result, output, reason = self.unavailable_run("1")
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.failures), 3)
        self.assertEqual(result.skipped, [])
        self.assertIn("FLEET_REQUIRE_REAL_HERDR=1 requires real herdr: " + reason, output)
        self.assertNotIn("SKIP real-herdr ", output)
        self.assertIn("FAILED (failures=3)", output)
        self.assertEqual(support._REPORTED_SKIPS, set())


class IsolationTests(unittest.TestCase):
    def test_paths_are_temporary_and_inherited_session_routing_is_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inherited = {"HERDR_PANE_ID": "live", "HERDR_SOCKET": "/live/socket",
                         support.CONTAINER_MARKER: "unrelated",
                         "OPENAI_API_KEY": "test-only", "ANTHROPIC_API_KEY": "test-only"}
            with mock.patch.dict(os.environ, inherited):
                env = support.isolated_env(root)
            self.assertNotIn("HERDR_PANE_ID", env)
            self.assertNotIn("HERDR_SOCKET", env)
            self.assertNotIn(support.CONTAINER_MARKER, env)
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertNotIn("OPENAI_API_KEY", support.ENGINE_NAMES)
            self.assertNotIn("ANTHROPIC_API_KEY", support.ENGINE_NAMES)
            self.assertEqual(env["HOME"], str(root / "home"))
            self.assertEqual(env["HERDR_CONFIG_PATH"], str(root / "config/herdr/config.toml"))
            self.assertEqual(env["PATH"], str(root / "bin"))
            self.assertTrue((root / "bin/python3").is_file())
            self.assertFalse((root / "bin/python3").is_symlink())
            for name in ("bash", "sh", "sleep"):
                self.assertTrue((root / "bin" / name).is_symlink())
            self.assertIsNone(support.shutil.which("cursor-agent", path=env["PATH"]))
            self.assertIn(str(root / "bin"), (root / "home/.bashrc").read_text())

    def test_replacing_a_legacy_interpreter_symlink_preserves_its_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = root / "original-interpreter"
            destination.write_text("preserve original interpreter")
            binary = root / "bin"
            binary.mkdir()
            (binary / "python3").symlink_to(destination)
            support.isolated_env(root, session_name="test-session")
            self.assertEqual(destination.read_text(), "preserve original interpreter")
            self.assertFalse((binary / "python3").is_symlink())

    def test_host_python_outside_the_system_search_path_remains_reachable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / "system"
            tools.mkdir()
            for name in ("bash", "sh", "sleep"):
                (tools / name).symlink_to(support.shutil.which(name, path=os.defpath))
            self.assertIsNone(support.shutil.which("python3", path=str(tools)))
            with mock.patch.object(os, "defpath", str(tools)):
                environment = support.isolated_env(root, session_name="test-session")
            result = subprocess.run([str(root / "bin/python3"), "-c", "import sys;print(sys.executable)"],
                                    env=environment, check=False, text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), sys.executable)
            self.assertEqual(environment["PATH"], str(root / "bin"))

    def test_python_dispatcher_selects_the_explicit_image_interpreter_only_in_its_own_container(self):
        self.assertEqual(support.CONTAINER_PYTHON, "/usr/bin/python3")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image_python = root / "image-python"
            image_python.write_text('#!/bin/sh\nprintf \'image:%s\\n\' "$@"\n')
            image_python.chmod(0o755)
            with mock.patch.object(support, "CONTAINER_PYTHON", str(image_python)):
                environment = support.isolated_env(root, session_name="test-session")
            native = [str(root / "bin/python3"), "-c", "print('host')"]
            for marker in (None, "other-session", "test-session"):
                with self.subTest(marker=marker):
                    selected = dict(environment)
                    if marker:
                        selected[support.CONTAINER_MARKER] = marker
                    result = subprocess.run(native, env=selected, check=False, text=True,
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if marker == "test-session":
                        self.assertEqual(result.stdout.splitlines(), ["image:-c", "image:print('host')"])
                    else:
                        self.assertEqual(result.stdout.strip(), "host")

    def test_skip_is_only_for_an_unavailable_dependency(self):
        test = unittest.TestCase()
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(support, "dependency", return_value=("", "build failed: offline")), \
                mock.patch.dict(os.environ, {"FLEET_REQUIRE_REAL_HERDR": ""}), \
                mock.patch.object(support, "_REPORTED_SKIPS", set()), \
                contextlib.redirect_stderr(io.StringIO()) as output:
            with self.assertRaisesRegex(unittest.SkipTest, "build failed: offline"):
                support.Session(test, Path(folder))
        self.assertIn("SKIP real-herdr unittest.case.TestCase: build failed: offline", output.getvalue())


class SessionTests(unittest.TestCase):
    """Sessions against a mocked server process, with the real Bash launcher."""

    def session(self, root, tree=None):
        test = unittest.TestCase()
        self.addCleanup(test.doCleanups)
        process = mock.MagicMock()
        process.poll.return_value = None
        process.__enter__.return_value = process
        created = '{"result":{"workspace":{"workspace_id":"w9"}}}'
        with mock.patch.object(support, "dependency", return_value=("/tools/herdr", None)), \
                mock.patch.object(support.subprocess, "Popen", return_value=process), \
                mock.patch.object(support.Session, "raw", return_value=subprocess.CompletedProcess([], 0)), \
                mock.patch.object(support.Session, "command", return_value=created):
            session = support.Session(test, root, tree=tree)
        return session, process

    def test_the_main_subset_refuses_an_unlisted_real_herdr_module(self):
        test = unittest.TestCase()
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {support.SUBSET_ENV: support.MAIN}), \
                mock.patch.object(support, "dependency") as dependency, \
                mock.patch.object(support.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(AssertionError, "unittest.case starts real herdr: add it to "
                                                        "run_tests.REAL_HERDR_MODULES"):
                support.Session(test, Path(folder))
        dependency.assert_not_called()
        popen.assert_not_called()

    def test_the_launcher_is_bash_and_audits_to_herdr_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            session, _process = self.session(Path(folder))
            source = session._launcher().read_text()
            self.assertTrue(source.startswith("#!/bin/bash\n"))
            self.assertIn(str(Path(folder) / "herdr-calls.jsonl"), source)
            with mock.patch.object(session, "raw"):
                session.close()

    def test_launcher_and_cleanup_are_pinned_to_the_unique_session(self):
        with tempfile.TemporaryDirectory() as folder:
            session, process = self.session(Path(folder))
            self.assertEqual(session.workspace, "w9")
            config = Path(session.env["HERDR_CONFIG_PATH"])
            self.assertTrue(config.is_relative_to(session.control))
            self.assertEqual(config.read_text(),
                             "onboarding = false\n[update]\nversion_check = false\nmanifest_check = false\n")
            launcher = session.launcher.read_text()
            self.assertIn(session.name, launcher)
            self.assertIn("herdr-calls.jsonl", launcher)
            self.assertIn(str(session.control), launcher)
            self.assertTrue(str(session.control).startswith(str(Path(os.path.sep) / "tmp")))
            with mock.patch.object(session, "raw") as raw:
                session.close()
                session.close()
            raw.assert_called_once_with(["server", "stop"])
            process.wait.assert_called_once_with(timeout=10)
            process.kill.assert_not_called()

    def test_unresponsive_server_is_killed_and_waited(self):
        with tempfile.TemporaryDirectory() as folder:
            session, process = self.session(Path(folder))
            process.wait.side_effect = [subprocess.TimeoutExpired("server", 10), None]
            with mock.patch.object(session, "raw"):
                session.close()
            process.kill.assert_called_once()
            self.assertEqual(process.wait.call_count, 2)

    def test_a_failed_stop_still_reaps_the_server(self):
        with tempfile.TemporaryDirectory() as folder:
            session, process = self.session(Path(folder))
            with mock.patch.object(session, "raw", side_effect=subprocess.TimeoutExpired("stop", 60)):
                session.close()
            process.terminate.assert_called_once()
            process.wait.assert_called_once_with(timeout=10)
            self.assertIsNone(session.log)

    def test_a_real_command_error_is_a_failure_not_a_skip(self):
        with tempfile.TemporaryDirectory() as folder:
            session, _process = self.session(Path(folder))
            result = subprocess.CompletedProcess([], 1, "", "server refused")
            with mock.patch.object(session, "raw", return_value=result):
                with self.assertRaisesRegex(AssertionError, "server refused"):
                    session.command(["agent", "list"])
            with mock.patch.object(session, "raw"):
                session.close()

    def test_container_uses_only_its_own_mount_and_forwards_the_stub_root(self):
        with tempfile.TemporaryDirectory() as folder:
            session, _process = self.session(Path(folder) / "herdr", tree=Path(folder))
            session.program = "/tools/podman"
            with mock.patch.object(support, "_run",
                                   return_value=subprocess.CompletedProcess([], 0, "test-id", "")) as run:
                prefix = session._prefix()
            self.assertIn(f"--volume={folder}:{folder}", run.call_args.args[0])
            self.assertIn("test-id", prefix)
            self.assertIn("--env=DOTAGENTS_STUB_ROOT=" + str(Path(folder) / "herdr"), prefix)
            self.assertIn("--env=" + support.CONTAINER_MARKER + "=" + session.name, prefix)
            self.assertIn("--session", prefix)
            self.assertEqual(prefix[-1], session.name)
            session.prefix = prefix
            source = session._launcher().read_text()
            self.assertIn("exec /usr/bin/env -i ", source)
            with mock.patch.object(session, "raw"), \
                    mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 0)) as run:
                session.close()
            run.assert_called_once_with(["/tools/podman", "rm", "--force", "test-id"], env=support.ENGINE_ENV)

    def test_failed_container_removal_retains_identity_and_closes_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            session, _process = self.session(Path(folder))
            session.program = "/tools/podman"
            session.container = "owned-test-id"
            log = session.log
            denied = subprocess.CompletedProcess([], 1, "", "removal denied")
            with mock.patch.object(session, "raw"), mock.patch.object(support, "_run", return_value=denied):
                with self.assertRaisesRegex(AssertionError, "owned-test-id: removal denied"):
                    session.close()
            self.assertEqual(session.container, "owned-test-id")
            self.assertTrue(log.closed)
            self.assertIsNone(session.log)
            with mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 0)) as run:
                session.close()
            run.assert_called_once_with(["/tools/podman", "rm", "--force", "owned-test-id"], env=support.ENGINE_ENV)
            self.assertEqual(session.container, "")

    def test_generated_herdr_wrapper_runs_with_host_python_outside_the_system_search_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / "system"
            tools.mkdir()
            for name in ("bash", "sh", "sleep"):
                (tools / name).symlink_to(support.shutil.which(name, path=os.defpath))
            with mock.patch.object(os, "defpath", str(tools)):
                session, _process = self.session(root)
            session.prefix = [sys.executable, "-c", "import sys;print('|'.join(sys.argv[1:]))"]
            session._launcher()
            result = session.raw(["agent", "list"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "agent|list")
            self.assertEqual(session.env["PATH"], str(root / "bin"))
            with mock.patch.object(session, "raw"):
                session.close()

    def test_container_launcher_routes_children_natively_and_host_calls_through_the_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            session, _process = self.session(Path(folder))
            engine = Path(folder) / "engine"
            engine.write_text("#!/bin/bash\nprintf '%s\\n' \"$@\"\nenv | sort\n", encoding="utf-8")
            engine.chmod(0o755)
            session.container = "test-id"
            session.prefix = [str(engine), "exec", "test-id", "/usr/local/bin/herdr", "--session", session.name]
            launcher = session._launcher()
            for marker in (None, "another-session", session.name):
                with self.subTest(marker=marker):
                    environment = dict(session.env)
                    if marker:
                        environment[support.CONTAINER_MARKER] = marker
                    result = subprocess.run(["/bin/bash", str(launcher), "agent", "list"], env=environment,
                                            check=False, capture_output=True, text=True, timeout=10)
                    if marker == session.name:
                        # Inside its own container the launcher execs the image's herdr, absent on this host.
                        self.assertEqual(result.returncode, 127)
                        self.assertIn("/usr/local/bin/herdr", result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        lines = result.stdout.splitlines()
                        self.assertEqual(lines[:7], session.prefix[1:] + ["agent", "list"])
                        names = {line.split("=", 1)[0] for line in lines[7:] if "=" in line}
                        self.assertLessEqual(names - {"PWD", "SHLVL", "_"}, set(support.ENGINE_ENV))
            with mock.patch.object(session, "raw"), \
                    mock.patch.object(support, "_run", return_value=subprocess.CompletedProcess([], 0)):
                session.close()


class LauncherSourceTests(unittest.TestCase):
    def test_arguments_audit_reply_and_exit_code_are_preserved(self):
        arguments = ["agent", "start", "", 'quote"', "back\\slash", "line\nnext", "\t\r\x01", "café 日本"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receiver = root / "receiver"
            receiver.write_text("#!/bin/bash\nprintf '%s\\n' \"$PRIVATE_ROUTE\"\nprintf '%s\\n' \"$@\"\nexit 7\n")
            receiver.chmod(0o700)
            audit = root / "audit"
            launcher = root / "herdr"
            launcher.write_text(support._launcher_source(
                {"PRIVATE_ROUTE": "private ' session"}, [str(receiver), "--session", "unique"], "unique", False, audit))
            result = subprocess.run(["/bin/bash", str(launcher), *arguments], check=False,
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 7)
            expected = "private ' session\n--session\nunique\n" + "\n".join(arguments) + "\n"
            self.assertEqual(result.stdout.decode(), expected)
            self.assertEqual(result.stderr, b"")
            self.assertEqual(json.loads(audit.read_text()), arguments)

    def test_container_routes_use_native_child_and_allowlisted_host_engine(self):
        source = support._launcher_source(
            {"HOME": "/private/home"}, ["/tools/podman", "exec", "private-container", "herdr", "--session", "unique"],
            "unique", True, Path("/private/audit"))
        self.assertIn('if [ "${DOTAGENTS_HERDR_CONTAINER-}" = unique ]; then', source)
        self.assertIn('exec /usr/local/bin/herdr --session unique "$@"', source)
        self.assertIn("exec /usr/bin/env -i ", source)
        self.assertIn('/tools/podman exec private-container herdr --session unique "$@"', source)
        self.assertNotIn("os.environ", source)
        self.assertNotIn("API_KEY", source)


if __name__ == "__main__":
    unittest.main()
