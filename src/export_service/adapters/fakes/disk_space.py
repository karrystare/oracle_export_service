"""A disk with as much free space as a test says."""

from pathlib import Path


class FakeDiskSpace:
    def __init__(self, free: int) -> None:
        self.free = free
        self.asked: list[Path] = []

    def free_bytes(self, path: Path) -> int:
        self.asked.append(Path(path))
        return self.free
