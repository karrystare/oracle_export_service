"""What the pages show of a Schedule: the editor section, and times in the Schedule time zone."""

from collections.abc import Callable, Mapping
from datetime import datetime

from export_service.container import Container
from export_service.domain.definitions import Definition
from export_service.services.schedules import ScheduleRefused

VALUE_PREFIX = "value:"


def schedule_form(data: Mapping) -> dict:
    """The Schedule fields of a posted form."""
    return {
        "enabled": bool(data.get("enabled")),
        "cron_expr": str(data.get("cron_expr", "")),
        "param_values": {key[len(VALUE_PREFIX):]: str(value) for key, value in data.items()
                         if key.startswith(VALUE_PREFIX)},
    }


def schedule_section(container: Container, definition: Definition, form: dict | None = None,
                     error: str | None = None) -> dict:
    """The editor's Schedule section: the stored Schedule, or what was just typed, and a preview of it."""
    if form is None:
        stored = container.schedules.get(definition.id)
        form = {
            "enabled": stored.enabled if stored else False,
            "cron_expr": stored.cron_expr if stored else "",
            "param_values": dict(stored.param_values) if stored else {},
        }
    preview, preview_error = None, None
    if form["cron_expr"].strip():
        try:
            preview = container.schedules.preview(definition.id, form["cron_expr"], form["param_values"])
        except ScheduleRefused as refused:
            preview_error = str(refused)
    return {
        "definition_id": definition.id,
        "parameters": definition.parameters,
        "form": form,
        "error": error,
        "preview": preview,
        "preview_error": preview_error,
        "zone": str(container.schedules.zone),
    }


def local_time(container: Container) -> Callable[[datetime | None], str]:
    """A template helper: a stored time as wall-clock time in the Schedule time zone."""
    zone = container.schedules.zone

    def shown(moment: datetime | None) -> str:
        return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M") if moment else ""

    return shown
