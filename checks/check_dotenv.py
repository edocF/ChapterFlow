"""配置优先级检查：进程环境 > 项目 .env > JSON 配置 > 默认值。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chapterflow.config.schema import Config


class DotenvChecks(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        self.temp = tempfile.TemporaryDirectory(prefix=".dotenv-check-", dir=self.project)
        self.directory = Path(self.temp.name).resolve()
        assert self.directory.is_relative_to(self.project)
        self.addCleanup(self.temp.cleanup)
        self.env_file = self.directory / ".env"
        self.env_file.write_text("CHAPTERFLOW_AGENTS__DEFAULTS__MODEL=dotenv-model\n", encoding="utf-8")

    def test_dotenv_overrides_json_without_discarding_other_fields(self):
        with patch.dict(os.environ, {}, clear=True):
            config = Config(_env_file=self.env_file, agents={"defaults": {"model": "json-model", "temperature": 0.3}})
        self.assertEqual(config.agents.defaults.model, "dotenv-model")
        self.assertEqual(config.agents.defaults.temperature, 0.3)

    def test_process_environment_overrides_dotenv(self):
        with patch.dict(os.environ, {"CHAPTERFLOW_AGENTS__DEFAULTS__MODEL": "process-model"}, clear=True):
            config = Config(_env_file=self.env_file, agents={"defaults": {"model": "json-model"}})
        self.assertEqual(config.agents.defaults.model, "process-model")


if __name__ == "__main__":
    unittest.main(verbosity=2)
