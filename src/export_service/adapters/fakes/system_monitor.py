"""A server of a chosen size, for tests."""

from export_service.ports.system import ProcessMemory


class FakeSystemMonitor:
    def __init__(self, total: int, available: int) -> None:
        self.total = total
        self.available = available
        self.processes: dict[int, ProcessMemory] = {}

    def total_memory(self) -> int:
        return self.total

    def available_memory(self) -> int:
        return self.available

    def process_memory(self, pid: int) -> ProcessMemory | None:
        return self.processes.get(pid)
