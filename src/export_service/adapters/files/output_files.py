"""Latest Output files in OUTPUT_DIR: one folder per Definition (ADR 0004)."""

import hashlib
import os
import re
from pathlib import Path

_CHUNK = 1024 * 1024
# What Scheduled Runs write: <definition id>/job-<job id>.<xlsx|json>[.partial]. Anything else in
# OUTPUT_DIR isn't ours, so a startup cleanup never touches it, even if OUTPUT_DIR is set too wide.
_OURS = re.compile(r"\d+/job-\d+\.(xlsx|json)(\.partial)?")


class LocalOutputFiles:
    def __init__(self, root: Path) -> None:
        self._root = root

    def folder_for(self, definition_id: int) -> Path:
        return self._root / str(definition_id)

    def path(self, relative: str) -> Path:
        path = (self._root / relative).resolve()
        if not path.is_relative_to(self._root.resolve()):
            raise ValueError(f"{relative!r} is outside OUTPUT_DIR")
        return path

    def finish(self, partial: str, final: str) -> tuple[int, str]:
        source, target = self.path(partial), self.path(final)
        os.replace(source, target)  # same folder, so the rename is atomic
        digest = hashlib.sha256()
        with target.open("rb") as file:
            while chunk := file.read(_CHUNK):
                digest.update(chunk)
        return target.stat().st_size, digest.hexdigest()

    def delete(self, relative: str) -> None:
        self.path(relative).unlink(missing_ok=True)

    def owned_files(self) -> list[str]:
        if not self._root.is_dir():
            return []
        found = []
        for folder in self._root.iterdir():
            if folder.is_dir() and folder.name.isdigit():
                found += [f"{folder.name}/{file.name}" for file in folder.iterdir()
                          if file.is_file() and _OURS.fullmatch(f"{folder.name}/{file.name}")]
        return sorted(found)

    def remove_empty_folders(self) -> None:
        if not self._root.is_dir():
            return
        for folder in self._root.iterdir():
            if folder.is_dir() and folder.name.isdigit() and not any(folder.iterdir()):
                folder.rmdir()
