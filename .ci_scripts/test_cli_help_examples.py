"""Every input CLI's printed YAML example is accepted without performing its operations (U3 r8)."""

import subprocess
import sys
from pathlib import Path

from test_cli_input_tools import REPO, SKILLS, TODOS, ScriptCase
from yaml_lite_test_support import yaml_lite


def help_tools(root: Path, invoke) -> dict[Path, str]:
    """Discover public script frontends from their actual help, including aliases and delegating wrappers."""
    found = {}
    candidates = set((root / "scripts").rglob("*.py"))
    for directory in (root / "skills").rglob("scripts"):
        candidates.update(directory.rglob("*.py"))
    for script in sorted(candidates):
        result = invoke(script, "--help")
        if "--input FILE" in result.stdout:
            if result.returncode:
                raise AssertionError(f"{script}: help failed: {result.stderr}")
            found[script] = result.stdout
    return found


def printed_example(help_text: str) -> str:
    """Extract the block YAML printed in the shared help epilog."""
    heading = "Input example (YAML):\n"
    if heading not in help_text:
        raise AssertionError("help has no input document format and block YAML example")
    return help_text.split(heading, 1)[1].strip() + "\n"


class HelpExampleTests(ScriptCase):
    def test_every_discovered_input_tool_prints_an_accepted_block_example(self):
        self.env["PATH"] = str(self.root / "empty-bin")
        self.env["TODOS_FILE"] = str(self.root / "todos.yaml")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.assertEqual(self.run_script(TODOS, "init").returncode, 0)
        config = self.root / "fleet-config.yaml"
        config.write_text('root: "agents"\nagents:\n  Coder:\n'
                          '    purpose: "Fix the build"\n    kind: "pi"\n', encoding="utf-8")
        (self.root / "agents" / "coder" / "_inbox" / "read").mkdir(parents=True)
        self.env["AGENT_FLEET_CONFIG"] = str(config)
        self.env["HERDR_WORKSPACE_ID"] = "w1"
        tools = help_tools(REPO, self.run_script)
        self.assertTrue(tools, "no input tools discovered")
        for script, help_text in tools.items():
            with self.subTest(tool=str(script.relative_to(REPO))):
                example = printed_example(help_text)
                self.assertIn("YAML or JSON", help_text)
                for line in example.splitlines():
                    value = line.strip().removeprefix("- ")
                    value = value.partition(":")[2].strip() if ":" in value else value
                    if value:
                        self.assertFalse(value.startswith("{"), "flow mapping in printed example")
                        parsed = yaml_lite.loads("value: " + value)["value"]
                        if isinstance(parsed, str):
                            self.assertIn(value[0], "\"'", "example strings must be quoted")
                data = yaml_lite.loads(example)
                self.assertIsInstance(data, (dict, list))
                self.assertTrue(data)
                document = self.document(example)
                before = {path.relative_to(self.root): (path.read_bytes(), path.stat().st_mtime_ns)
                          for path in self.root.rglob("*") if path.is_file()}
                runner = Path(__file__).with_name("cli_help_example_support.py")
                result = subprocess.run([sys.executable, str(runner), str(script),
                                         str(SKILLS / "_lib"), "--input", document], cwd=self.root,
                                        env=self.env, stdin=subprocess.DEVNULL, text=True,
                                        capture_output=True, check=False, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Example validation:", result.stderr)
                operations = yaml_lite.loads(result.stdout)["operations"]
                self.assertTrue(operations)
                self.assertTrue(all(entry["status"] in {"checked", "done"} for entry in operations))
                after = {path.relative_to(self.root): (path.read_bytes(), path.stat().st_mtime_ns)
                         for path in self.root.rglob("*") if path.is_file()}
                self.assertEqual(before, after, "checking the example changed files")

    def test_new_alias_and_delegating_frontends_cannot_miss_discovery(self):
        scripts = self.root / "skills" / "group" / "future" / "scripts"
        scripts.mkdir(parents=True)
        self.env["PYTHONPATH"] = str(SKILLS / "_lib")
        nested = scripts / "nested"
        nested.mkdir()
        (nested / "alias.py").write_text(
            "from cli_tolerance import TolerantParser as Parser, parse as read\n"
            "read(Parser())\n", encoding="utf-8")
        root_scripts = self.root / "scripts"
        root_scripts.mkdir()
        (root_scripts / "helper.py").write_text(
            "from cli_tolerance import TolerantParser, parse\n"
            "def main():\n    parse(TolerantParser())\n", encoding="utf-8")
        (root_scripts / "delegating.py").write_text("from helper import main\nmain()\n", encoding="utf-8")
        discovered = help_tools(self.root, self.run_script)
        self.assertEqual({path.name for path in discovered}, {"alias.py", "delegating.py"})
        for text in discovered.values():
            with self.assertRaisesRegex(AssertionError, "no input document"):
                printed_example(text)

    def test_a_new_dry_run_tool_needs_an_explicit_safe_fixture(self):
        self.env["PYTHONPATH"] = str(SKILLS / "_lib")
        script = self.root / "new_tool.py"
        script.write_text(
            "from cli_tolerance import TolerantParser, parse, run_with_input\n"
            "import sys\n"
            "def main(argv):\n"
            "    parser = TolerantParser()\n"
            "    parser.add_argument('--name')\n"
            "    parser.add_argument('--dry-run', action='store_true')\n"
            "    parse(parser, argv)\n"
            "    raise AssertionError('operation ran')\n"
            "sys.exit(run_with_input(main, sys.argv[1:]))\n", encoding="utf-8")
        runner = Path(__file__).with_name("cli_help_example_support.py")
        result = subprocess.run([sys.executable, str(runner), str(script), str(SKILLS / "_lib"),
                                 "--input", self.document('name: "Future worker"\n')], cwd=self.root,
                                env=self.env, text=True, capture_output=True, check=False, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("new dry-run tool needs a safe dependency fixture", result.stderr)
        self.assertNotIn("operation ran", result.stderr)
