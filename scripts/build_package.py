"""Build the offline package (spec §12.1, ADR 0005). deploy.bat runs this once the tests have passed.

The package is a portable CPython from uv, the locked dependencies installed into a plain site-packages folder,
the app, and optionally Oracle Instant Client. There is no virtual environment: a venv records absolute paths
and breaks once unzipped into another folder on another machine. The zip never holds var\\ or .env.
"""

import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path

NAME = "oracle_export_service"
# The zip's one top folder, the same for every version, so an upgrade unzips over the old folder.
TOP = NAME
SCRIPTS = ("run.bat", ".env.example", "README.md")
DOCS = ("docs/manual-checks.md",)
BYTECODE = shutil.ignore_patterns("__pycache__", "*.pyc")

Install = Callable[[Path, Path], None]  # (bundled python.exe, site-packages folder)


class PackagingRefused(RuntimeError):
    """The package would be broken or would hold something it must not."""


def version(root: Path) -> str:
    with (root / "pyproject.toml").open("rb") as file:
        return tomllib.load(file)["project"]["version"]


def build(root: Path, python_home: Path, install: Install, instant_client: Path | None) -> tuple[Path, list[str]]:
    """Assemble dist\\<name>-<version>\\ from scratch and zip it. Returns the zip and any warnings."""
    if (python_home / "pyvenv.cfg").exists():
        raise PackagingRefused(f"{python_home} is a virtual environment, not a portable Python (see ADR 0005).")
    if instant_client is not None and not instant_client.is_dir():
        raise PackagingRefused(f"INSTANT_CLIENT_DIR is set to {instant_client}, but there's no folder there.")
    tag = f"{NAME}-{version(root)}"
    folder, zip_path = root / "dist" / tag, root / "dist" / f"{tag}.zip"
    if folder.exists():
        shutil.rmtree(folder)
    zip_path.unlink(missing_ok=True)
    folder.mkdir(parents=True)

    shutil.copytree(python_home, folder / "python", ignore=BYTECODE)
    install(folder / "python" / "python.exe", folder / "site-packages")
    shutil.copytree(root / "src" / "export_service", folder / "app" / "export_service", ignore=BYTECODE)
    for name in SCRIPTS + DOCS:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, folder / name)
    warnings = []
    if instant_client is not None:
        shutil.copytree(instant_client, folder / "instantclient")
    else:
        warnings.append("INSTANT_CLIENT_DIR is not set, so the package has no instantclient\\ folder. The server "
                        "must have Oracle Instant Client and ORACLE_CLIENT_LIB_DIR set in .env.")

    _check(folder)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as package:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                package.write(path, f"{TOP}/{path.relative_to(folder).as_posix()}")
    return zip_path, warnings


def _check(folder: Path) -> None:
    """Belt and braces: runtime state, secrets and virtual environments stay out of the package."""
    for name in ("var", ".env", ".venv", "pyvenv.cfg"):
        if (folder / name).exists():
            raise PackagingRefused(f"The package would hold {name}.")


# The real build, with uv ---------------------------------------------------------------------------

def _run(*command: str, cwd: Path) -> str:
    print(">", " ".join(command), flush=True)
    return subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def portable_python(root: Path) -> Path:
    """uv's own CPython (python-build-standalone) for the version in .python-version: it runs from any folder."""
    wanted = (root / ".python-version").read_text(encoding="utf-8").strip()
    _run("uv", "python", "install", wanted, cwd=root)
    executable = Path(_run("uv", "python", "find", "--managed-python", "--system", wanted, cwd=root))
    return executable.resolve().parent


def locked_install(root: Path) -> Install:
    """Install the runtime dependencies at their uv.lock versions, hashes checked, into a plain folder."""

    def install(python: Path, target: Path) -> None:
        requirements = target.parent / "requirements.lock.txt"
        _run("uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--output-file", str(requirements),
             cwd=root)
        try:
            _run("uv", "pip", "install", "--target", str(target), "--python", str(python), "--requirements",
                 str(requirements), cwd=root)
        finally:
            requirements.unlink(missing_ok=True)

    return install


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    instant_client = os.environ.get("INSTANT_CLIENT_DIR")
    try:
        zip_path, warnings = build(root, portable_python(root), locked_install(root),
                                   Path(instant_client) if instant_client else None)
    except PackagingRefused as refused:
        print(f"Build refused: {refused}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as failed:
        print(f"Build failed: {' '.join(failed.cmd)}\n{failed.stdout}\n{failed.stderr}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"WARNING: {warning}")
    print(f"Built {zip_path} ({zip_path.stat().st_size / 1024**2:,.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
