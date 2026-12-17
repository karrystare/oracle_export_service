"""Server and process memory through psutil."""

import psutil

from export_service.ports.system import ProcessMemory


class PsutilSystemMonitor:
    def total_memory(self) -> int:
        return psutil.virtual_memory().total

    def available_memory(self) -> int:
        return psutil.virtual_memory().available

    def process_memory(self, pid: int) -> ProcessMemory | None:
        try:
            info = psutil.Process(pid).memory_info()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return None
        return memory_of(info)


def memory_of(info) -> ProcessMemory:
    """Private committed memory where the OS reports it (Windows), else the resident set."""
    private = getattr(info, "private", None) or info.rss
    peak = getattr(info, "peak_pagefile", None) or getattr(info, "peak_wset", None) or private
    return ProcessMemory(private_bytes=private, peak_bytes=max(peak, private))


def own_peak_memory() -> int:
    """This process's peak commit so far; a Worker reports it just before it ends."""
    return memory_of(psutil.Process().memory_info()).peak_bytes
