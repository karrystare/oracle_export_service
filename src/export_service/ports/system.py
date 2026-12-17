"""How much memory the server and each Worker process are using."""

from dataclasses import dataclass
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
