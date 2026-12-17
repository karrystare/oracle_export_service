"""What the readiness check asks: can the service reach each thing it depends on?"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class HealthCheck:
    name: str
    # Raises, with a message an operator can act on, if the dependency can't be reached.
    run: Callable[[], None]
