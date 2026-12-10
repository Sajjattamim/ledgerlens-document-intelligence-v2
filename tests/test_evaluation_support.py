"""Expose the repo-root evaluation package for pytest's console entry point.

The backend lives on a separate import path. Limit this change to the requesting
module; do not change the environment for the rest of the repository's suite.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def evaluation_path():
    with pytest.MonkeyPatch.context() as context:
        context.syspath_prepend(str(ROOT))
        context.setenv("LEDGERLENS_LLM_ENABLED", "0")
        yield
