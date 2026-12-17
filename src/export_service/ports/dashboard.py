"""The dashboard's questions to the Job Log and the Ramp Tests."""

from datetime import datetime
from typing import Protocol

from export_service.domain.dashboard import Ceiling, DayCounts, PeakBar, RunningJob


class DashboardQueries(Protocol):
    def running(self) -> list[RunningJob]:
        """Jobs running now, oldest first, with their latest progress sample."""
        ...

    def queued_count(self) -> int: ...

    def day_counts(self, start: datetime, end: datetime) -> DayCounts:
        """Exports and Scheduled Runs queued from start up to end."""
        ...

    def peaks(self, since: datetime) -> list[PeakBar]:
        """Finished Jobs with a Peak Memory, finished at or after since, in the order they finished."""
        ...

    def ceilings(self) -> list[Ceiling]:
        """Each Definition's last measured Ceiling, deleted Definitions left out, by Definition name."""
        ...
