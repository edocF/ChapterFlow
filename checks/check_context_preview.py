"""Focused checks for the browser context preview; no model or remote calls."""

import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from chapterflow.agent.context import ContextBuilder
from chapterflow.cli.context_preview import build_snapshot, create_server


class ContextPreviewChecks(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        self.temp = tempfile.TemporaryDirectory(prefix=".context-check-", dir=self.project)
        self.workspace = Path(self.temp.name).resolve()
        self.assertTrue(self.workspace.is_relative_to(self.project))
        self.addCleanup(self.temp.cleanup)
        self.literal = '<script>alert("literal")</script>\n中文 & <tag>\n\n---\n\nkeep separators'
        (self.workspace / "AGENTS.md").write_text(self.literal, encoding="utf-8")
        self.builder = ContextBuilder(self.workspace)

    def test_snapshot_preserves_actual_prompt_and_separate_environment(self):
        # Capture the existing assembly behavior independently of the new section API.
        expected = "\n\n---\n\n".join([
            self.builder._get_identity(), self.builder._load_bootstrap_files(),
            self.builder.skills.get_skills_context(), self.builder.memory.get_memory_context(),
        ])
        snapshot = build_snapshot(self.builder)
        self.assertEqual(snapshot["system_prompt"], expected)
        self.assertEqual(self.builder.build_system_prompt(), expected)
        self.assertEqual("\n\n---\n\n".join(s["content"] for s in snapshot["sections"]), expected)
        self.assertIn(self.literal, snapshot["system_prompt"])
        self.assertNotIn("<current_time>", snapshot["system_prompt"])
        self.assertIn("<environment_context>", snapshot["environment"])
        self.assertEqual(snapshot["char_count"], len(expected))

    def test_empty_optional_sections_and_changed_section(self):
        (self.workspace / "AGENTS.md").unlink()
        self.builder.skills.builtin_skills = self.workspace / "absent-builtins"
        first = build_snapshot(self.builder)
        self.assertEqual([s["key"] for s in first["sections"]], ["identity", "memory"])
        self.assertEqual(len(first["sections"][-1]["sources"]), 1)
        self.builder.memory.write_summary("new summary")
        second = build_snapshot(self.builder)
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.assertEqual(first["sections"][0]["sha256"], second["sections"][0]["sha256"])
        self.assertNotEqual(first["sections"][-1]["sha256"], second["sections"][-1]["sha256"])

    def test_http_page_snapshot_raw_and_unknown_path(self):
        server = create_server(self.builder, port=0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        idle = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            # Browsers may preconnect without sending a request on that connection.
            with urlopen(base + "/", timeout=2) as response:
                page = response.read().decode("utf-8")
            self.assertIn("textContent", page)
            self.assertNotIn(self.literal, page)
            with urlopen(base + "/api/context") as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                snapshot = json.load(response)
            self.assertIn(self.literal, snapshot["system_prompt"])
            with urlopen(base + "/system-prompt.txt") as response:
                self.assertEqual(response.read().decode("utf-8"), snapshot["system_prompt"])
            with self.assertRaises(HTTPError) as error:
                urlopen(base + "/not-a-file")
            self.assertEqual(error.exception.code, 404)
        finally:
            idle.close()
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
