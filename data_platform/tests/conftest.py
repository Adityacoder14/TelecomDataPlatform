"""Every test gets its own empty data folder, so tests never touch real data or each other."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import config   # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TDP_SOURCE", "demo")
    monkeypatch.delenv("TDP_SOURCE_URL", raising=False)
    original = config.DATA_DIR
    config.set_data_dir(tmp_path / "data")
    config.ensure_dirs()
    yield config.DATA_DIR
    config.set_data_dir(original)
