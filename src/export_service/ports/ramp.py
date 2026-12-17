"""Where Ramp Tests are kept."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from export_service.domain.jobs import DefinitionSnapshot
from export_service.domain.ramp import RampTest


@dataclass(frozen=True)
class NewRampTest:
    definition_id: int
    snapshot: DefinitionSnapshot
    params: dict[str, str]
    steps: list[int]
    memory_cap_bytes: int
    narrow_down: bool
    fetch_method: str
    created_by: int
    started_at: datetime
    is_demo: bool
    template: bytes | None = None  # the Template as it was, when Excel is measured


class RampTestRepository(Protocol):
    def add(self, ramp: NewRampTest) -> RampTest: ...

    def get(self, ramp_test_id: int) -> RampTest | None: ...

    def list(self, limit: int = 200) -> list[RampTest]:
        """Newest first."""
        ...

    def unfinished(self) -> list[RampTest]: ...

    def template(self, ramp_test_id: int) -> bytes | None:
        """The Template the Ramp Test started with; None when it measures JSON only."""
        ...

    def update(self, ramp_test_id: int, **fields) -> None:
        """Set columns of the ramp_tests table; enums and datetimes are converted."""
        ...
