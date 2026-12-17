"""Charts drawn on the server as SVG: no script to load, and they print sharply to PDF."""

from dataclasses import dataclass
from datetime import tzinfo

from export_service.domain.dashboard import Ceiling, PeakBar
from export_service.domain.jobs import Job, JobStatus
from export_service.domain.ramp import RampStatus, RampTest
from export_service.domain.units import format_bytes
from export_service.web.templating import STATUS_LABELS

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


# The dashboard's Peak Memory chart ------------------------------------------------------------------

@dataclass(frozen=True)
class Bar:
    job_id: int
    x: float
    y: float
    width: float
    height: float
    failed: bool
    title: str
    href: str | None  # only to Jobs the viewer may open


@dataclass(frozen=True)
class DayMark:
    x: float
    label: str


@dataclass(frozen=True)
class PeakChart:
    """One bar per finished Job, in the order they finished, with each day's first bar labelled."""

    width: int
    height: int
    left: int
    right: int
    top: int
    bottom: int
    bars: list[Bar]
    ticks: list[Tick]
    days: list[DayMark]


def peak_chart(peaks: list[PeakBar], account, zone: tzinfo, width: int = 720, height: int = 220) -> PeakChart | None:
    if not peaks:
        return None
    left, right, top, bottom = 56, width - 16, 12, height - 28
    top_bytes = max(peak.peak_bytes for peak in peaks) * 1.1
    slot = (right - left) / len(peaks)
    bar_width = max(min(slot * 0.8, 24.0), 1.0)
    step_gb = _tick_step(top_bytes / GB)
    bars, days, last_day = [], [], None
    for index, peak in enumerate(peaks):
        height_px = (bottom - top) * peak.peak_bytes / top_bytes
        x = left + slot * index + (slot - bar_width) / 2
        label = STATUS_LABELS.get(peak.status.value, peak.status.value)
        bars.append(Bar(peak.job_id, x, bottom - height_px, bar_width, height_px, peak.status.is_failure,
                        f"Job {peak.job_id} · {peak.definition_name} · {format_bytes(peak.peak_bytes)} · {label}",
                        f"/jobs/{peak.job_id}" if peak.visible_to(account) else None))
        day = peak.finished_at.astimezone(zone).date()
        if day != last_day:
            days.append(DayMark(x, day.strftime("%a %d")))
            last_day = day
    ticks = []
    value = 0.0
    while value * GB <= top_bytes:
        ticks.append(Tick(bottom - (bottom - top) * value * GB / top_bytes, f"{value:g} GB"))
        value += step_gb
    return PeakChart(width, height, left, right, top, bottom, bars, ticks, days)


def ceiling_text(ceiling: Ceiling) -> str:
    """1M rows pass · 1.5M fail, for the dashboard's Ceilings tile."""
    passed = f"{short_rows(ceiling.last_pass_rows)} rows pass" if ceiling.last_pass_rows else "no step passed"
    if ceiling.status is RampStatus.CEILING_FOUND:
        return f"{passed} · {short_rows(ceiling.first_fail_rows or 0)} fail"
    if ceiling.status is RampStatus.TABLE_EXHAUSTED:
        return f"{passed} · whole table"
    return f"{passed} · no step failed"
