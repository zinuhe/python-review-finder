import os

import pytest
from pydantic_ai import models

# Safety net for every test: a test that tries to call a real model fails instead.
models.ALLOW_MODEL_REQUESTS = False


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep REVIEW_FINDER_* variables from the host out of the tests."""
    for key in list(os.environ):
        if key.startswith("REVIEW_FINDER_"):
            monkeypatch.delenv(key)
