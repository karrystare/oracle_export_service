"""How much memory the server and each Worker process are using, and how much disk is free."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ProcessMemory:
    # Private committed memory: what the Memory Cap is measured against. On Windows this keeps
    # counting when the OS pages the process out, which the resident set (RSS) doesn't.
    private_bytes: int
    peak_bytes: int


class SystemMonitor(Protocol):
    def total_memory(self) -> int: ...

    def available_memory(self) -> int: ...

    def process_memory(self, pid: int) -> ProcessMemory | None:
        """None once the process has gone."""
        ...


class DiskSpace(Protocol):
    def free_bytes(self, path: Path) -> int:
        """Free space on the drive that holds path."""
        ...
