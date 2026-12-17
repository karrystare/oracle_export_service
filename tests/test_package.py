"""The offline package (spec §12.1, ADR 0005): built by deploy.bat, unzipped and run on an offline server."""

import importlib.util
import zipfile
from pathlib import Path

import pytest

from conftest import make_settings
from export_service import config

ROOT = Path(__file__).resolve().parents[1]


def load_builder():
    spec = importlib.util.spec_from_file_location("build_package", ROOT / "scripts" / "build_package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load_builder()


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path):
    """A source checkout as the build machine has it, secrets and runtime state included."""
    root = tmp_path / "checkout"
    write(root / "pyproject.toml", '[project]\nname = "export-service"\nversion = "1.2.3"\n')
    write(root / "src/export_service/__init__.py")
    write(root / "src/export_service/web/templates/base.html")
    write(root / "src/export_service/__pycache__/config.cpython-312.pyc")
    write(root / "docs/manual-checks.md")
    for name in ("run.bat", ".env.example", "README.md"):
        write(root / name)
    write(root / ".env", "APP_SECRET_KEY=real-secret")
    write(root / "var/app.db")
    write(root / ".venv/pyvenv.cfg")
    return root


@pytest.fixture
def python_home(tmp_path):
    home = tmp_path / "cpython-3.12"
    write(home / "python.exe")
    write(home / "Lib/os.py")
    write(home / "Lib/__pycache__/os.cpython-312.pyc")
    return home


class Installer:
    """Stands in for uv pip install --target: puts a package where it's told."""

    def __init__(self) -> None:
        self.calls: list[tuple[Path, Path]] = []

    def __call__(self, python: Path, target: Path) -> None:
        self.calls.append((python, target))
        write(target / "pandas/__init__.py")


def names_in(zip_path: Path) -> set[str]:
    with zipfile.ZipFile(zip_path) as package:
        return set(package.namelist())


def test_the_zip_holds_python_the_locked_packages_the_app_instant_client_and_the_scripts(
        project, python_home, tmp_path):
    instant_client = write(tmp_path / "instantclient_23_6/oci.dll").parent
    install = Installer()

    zip_path, warnings = builder.build(project, python_home, install, instant_client)

    assert zip_path == project / "dist" / "oracle_export_service-1.2.3.zip"
    assert warnings == []
    top = "oracle_export_service/"  # the same for every version, so an upgrade unzips over the old folder
    assert {top + name for name in (
        "python/python.exe", "python/Lib/os.py", "site-packages/pandas/__init__.py", "app/export_service/__init__.py",
        "app/export_service/web/templates/base.html", "instantclient/oci.dll", "run.bat", ".env.example", "README.md",
        "docs/manual-checks.md",
    )} <= names_in(zip_path)
    [(python, target)] = install.calls
    assert python.name == "python.exe" and python.parent.name == "python", "installed for the bundled Python"
    assert target.name == "site-packages"


def test_the_zip_never_holds_var_env_a_virtual_environment_or_bytecode(project, python_home, tmp_path):
    zip_path, _ = builder.build(project, python_home, Installer(), None)

    for name in names_in(zip_path):
        parts = name.split("/")
        assert parts[1] not in ("var", ".env", ".venv", "dist", "tests", "src"), name
        assert "__pycache__" not in parts and not name.endswith((".pyc", "pyvenv.cfg")), name


def test_without_instant_client_the_build_warns_and_still_builds(project, python_home):
    zip_path, warnings = builder.build(project, python_home, Installer(), None)

    assert zip_path.is_file()
    [warning] = warnings
    assert "INSTANT_CLIENT_DIR" in warning
    assert not any("/instantclient/" in name for name in names_in(zip_path))


def test_each_build_starts_from_an_empty_folder(project, python_home):
    stale = write(project / "dist/oracle_export_service-1.2.3/app/export_service/removed_module.py")

    zip_path, _ = builder.build(project, python_home, Installer(), None)

    assert not stale.exists()
    assert "oracle_export_service/app/export_service/removed_module.py" not in names_in(zip_path)


def test_a_virtual_environment_is_never_packaged_as_python(project, tmp_path):
    venv = tmp_path / ".venv"
    write(venv / "pyvenv.cfg", "home = C:\\somewhere\\else")
    write(venv / "python.exe")

    with pytest.raises(builder.PackagingRefused, match="virtual environment"):
        builder.build(project, venv, Installer(), None)
    assert not (project / "dist" / "oracle_export_service-1.2.3.zip").exists()


def test_an_instant_client_folder_that_is_not_there_stops_the_build(project, python_home, tmp_path):
    with pytest.raises(builder.PackagingRefused, match="INSTANT_CLIENT_DIR"):
        builder.build(project, python_home, Installer(), tmp_path / "missing")


# Running from the package -------------------------------------------------------------------------

def test_a_bundled_instant_client_is_used_unless_another_folder_is_set(monkeypatch, tmp_path, var_dir):
    monkeypatch.delenv("ORACLE_CLIENT_LIB_DIR", raising=False)
    monkeypatch.setattr(config, "APP_HOME", tmp_path)
    assert make_settings(var_dir).oracle_client_lib_dir is None, "no bundled folder, nothing set"

    (tmp_path / "instantclient").mkdir()
    assert make_settings(var_dir).oracle_client_lib_dir == tmp_path / "instantclient"
    assert make_settings(var_dir, oracle_client_lib_dir=tmp_path / "other").oracle_client_lib_dir == tmp_path / "other"


def test_run_bat_uses_the_bundled_python_when_there_is_one_and_keeps_temp_files_local():
    script = (ROOT / "run.bat").read_text(encoding="utf-8")

    assert 'if exist "%~dp0python\\python.exe"' in script
    assert 'set "PYTHONPATH=%~dp0site-packages;%~dp0app"' in script
    assert '"%~dp0python\\python.exe" -m export_service' in script
    assert "uv run --frozen export-service" in script, "a source checkout still runs through uv"
    for name in ("TEMP", "TMP", "TMPDIR"):
        assert f'set "{name}=%APP_TMP%"' in script


def test_deploy_bat_tests_before_it_packages_and_stops_on_failure():
    script = (ROOT / "deploy.bat").read_text(encoding="utf-8")

    sync, tests, build = (script.index(step) for step in (
        "uv sync --frozen", "uv run --frozen pytest", "scripts\\build_package.py"))
    assert sync < tests < build
    assert script.count("|| goto :failed") == 3


def test_if_a_later_change_copied_the_env_file_the_build_would_refuse(project, python_home, monkeypatch):
    monkeypatch.setattr(builder, "SCRIPTS", builder.SCRIPTS + (".env",))

    with pytest.raises(builder.PackagingRefused, match=r"\.env"):
        builder.build(project, python_home, Installer(), None)
    assert not (project / "dist" / "oracle_export_service-1.2.3.zip").exists()
