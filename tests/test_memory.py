"""Tests for scripts/memory.py — memory between chats in a private branch of the person's own repo.

Every test uses a local bare repository as the "GitHub" remote; no network.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "memory.py"


def sh(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.remote = self.tmp / "remote.git"
        sh("git", "init", "-q", "--bare", str(self.remote), cwd=self.tmp)
        seed = self.clone("seed")
        (seed / ".gitignore").write_text(".user-profile/\n", encoding="utf-8")
        sh("git", "add", ".gitignore", cwd=seed)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init", cwd=seed)
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=seed)

    def tearDown(self):
        self._tmp.cleanup()

    def clone(self, name):
        target = self.tmp / name
        sh("git", "clone", "-q", str(self.remote), str(target), cwd=self.tmp)
        return target

    def run_memory(self, root, *args, visibility="private", extra_env=None):
        env = {**os.environ, "AI_LAB_MEMORY_VISIBILITY": visibility, **(extra_env or {})}
        env.pop("CLAUDE_PROJECT_DIR", None)
        return subprocess.run([sys.executable, str(SCRIPT), *args, "--root", str(root)], capture_output=True,
                              text=True, env=env, timeout=60, input="{}")

    def write(self, root, rel, text):
        path = root / ".user-profile" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, root, rel):
        return (root / ".user-profile" / rel).read_text(encoding="utf-8")

    def branch_files(self):
        out = subprocess.run(["git", "--git-dir", str(self.remote), "ls-tree", "-r", "--name-only", "ai-lab-memory"],
                             capture_output=True, text=True)
        return set(out.stdout.split()) if out.returncode == 0 else set()

    def test_new_chat_restores_profile(self):
        a = self.clone("a")
        self.write(a, "voice.md", "мій голос")
        self.write(a, "session-log.md", "| справа |")
        self.assertEqual(self.run_memory(a, "sync").returncode, 0)
        b = self.clone("b")
        result = self.run_memory(b, "sync", "--hook", "session-start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read(b, "voice.md"), "мій голос")
        ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ПАМ'ЯТЬ", ctx)

    def test_main_is_untouched_and_branch_has_only_profile(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        self.run_memory(a, "sync")
        self.assertEqual(self.branch_files(), {"README.md", "profile/voice.md"})
        main = subprocess.run(["git", "--git-dir", str(self.remote), "ls-tree", "-r", "--name-only", "main"],
                              capture_output=True, text=True).stdout.split()
        self.assertEqual(main, [".gitignore"])

    def test_changes_from_two_chats_are_combined(self):
        a = self.clone("a")
        self.write(a, "voice.md", "v1")
        self.run_memory(a, "sync")
        b = self.clone("b")
        self.run_memory(b, "sync")
        self.write(b, "voice.md", "v2 from b")
        self.run_memory(b, "sync", "--if-changed")
        self.write(a, "audience.md", "аудиторія")
        self.run_memory(a, "sync", "--if-changed")
        self.assertEqual(self.read(a, "voice.md"), "v2 from b")
        self.run_memory(b, "sync")
        self.assertEqual(self.read(b, "audience.md"), "аудиторія")

    def test_same_file_changed_in_both_keeps_both_versions(self):
        a = self.clone("a")
        self.write(a, "voice.md", "base")
        self.run_memory(a, "sync")
        b = self.clone("b")
        self.run_memory(b, "sync")
        self.write(a, "voice.md", "from a")
        self.write(b, "voice.md", "from b")
        self.run_memory(a, "sync")
        result = self.run_memory(b, "sync", "--json")
        report = json.loads(result.stdout)
        self.assertEqual(self.read(b, "voice.md"), "from b")
        copies = [p for p in (b / ".user-profile").iterdir() if p.name.startswith("voice.conflict-")]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_text(encoding="utf-8"), "from a")
        self.assertTrue(report["conflicts"])

    def test_media_and_secrets_are_never_saved(self):
        a = self.clone("a")
        self.write(a, "voice.md", "ok")
        (a / ".user-profile" / "photo.jpg").write_bytes(b"\xff\xd8")
        self.write(a, "sources.md", "token: " + "ghp_" + "a" * 36)  # built at runtime: no token-like text in the repo
        report = json.loads(self.run_memory(a, "sync", "--json").stdout)
        self.assertEqual(self.branch_files(), {"README.md", "profile/voice.md"})
        self.assertTrue(any("sources.md" in s for s in report["skipped"]))

    def test_public_repository_is_refused(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        result = self.run_memory(a, "sync", visibility="public")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.branch_files(), set())
        hook = self.run_memory(a, "sync", "--hook", "stop", visibility="public")
        self.assertEqual(hook.returncode, 0)
        self.assertIn("публічний", json.loads(hook.stdout)["systemMessage"])
        again = self.run_memory(a, "sync", "--hook", "stop", visibility="public")
        self.assertEqual(again.stdout.strip(), "", "the same error is not repeated after every answer")

    def test_switch_off(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        self.run_memory(a, "sync", extra_env={"AI_LAB_MEMORY": "off"})
        self.assertEqual(self.branch_files(), set())

    def test_stop_hook_without_changes_is_silent(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        self.run_memory(a, "sync")
        result = self.run_memory(a, "sync", "--if-changed", "--hook", "stop")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, ""))

    def test_hook_never_fails_outside_git(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        result = self.run_memory(plain, "sync", "--hook", "session-start")
        self.assertEqual(result.returncode, 0)

    def test_local_deletion_is_saved(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        self.write(a, "old.md", "y")
        self.run_memory(a, "sync")
        (a / ".user-profile" / "old.md").unlink()
        self.run_memory(a, "sync", "--if-changed")
        self.assertEqual(self.branch_files(), {"README.md", "profile/voice.md"})

    def test_deleting_the_whole_folder_restores_instead_of_wiping(self):
        a = self.clone("a")
        self.write(a, "voice.md", "x")
        self.run_memory(a, "sync")
        import shutil
        shutil.rmtree(a / ".user-profile")
        self.run_memory(a, "sync")
        self.assertEqual(self.read(a, "voice.md"), "x")
        self.assertIn("profile/voice.md", self.branch_files())

    def test_env_check_runs_after_restore(self):
        a, b = self.clone("a"), self.clone("b")
        self.write(a, "onboarding-status.json", '{"status": "in_progress"}')
        self.run_memory(a, "sync")
        result = self.run_memory(b, "sync", "--hook", "session-start", "--with-env-check")
        ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("[AI LAB — СЕРЕДОВИЩЕ]", ctx)
        self.assertIn("Профіль відновлено", ctx)
        self.assertNotIn("Ще не створений", ctx)      # the check saw the restored profile

    def test_stale_error_is_cleared_before_env_check(self):
        b = self.clone("b")
        gdir = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=b, capture_output=True,
                                   text=True, check=True).stdout.strip())
        (gdir / "ai-lab-memory-last-error.txt").write_text("old failure", encoding="utf-8")
        result = self.run_memory(b, "sync", "--hook", "session-start", "--with-env-check")
        self.assertNotIn("old failure", result.stdout)

    def test_transient_errors_are_explained(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("memory_mod", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        err = "fatal: could not read Username for 'https://github.com': terminal prompts disabled"
        self.assertTrue(mod.is_transient(err))
        self.assertIn("тимчасово", mod.explain(err))
        self.assertFalse(mod.is_transient("! [rejected] non-fast-forward"))

    # ── several clients in one repository ─────────────────────────────────────

    def clients_on(self, root, clients=None):
        (root / "ai-lab-clients.json").write_text(json.dumps({"clients": clients or {"anna": "Анна", "olena": "Олена"}},
                                                             ensure_ascii=False), encoding="utf-8")

    def client_branch_files(self, client):
        out = subprocess.run(["git", "--git-dir", str(self.remote), "ls-tree", "-r", "--name-only",
                              f"ai-lab-memory-{client}"], capture_output=True, text=True)
        return set(out.stdout.split()) if out.returncode == 0 else set()

    def test_clients_mode_refuses_without_a_client(self):
        a = self.clone("a")
        self.clients_on(a)
        self.write(a, "voice.md", "голос")
        result = self.run_memory(a, "sync")
        self.assertEqual(result.returncode, 1)
        self.assertIn("не названо клієнта", result.stdout)
        self.assertEqual(self.branch_files(), set())
        self.assertEqual(self.client_branch_files("anna"), set())

    def test_clients_mode_refuses_an_unknown_client(self):
        a = self.clone("a")
        self.clients_on(a)
        result = self.run_memory(a, "sync", "--client", "anya")
        self.assertEqual(result.returncode, 1)
        self.assertIn("немає в ai-lab-clients.json", result.stdout)

    def test_client_named_without_clients_mode_is_refused(self):
        a = self.clone("a")
        self.write(a, "voice.md", "голос")
        result = self.run_memory(a, "sync", "--client", "anna")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.branch_files(), set())

    def test_broken_clients_file_never_falls_back_to_the_shared_branch(self):
        a = self.clone("a")
        (a / "ai-lab-clients.json").write_text("{не json", encoding="utf-8")
        self.write(a, "voice.md", "голос")
        result = self.run_memory(a, "sync", extra_env={"AI_LAB_CLIENT": "anna"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.branch_files(), set())

    def test_each_client_gets_own_branch_and_profile(self):
        a = self.clone("a")
        self.clients_on(a)
        self.assertEqual(self.run_memory(a, "sync", "--client", "anna").returncode, 0)  # chat start: empty profile
        self.write(a, "voice.md", "голос Анни")
        self.assertEqual(self.run_memory(a, "sync", "--client", "anna").returncode, 0)
        b = self.clone("b")
        self.clients_on(b)
        self.run_memory(b, "sync", "--client", "olena")
        self.write(b, "voice.md", "голос Олени")
        self.assertEqual(self.run_memory(b, "sync", "--client", "olena").returncode, 0)
        self.assertEqual(self.client_branch_files("anna"), {"README.md", "profile/voice.md"})
        self.assertEqual(self.branch_files(), set())
        c = self.clone("c")
        self.clients_on(c)
        result = self.run_memory(c, "sync", "--hook", "session-start", extra_env={"AI_LAB_CLIENT": "olena"})
        self.assertEqual(self.read(c, "voice.md"), "голос Олени")
        self.assertIn("Олена", json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_profile_of_another_client_is_never_saved(self):
        a = self.clone("a")
        self.clients_on(a)
        self.assertEqual(self.run_memory(a, "sync", "--client", "anna").returncode, 0)  # chat start: empty profile
        self.write(a, "voice.md", "голос Анни")
        self.assertEqual(self.run_memory(a, "sync", "--client", "anna").returncode, 0)
        result = self.run_memory(a, "sync", "--client", "olena")
        self.assertEqual(result.returncode, 1)
        self.assertIn("профіль клієнта «anna»", result.stdout)
        self.assertEqual(self.client_branch_files("olena"), set())
        self.assertEqual(self.read(a, "voice.md"), "голос Анни")

    def test_unmarked_profile_needs_adopt(self):
        a = self.clone("a")
        self.clients_on(a)
        self.write(a, "voice.md", "голос")
        result = self.run_memory(a, "sync", "--client", "anna")
        self.assertEqual(result.returncode, 1)
        self.assertIn("не відомо, чий", result.stdout)
        self.assertEqual(self.run_memory(a, "sync", "--client", "anna", "--adopt").returncode, 0)
        self.assertEqual(self.client_branch_files("anna"), {"README.md", "profile/voice.md"})

    def test_hook_without_client_restores_nothing(self):
        a = self.clone("a")
        self.clients_on(a)
        self.run_memory(a, "sync", "--client", "anna")
        self.write(a, "voice.md", "голос Анни")
        self.run_memory(a, "sync", "--client", "anna")
        b = self.clone("b")
        self.clients_on(b)
        result = self.run_memory(b, "sync", "--hook", "session-start")
        self.assertEqual(result.returncode, 0)
        self.assertFalse((b / ".user-profile" / "voice.md").exists())
        self.assertIn("не названо клієнта", result.stdout)

    def test_settings_register_both_hooks(self):
        settings = json.loads((SCRIPT.parent.parent / ".claude" / "settings.json").read_text(encoding="utf-8"))
        start = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        stop = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("memory.py", start)
        self.assertIn("--if-changed", stop)


if __name__ == "__main__":
    unittest.main()
