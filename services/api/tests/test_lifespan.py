import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import Settings
from main import app


class WorkerLifespanTests(unittest.TestCase):
    def run_app(self, **settings):
        with patch("main.get_settings", return_value=Settings(_env_file=None, **settings)), \
                patch("main.start_in_background") as start:
            with TestClient(app):
                pass
        return start

    def test_worker_starts_with_the_api_when_enabled(self):
        start = self.run_app(run_worker=True)
        start.assert_called_once()
        # The stop event is set when the app shuts down.
        self.assertTrue(start.call_args.args[0].is_set())

    def test_worker_is_off_by_default(self):
        self.run_app().assert_not_called()


if __name__ == "__main__":
    unittest.main()
