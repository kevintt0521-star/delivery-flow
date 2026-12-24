import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from delivery_flow import native
from delivery_flow.codex import invoke
from delivery_flow.core import read


class Native(unittest.TestCase):
    def setUp(self):
        self.logs = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID="parent"))
        self.enterContext(patch("delivery_flow.codex.subprocess.Popen", side_effect=AssertionError("CLI")))

    def test_native(self):
        result = {"artifacts": [{"id": "proposal", "content": "草稿"}]}

        def spawn(request):
            self.assertEqual(request["kind"], "spec-draft")
            self.assertEqual(request["cwd"], str(self.logs.resolve()))
            self.assertEqual(read(request["input"]), {"node": "spec.design"})
            self.assertEqual(request["reasoning_effort"], "medium")
            self.assertTrue(request["task_name"].startswith("df_spec_draft_"))
            self.assertEqual(Path(request["prompt"]), self.logs.resolve() / "prompt.md")
            prompt_md = Path(request["prompt"]).read_text()
            self.assertIn("# spec-draft prompt", prompt_md)
            self.assertIn("spec.design", prompt_md)
            with patch.dict(os.environ, CODEX_THREAD_ID="author"):
                native.reply(request["reply"], result)
                with self.assertRaises(FileExistsError):
                    native.reply(request["reply"], result)

        with patch.object(native, "announce", spawn):
            actual = invoke("model", {"node": "spec.design"}, "spec-draft", self.logs, self.logs, effort="medium")
        self.assertEqual(actual, (result, "author", None))
        self.assertEqual(read(self.logs / "result.json"), result)
        self.assertEqual(json.loads((self.logs / "events.jsonl").read_text())["thread_id"], "author")

    def test_dispatch_failure_stops_worker(self):
        def cancel(request):
            native.reply(request["reply"], {"error": "派发失败"})

        with patch.object(native, "announce", cancel), self.assertRaisesRegex(ValueError, "派发失败"):
            invoke("model", {}, "worker", self.logs, self.logs)
        self.assertFalse((self.logs / "result.json").exists())

    def test_refuse_parent_bad_schema_and_timeout(self):
        for sender, error in [("parent", "主会话"), ("agent", "required"), (None, "超时")]:
            def spawn(request):
                if sender:
                    with patch.dict(os.environ, CODEX_THREAD_ID=sender):
                        native.reply(request["reply"], {})

            with patch.object(native, "announce", spawn), self.assertRaisesRegex(Exception, error):
                invoke("model", {}, "gate-result", self.logs / str(sender), self.logs, timeout=0.01)
            self.assertFalse((self.logs / str(sender) / "result.json").exists())
