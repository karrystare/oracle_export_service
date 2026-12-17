"""Latest Output files in OUTPUT_DIR: one folder per Definition (ADR 0004)."""

import hashlib
import os
from pathlib import Path

_CHUNK = 1024 * 1024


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
