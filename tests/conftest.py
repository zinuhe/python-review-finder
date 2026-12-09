import os
from pathlib import Path

import pytest
from pydantic_ai import models

# Safety net for every test: a test that tries to call a real model fails instead.
models.ALLOW_MODEL_REQUESTS = False


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep REVIEW_FINDER_* variables and the project's real .env (with the Decodo key) out."""
    for key in list(os.environ):
        if key.startswith("REVIEW_FINDER_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)  # Settings reads ./.env
