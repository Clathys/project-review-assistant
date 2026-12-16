"""Run browser verification against a temporary API project library."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from review_api import create_app


if __name__ == "__main__":
    with TemporaryDirectory(prefix="review-ui-test-") as directory, patch(
        "core.llm_client.OpenAI", side_effect=AssertionError("Browser verification must stay offline")
    ):
        uvicorn.run(create_app(Path(directory) / "projects"), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
