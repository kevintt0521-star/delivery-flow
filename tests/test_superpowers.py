import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from delivery_flow import git
from delivery_flow import superpowers as sp
from tools.demo import ROOT, init


class Superpowers(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(tmp))
        Path(".deps").mkdir()
        Path(".deps/superpowers").symlink_to(ROOT / ".deps/superpowers")
        self.tree = Path("business repo").resolve()
        init(self.tree)
        git.git(self.tree, "commit", "--allow-empty", "-m", "base")
        self.plan = Path("frozen plan.md").resolve()
        self.plan.write_text(
            "# Plan\n## Global Constraints\nShared rule\n### Task 1: T-02\nFirst step\n### Task 2: T-04\nSecond step\n"
        )
        self.logs = Path("logs")

    def test_native_scripts(self):
        self.assertEqual(sp.check_install(), "v7.1.0")
        sp.validate_plan(self.plan, [{"task_id": "T-02"}, {"task_id": "T-04"}])
        base = git.head(self.tree)
        brief = sp.start(self.tree, self.plan, 2, base, self.logs)
        self.assertIn("Shared rule", brief)
        self.assertIn("Second step", brief)
        self.assertNotIn("First step", brief)
        (self.tree / "change").write_text("feature")
        git.git(self.tree, "add", "change")
        git.git(self.tree, "commit", "-m", "T-04")
        sha = git.head(self.tree)
        with self.assertRaisesRegex(ValueError, "task-done"):
            sp.complete(self.tree, self.plan, 2, base, [["false"], ["true"]], self.logs)
        self.assertFalse((self.logs / "progress.md").exists())
        cmds = [["echo", "one"], ["echo", "two words"]]
        sp.complete(self.tree, self.plan, 2, base, cmds, self.logs)
        # Crash after upstream append, before registering the receipt.
        (self.logs / "progress.md").unlink()
        sp.complete(self.tree, self.plan, 2, base, cmds, self.logs)
        ledger = (self.logs / "progress.md").read_text()
        self.assertEqual(ledger.count("Task 2: complete"), 1)
        self.assertIn(f"{base[:7]}..{sha[:7]}", ledger)
        self.assertEqual((self.logs / "task-2-tests.log").read_text(), "one\ntwo words\n")
        sp.review(self.tree, self.plan, base, sha, self.logs)
        package = (self.logs / "review.diff").read_text()
        self.assertIn(f"{base}..{sha}", package)
        self.assertIn("+feature", package)
        git.clean(self.tree)

    def test_wrong_mapping_and_missing_scripts(self):
        with self.assertRaises(ValueError):
            sp.validate_plan(self.plan, [{"task_id": "T-04"}])
        with patch.object(sp, "SKILLS", Path("missing")):
            with self.assertRaisesRegex(ValueError, "Superpowers"):
                sp.check_install()

    def test_worker_cannot_sign_ledger(self):
        base = git.head(self.tree)
        sp.start(self.tree, self.plan, 1, base, self.logs)
        ws = next((self.tree / ".superpowers/sdd").glob("*/plan-path")).parent
        (ws / "progress.md").write_text("Task 1: complete (forged)")
        with self.assertRaisesRegex(ValueError, "台账"):
            sp.check_ledger(self.tree, self.plan, self.logs)
