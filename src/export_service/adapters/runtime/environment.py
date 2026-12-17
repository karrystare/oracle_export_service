"""The service's runtime folders under VAR_DIR."""

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RuntimePaths:
    var_dir: Path
    outputs_dir: Path
    logs_dir: Path
    tmp_dir: Path
    database_file: Path

    @classmethod
    def under(cls, var_dir: Path, outputs_dir: Path | None = None) -> "RuntimePaths":
        var_dir = var_dir.resolve()
        return cls(
            var_dir=var_dir,
            outputs_dir=outputs_dir.resolve() if outputs_dir else var_dir / "outputs",
            logs_dir=var_dir / "logs",
            tmp_dir=var_dir / "tmp",
            database_file=var_dir / "app.db",
        )


def prepare_runtime(paths: RuntimePaths) -> None:
    """Create the runtime folders, empty the temp folder and point all temp settings at it."""
    for folder in (paths.outputs_dir, paths.logs_dir, paths.tmp_dir):
        folder.mkdir(parents=True, exist_ok=True)
    _empty_folder(paths.tmp_dir)
    force_temp_dir(paths.tmp_dir)


def force_temp_dir(tmp_dir: Path) -> None:
    """Send every temp file this process and its Workers create to `tmp_dir`, never the system temp."""
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(tmp_dir)
    tempfile.tempdir = str(tmp_dir)


def _empty_folder(folder: Path) -> None:
    # A file still held open by another process can't be removed on Windows;
    # it is left for the next start rather than stopping this one.
    for entry in folder.iterdir():
        try:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
        except OSError:
            continue
