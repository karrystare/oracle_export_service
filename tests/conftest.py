import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from export_service.config import Settings
from export_service.main import create_app

_TEMP_VARS = ("TEMP", "TMP", "TMPDIR")


@pytest.fixture(autouse=True)
def _restore_process_temp(monkeypatch):
    """App startup rewrites the process temp settings; put them back after each test."""
    for name in _TEMP_VARS:
        original = os.environ.get(name)
        monkeypatch.setenv(name, original if original is not None else "unset")
        if original is None:
            monkeypatch.delenv(name)
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)


@pytest.fixture
def var_dir(tmp_path):
    return tmp_path / "var"


@pytest.fixture
def settings(var_dir):
    return Settings(var_dir=var_dir, _env_file=None)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client
