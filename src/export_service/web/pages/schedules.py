"""A Definition's Schedule (in the editor, Admins), "Run schedule now", and Latest Output downloads (everyone)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.domain.definitions import Definition
from export_service.domain.jobs import OutputKind
from export_service.services.jobs import JobsStopping
from export_service.services.schedules import ScheduleRefused
from export_service.web.deps import admin_account, current_account, get_container
from export_service.web.downloads import attachment
from export_service.web.pages.definitions import render_editor
from export_service.web.pages.jobs import MEDIA_TYPES
from export_service.web.schedule_view import schedule_form, schedule_section
from export_service.web.templating import templates

router = APIRouter(prefix="/definitions")

@router.post("/{definition_id:int}/schedule")
async def save_schedule(
    request: Request, definition_id: int, account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> Response:
    definition = _found(container, definition_id)
    form = schedule_form(await request.form())
    try:
        await run_in_threadpool(container.schedules.save, account, definition.id, form["enabled"],
                                form["cron_expr"], form["param_values"])
    except ScheduleRefused as refused:
        return render_editor(request, container, account, definition,
                             schedule=schedule_section(container, definition, form, error=str(refused)))
    return RedirectResponse(f"/definitions/{definition.id}/edit#schedule", status_code=303)


@router.post("/{definition_id:int}/schedule/preview", response_class=HTMLResponse)
async def preview_schedule(
    request: Request, definition_id: int, account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    definition = _found(container, definition_id)
    section = schedule_section(container, definition, schedule_form(await request.form()))
    return templates.TemplateResponse(request, "_schedule_preview.html", section)


@router.post("/{definition_id:int}/schedule/run-now")
def run_schedule_now(
    definition_id: int, account: Account = Depends(admin_account), container: Container = Depends(get_container),
) -> Response:
    _found(container, definition_id)
    try:
        job = container.schedules.run_now(account, definition_id)
    except ScheduleRefused as refused:
        raise HTTPException(409, str(refused)) from None
    except JobsStopping:
        raise HTTPException(503, "The service is shutting down; try again in a minute.") from None
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)


@router.get("/{definition_id:int}/latest/{kind}")
def download_latest(
    definition_id: int, kind: str, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> Response:
    """Stream a Latest Output from disk, named after the Definition and when it was produced."""
    definition = _found(container, definition_id)
    if kind not in OutputKind._value2member_map_:
        raise HTTPException(404)
    output = container.latest_outputs.latest(definition.id).get(OutputKind(kind))
    path = container.latest_outputs.path_of(output) if output else None
    if path is None or not path.is_file():
        raise HTTPException(404)
    produced = output.produced_at.astimezone(container.schedules.zone)
    filename = f"{definition.name}_{produced:%Y-%m-%d_%H%M}.{kind}"
    return FileResponse(path, media_type=MEDIA_TYPES[output.kind],
                        headers={"Content-Disposition": attachment(filename)})


def _found(container: Container, definition_id: int) -> Definition:
    definition = container.definitions.get(definition_id)
    if definition is None:
        raise HTTPException(404)
    return definition
