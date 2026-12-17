"""Charts drawn on the server as SVG: no script to load, and they print sharply to PDF."""

from dataclasses import dataclass

from export_service.domain.jobs import Job, JobStatus
from export_service.domain.ramp import RampTest
from export_service.domain.units import format_bytes

GB = 1024**3


@dataclass(frozen=True)
class Point:
    x: float
    y: float
    label: str  # the row count, like 1.5M
    peak: str
    passed: bool


@dataclass(frozen=True)
class Tick:
    y: float
    label: str


@dataclass(frozen=True)
class RampChart:
    """Peak Memory against rows, one point per step, with the Memory Cap as a line."""

    width: int
    height: int
    left: int
    right: int
    top: int
    bottom: int
    points: list[Point]
    ticks: list[Tick]
    cap_y: float
    cap_label: str

    @property
    def path(self) -> str:
        return " ".join(f"{'M' if i == 0 else 'L'}{p.x:.1f},{p.y:.1f}" for i, p in enumerate(self.points))


def ramp_chart(ramp: RampTest, steps: list[Job], width: int = 640, height: int = 260) -> RampChart:
    left, right, top, bottom = 56, width - 16, 16, height - 36
    finals = {}  # the last try of each step that ended
    for job in steps:
        if job.status.is_finished:
            finals[job.ramp_step_no] = job
    measured = [finals[n] for n in sorted(finals)]
    top_bytes = max([ramp.memory_cap_bytes] + [job.peak_rss_bytes or 0 for job in measured]) * 1.1
    step_gb = _tick_step(top_bytes / GB)

    def y_of(count: float) -> float:
        return bottom - (bottom - top) * count / top_bytes

    # One slot per row count, planned or narrowing, in row order: a step's x is its count's place.
    counts = sorted(set(ramp.steps) | {job.row_limit or 0 for job in measured})
    slots = max(len(counts), 1)
    points = []
    for job in sorted(measured, key=lambda job: job.row_limit or 0):
        x = left + (right - left) * (counts.index(job.row_limit or 0) + 0.5) / slots
        peak = job.peak_rss_bytes or 0
        points.append(Point(x, y_of(peak), short_rows(job.row_limit or 0), format_bytes(peak) if peak else "—",
                            job.status is JobStatus.SUCCEEDED))
    ticks = []
    value = 0.0
    while value * GB <= top_bytes:
        ticks.append(Tick(y_of(value * GB), f"{value:g} GB"))
        value += step_gb
    return RampChart(width, height, left, right, top, bottom, points, ticks, y_of(ramp.memory_cap_bytes),
                     format_bytes(ramp.memory_cap_bytes))


def short_rows(count: int) -> str:
    """100000 → 100k, 1500000 → 1.5M."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:g}M"
    if count >= 1_000:
        return f"{count / 1_000:g}k"
    return str(count)


def _tick_step(top_gb: float) -> float:
    for step in (0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128):
        if top_gb / step <= 6:
            return step
    return 256
