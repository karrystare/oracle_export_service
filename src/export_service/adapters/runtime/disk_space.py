"""Free disk space, from the operating system."""

import shutil
from pathlib import Path


class ShutilDiskSpace:
    def free_bytes(self, path: Path) -> int:
        return shutil.disk_usage(path).free
