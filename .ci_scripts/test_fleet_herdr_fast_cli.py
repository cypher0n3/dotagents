"""Offline checks of the low-overhead real CLI transport and its argument audit."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import fleet_herdr_test_support as support


class FastLauncherTests(unittest.TestCase):
    def test_arguments_audit_reply_and_exit_code_are_preserved(self):
        arguments = ["agent", "start", "", 'quote"', "back\\slash", "line\nnext", "\t\r\x01", "café 日本"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receiver = root / "receiver"
            receiver.write_text("#!/bin/bash\nprintf '%s\\n' \"$PRIVATE_ROUTE\"\nprintf '%s\\n' \"$@\"\nexit 7\n")
            receiver.chmod(0o700)
            audit = root / "audit"
            launcher = root / "herdr"
            launcher.write_text(support._fast_launcher_source(
                {"PRIVATE_ROUTE": "private ' session"}, [str(receiver), "--session", "unique"], "unique", False, audit))
            result = subprocess.run(["/bin/bash", str(launcher), *arguments], check=False,
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 7)
            expected = "private ' session\n--session\nunique\n" + "\n".join(arguments) + "\n"
            self.assertEqual(result.stdout.decode(), expected)
            self.assertEqual(result.stderr, b"")
            self.assertEqual(json.loads(audit.read_text()), arguments)

    def test_container_routes_use_native_child_and_allowlisted_host_engine(self):
        source = support._fast_launcher_source(
            {"HOME": "/private/home"}, ["/tools/podman", "exec", "private-container", "herdr", "--session", "unique"],
            "unique", True, Path("/private/audit"))
        self.assertIn('if [ "${DOTAGENTS_HERDR_CONTAINER-}" = unique ]; then', source)
        self.assertIn('exec /usr/local/bin/herdr --session unique "$@"', source)
        self.assertIn("exec /usr/bin/env -i ", source)
        self.assertIn('/tools/podman exec private-container herdr --session unique "$@"', source)
        self.assertNotIn("os.environ", source)
        self.assertNotIn("API_KEY", source)
