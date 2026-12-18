"""Offline tests for scripts/private_fork_setup.sh, run in a throwaway clone with a local bare private remote."""

from __future__ import annotations

import shutil
import subprocess
import unittest

from git_test_support import git, git_env
from private_fork_test_support import PUBLIC_URL, SETUP, commit
from scratch_env import make_temp_dir

MARKER = "dotagents private-fork pre-push hook"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class SetupTest(unittest.TestCase):
    """Setup configures a clone once, changes nothing on a rerun, and never clobbers a foreign hook."""

    def setUp(self) -> None:
        self.tmp = make_temp_dir(self)
        self.backups = self.tmp / "backups"
        self.backups.mkdir()
        self.clone = self.tmp / "clone"
        git(self.tmp, "init", "--quiet", "--initial-branch=main", str(self.clone))
        commit(self.clone, "base")
        git(self.clone, "remote", "add", "origin", PUBLIC_URL)
        self.private = self.tmp / "private.git"
        git(self.tmp, "init", "--quiet", "--bare", str(self.private))
        git(self.clone, "push", "--quiet", str(self.private), "main:main", "main:priv")
        self.hook = self.clone / ".git" / "hooks" / "pre-push"

    def setup(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run setup with args and the local private remote's URL."""
        return self.run_setup(*args, str(self.private))

    def run_setup(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run setup with exactly args, saving originals under the test's backups folder."""
        return subprocess.run(["bash", str(SETUP), *args], cwd=self.clone, capture_output=True, text=True, check=False,
                              env={**git_env(), "TMPDIR": str(self.backups)})

    def saved(self, result: subprocess.CompletedProcess[str], name: str) -> str:
        """Return the text of the one saved original with this name, whose path setup printed."""
        paths = [path for path in self.backups.glob(f"dotagents-private-fork-*/**/{name}") if path.is_file()]
        self.assertEqual(len(paths), 1)
        self.assertRegex(str(paths[0]), r"-fork-\d{8}T\d{6}Z-")
        self.assertIn(str(paths[0]), result.stdout)
        return paths[0].read_text(encoding="utf-8")

    def state(self) -> tuple[str, str, dict[str, bytes]]:
        """Return the clone's local config, refs, and files outside the object store."""
        files = {str(path.relative_to(self.clone)): path.read_bytes()
                 for path in sorted(self.clone.rglob("*")) if path.is_file() and ".git/objects" not in str(path)
                 and not str(path).endswith(("FETCH_HEAD", "index"))}
        return git(self.clone, "config", "--local", "--list"), git(self.clone, "show-ref"), files

    def test_first_run_configures_and_second_run_changes_nothing(self) -> None:
        result = self.setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        config = dict(line.split("=", 1) for line in git(self.clone, "config", "--local", "--list").splitlines())
        self.assertEqual(config["remote.priv.url"], str(self.private))
        self.assertEqual(config["branch.priv.remote"], "priv")
        self.assertEqual(config["branch.priv.merge"], "refs/heads/priv")
        self.assertEqual(config["branch.priv.pushremote"], "priv")
        self.assertEqual(config["branch.priv.rebase"], "false")
        self.assertNotIn("pull.ff", config)
        self.assertIn(MARKER, self.hook.read_text(encoding="utf-8"))
        self.assertIn(PUBLIC_URL, (self.clone / "PRIVATE.md").read_text(encoding="utf-8"))
        for name in ("private-ci.yml", "guard-public-push.sh"):
            self.assertTrue((self.clone / ".private-fork" / name).is_file(), name)
        self.assertFalse((self.clone / ".private-fork" / "sync-upstream.sh").exists())
        self.assertEqual(config["dotagents.privateFork.mirror"], "main")
        self.assertEqual(config["dotagents.privateFork.provider"], "none")
        self.assertIn("just private-fork-sync install", result.stdout)
        self.assertIn("Next steps", result.stdout)
        self.assertEqual(git(self.clone, "log", "--oneline", "main"), git(self.clone, "log", "--oneline", "priv"))
        before = self.state()
        again = self.setup()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.state(), before)
        self.assertNotIn("wrote", again.stdout)

    def test_credentials_in_the_public_url_never_reach_the_copied_files(self) -> None:
        git(self.clone, "remote", "set-url", "origin", PUBLIC_URL.replace("https://", "https://user:Pw-q7Zx3@"))
        self.assertEqual(self.setup().returncode, 0)
        for name in ("PRIVATE.md", ".private-fork/private-ci.yml"):
            text = (self.clone / name).read_text(encoding="utf-8")
            self.assertNotIn("Pw-q7Zx3", text)
            self.assertIn(PUBLIC_URL, text)

    def test_the_private_push_url_is_recorded_after_every_rule(self) -> None:
        self.assertEqual(self.setup().returncode, 0)
        self.assertEqual(git(self.clone, "config", "dotagents.privateFork.privateUrl"), str(self.private))
        git(self.clone, "config", "url.https://private.example/.pushInsteadOf", f"{self.tmp}/")
        self.assertEqual(self.setup().returncode, 0)
        self.assertEqual(git(self.clone, "config", "dotagents.privateFork.privateUrl"),
                         "https://private.example/private.git")

    def test_the_provider_follows_the_private_host_and_a_hand_set_value_is_kept(self) -> None:
        for host, provider in (("github.com", "github"), ("gitlab.corp.example", "gitlab"),
                               ("git.corp.example", "none")):
            with self.subTest(host=host):
                git(self.clone, "config", f"url.git@{host}:owner/.pushInsteadOf", f"{self.tmp}/")
                subprocess.run(["git", "config", "--unset", "dotagents.privateFork.provider"], cwd=self.clone,
                               env=git_env(), check=False)
                result = self.setup()
                git(self.clone, "config", "--remove-section", f"url.git@{host}:owner/")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(git(self.clone, "config", "dotagents.privateFork.provider"), provider)
                self.assertEqual("note: the private host" in result.stdout, provider == "none")
        git(self.clone, "config", "dotagents.privateFork.provider", "gitlab")
        self.assertEqual(self.setup().returncode, 0)
        self.assertEqual(git(self.clone, "config", "dotagents.privateFork.provider"), "gitlab")

    def test_the_github_workflow_is_copied_only_for_a_github_provider(self) -> None:
        workflow = self.clone / ".github" / "workflows" / "private-fork-sync.yml"
        self.assertEqual(self.setup().returncode, 0)
        self.assertFalse(workflow.exists())
        git(self.clone, "config", "dotagents.privateFork.provider", "github")
        result = self.setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'UPSTREAM_URL: "{PUBLIC_URL}"', workflow.read_text(encoding="utf-8"))
        self.assertIn("SYNC_TOKEN", result.stdout)

    def test_a_private_remote_that_pushes_to_the_public_repository_is_refused(self) -> None:
        before = self.state()
        for url in (PUBLIC_URL, "pub:dotagents.git"):
            git(self.clone, "config", "url.https://public.example/owner/.insteadOf", "pub:")
            result = self.run_setup(url)
            git(self.clone, "config", "--unset", "url.https://public.example/owner/.insteadOf")
            self.assertEqual(result.returncode, 1)
            self.assertIn("pushes to the public repository", result.stderr)
        self.assertEqual(self.state()[1], before[1])
        git(self.clone, "remote", "add", "priv", str(self.private))
        git(self.clone, "config", "remote.priv.pushurl", PUBLIC_URL)
        before = self.state()
        self.assertEqual(self.setup().returncode, 1)
        self.assertEqual(self.state(), before)
        git(self.clone, "config", "--unset", "remote.priv.pushurl")
        git(self.clone, "config", f"url.{PUBLIC_URL}.pushInsteadOf", str(self.private))
        self.assertEqual(self.setup().returncode, 1)
        self.assertNotIn("privateurl", git(self.clone, "config", "--list").lower())

    def test_the_public_repository_is_refused_in_another_spelling(self) -> None:
        before = self.state()
        spellings = ("git@public.example:owner/dotagents.git", "ssh://git@public.example/owner/dotagents",
                     "ssh://git@public.example:22/owner/dotagents.git/",
                     "https://me:SECRET@Public.Example/Owner/Dotagents/",
                     "git@public.example:/owner/dotagents.git", PUBLIC_URL.replace("https:", "http:"),
                     PUBLIC_URL.replace(".example/", ".example:443/"), PUBLIC_URL.removesuffix(".git"))
        for url in spellings:
            with self.subTest(url=url):
                result = self.run_setup(url)
                self.assertEqual(result.returncode, 1)
                self.assertIn("pushes to the public repository", result.stderr)
                self.assertNotIn("SECRET", result.stdout + result.stderr)
                self.assertEqual(self.state(), before)
        other = self.run_setup("--dry-run", "https://public.example/me/dotagents.git")
        self.assertEqual(other.returncode, 0, other.stderr)

    def test_a_local_public_repository_is_refused_in_another_spelling(self) -> None:
        public = self.tmp / "public.git"
        git(self.clone, "remote", "set-url", "origin", str(public))
        before = self.state()
        for url in (f"file://{public}", f"{public}/", f"file://{public}/", str(public).removesuffix(".git")):
            with self.subTest(url=url):
                result = self.run_setup("--public-url", PUBLIC_URL, url)
                self.assertEqual(result.returncode, 1)
                self.assertIn("pushes to the public repository", result.stderr)
                self.assertEqual(self.state(), before)

    def test_the_recorded_private_url_is_shown_for_checking(self) -> None:
        url = "https://me:SECRET@private.example/x.git"
        git(self.clone, "config", "url.https://me:SECRET@private.example/real.git.pushInsteadOf", url)
        git(self.clone, "config", f"url.{self.private}.insteadOf", url)
        result = self.run_setup(url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"Check .*\n *https://private\.example/real\.git\n")
        self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_a_private_remote_with_two_push_urls_is_refused_before_any_change(self) -> None:
        git(self.clone, "remote", "add", "priv", str(self.private))
        for url in (str(self.private), PUBLIC_URL):
            git(self.clone, "remote", "set-url", "--push", "--add", "priv", url)
        before = self.state()
        result = self.setup()
        self.assertEqual(result.returncode, 1)
        self.assertIn("more than one push URL", result.stderr)
        self.assertEqual(self.state(), before)

    def test_a_changed_public_url_drops_the_fetched_public_main(self) -> None:
        self.assertEqual(self.setup().returncode, 0)
        git(self.clone, "update-ref", "refs/dotagents/public-main", "main")
        self.assertEqual(self.setup().returncode, 0)
        self.assertIn("refs/dotagents/public-main", git(self.clone, "show-ref"))
        self.assertEqual(self.setup("--public-url", "https://public.example/other/x.git", "--force").returncode, 0)
        self.assertNotIn("refs/dotagents/public-main", git(self.clone, "show-ref"))

    def test_hooks_path_outside_this_clone_stops_setup_before_any_change(self) -> None:
        shared = self.tmp / "shared-hooks"
        shared.mkdir()
        before = self.state()
        for value in (str(shared), ".githooks", str(self.tmp / "absent/hooks")):
            with self.subTest(value=value):
                git(self.clone, "config", "core.hooksPath", value)
                result = self.setup("--force")
                self.assertEqual(result.returncode, 1)
                self.assertIn("core.hooksPath", result.stderr)
                self.assertIn("To chain it", result.stderr)
                git(self.clone, "config", "--unset", "core.hooksPath")
                self.assertEqual(self.state(), before)
                self.assertEqual(list(shared.iterdir()), [])
        shutil.rmtree(self.clone / ".git/hooks", ignore_errors=True)
        (self.clone / ".git/hooks").symlink_to(shared)
        self.assertEqual(self.setup().returncode, 1)
        self.assertEqual(list(shared.iterdir()), [])
        (self.clone / ".git/hooks").unlink()
        git(self.clone, "config", "core.hooksPath", str(self.clone / ".git/hooks"))
        self.assertEqual(self.setup().returncode, 0)
        self.assertTrue(self.hook.is_file())

    def test_forced_hook_replaces_a_link_instead_of_writing_through_it(self) -> None:
        shared = self.tmp / "shared-pre-push"
        shared.write_text("#!/bin/sh\necho shared\n", encoding="utf-8")
        self.hook.parent.mkdir(parents=True, exist_ok=True)
        self.hook.symlink_to(shared)
        self.assertEqual(self.setup("--force").returncode, 0)
        self.assertEqual(shared.read_text(encoding="utf-8"), "#!/bin/sh\necho shared\n")
        self.assertIn(MARKER, self.hook.read_text(encoding="utf-8"))

    def test_credentials_are_never_printed(self) -> None:
        url = "https://me:SECRET@private.example/x.git"
        git(self.clone, "config", f"url.{self.private}.insteadOf", url)
        runs = [["--dry-run", url], [url], [url, url]]
        git(self.clone, "remote", "add", "other", url)
        runs.append(["--remote", "other", "--dry-run", url.replace("me:", "you:")])
        runs.append(["--remote", "lost", url.replace("me:", "you:").replace("https://", "nosuch://")])
        for args in runs:
            with self.subTest(args=args):
                result = self.run_setup(*args)
                self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_printed_first_pushes_fill_an_empty_private_remote(self) -> None:
        shutil.rmtree(self.private)
        git(self.tmp, "init", "--quiet", "--bare", str(self.private))
        git(self.clone, "update-ref", "refs/remotes/origin/main", "main")
        result = self.setup("--mirror", "mirror")
        self.assertEqual(result.returncode, 0, result.stderr)
        pushes = [line.split(": ", 1)[1].split() for line in result.stdout.splitlines() if ": git push " in line]
        self.assertEqual(len(pushes), 2)
        for command in pushes:
            git(self.clone, *command[1:])
        self.assertEqual(git(self.private, "for-each-ref", "--format=%(refname)").split(),
                         ["refs/heads/mirror", "refs/heads/priv"])

    def test_an_existing_private_remote_is_repointed(self) -> None:
        git(self.clone, "remote", "add", "priv", "https://elsewhere.example/x.git")
        self.assertEqual(self.setup().returncode, 0)
        self.assertEqual(git(self.clone, "remote", "get-url", "priv"), str(self.private))

    def test_foreign_hook_is_refused_without_force_and_saved_with_it(self) -> None:
        self.hook.parent.mkdir(parents=True, exist_ok=True)
        self.hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        refused = self.setup()
        self.assertEqual(refused.returncode, 1)
        self.assertIn("--force", refused.stderr)
        self.assertEqual(self.hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        forced = self.setup("--force")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertEqual(self.saved(forced, "pre-push"), "#!/bin/sh\necho mine\n")
        self.assertEqual([path.name for path in self.hook.parent.glob("pre-push*") if path.suffix != ".sample"],
                         ["pre-push"])
        self.assertIn(MARKER, self.hook.read_text(encoding="utf-8"))

    def test_changed_template_is_kept_without_force_and_saved_outside_the_repository_with_it(self) -> None:
        self.setup()
        guide = self.clone / "PRIVATE.md"
        guide.write_text("my notes\n", encoding="utf-8")
        kept = self.setup()
        self.assertIn("left alone", kept.stderr)
        self.assertEqual(guide.read_text(encoding="utf-8"), "my notes\n")
        dry = self.setup("--force", "--dry-run")
        self.assertIn("would: wrote PRIVATE.md", dry.stdout)
        self.assertEqual(list(self.backups.glob("dotagents-*")), [])
        before = set(self.state()[2])
        forced = self.setup("--force")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertEqual(self.saved(forced, "PRIVATE.md"), "my notes\n")
        self.assertIn(PUBLIC_URL, guide.read_text(encoding="utf-8"))
        self.assertEqual(set(self.state()[2]), before)

    def test_ssh_public_remote_is_mapped_to_https_with_a_note(self) -> None:
        for url in ("git@public.example:owner/dotagents.git", "ssh://git@public.example/owner/dotagents.git",
                    "ssh://git@public.example:22/owner/dotagents.git"):
            with self.subTest(url=url):
                git(self.clone, "remote", "set-url", "origin", url)
                result = self.setup()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Note: the sync job cannot fetch over ssh; using {PUBLIC_URL}", result.stdout)
                self.assertIn(f'UPSTREAM_URL: "{PUBLIC_URL}"',
                              (self.clone / ".private-fork/private-ci.yml").read_text(encoding="utf-8"))
                self.assertEqual(git(self.clone, "config", "dotagents.privateFork.publicUrl"), PUBLIC_URL)

    def test_unclear_public_url_is_an_error_until_one_is_given(self) -> None:
        for url in ("git@public-alias:owner/x.git", "ssh://git@public.example:2222/owner/x.git",
                    "ssh://git@public.example/~me/x.git", "git@public.example:/srv/x.git", "/srv/x.git",
                    "git://public.example/x.git"):
            with self.subTest(url=url):
                git(self.clone, "remote", "set-url", "origin", url)
                before = self.state()
                result = self.setup()
                self.assertEqual(result.returncode, 1)
                self.assertIn("--public-url https://", result.stderr)
                self.assertEqual(self.state(), before)
        self.assertEqual(self.setup("--public-url", "git@public.example:x").returncode, 1)
        self.assertEqual(self.setup("--public-url", PUBLIC_URL).returncode, 0)
        self.assertEqual(git(self.clone, "config", "dotagents.privateFork.publicUrl"), PUBLIC_URL)

    def test_dry_run_changes_nothing(self) -> None:
        before = self.state()
        result = self.setup("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would: added remote priv", result.stdout)
        self.assertEqual(self.state(), before)

    def test_missing_public_remote_is_an_error(self) -> None:
        result = self.setup("--public-remote", "nope")
        self.assertEqual(result.returncode, 1)
        self.assertIn("'nope' does not exist", result.stderr)

    def test_custom_names_reach_the_config_and_the_pipeline(self) -> None:
        result = self.setup("--remote", "vault", "--branch", "priv", "--mirror", "mirror")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.clone, "config", "dotagents.privateFork.remote"), "vault")
        self.assertIn("SYNC_MIRROR_BRANCH: \"mirror\"",
                      (self.clone / ".private-fork/private-ci.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
