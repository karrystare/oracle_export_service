"""Run page and job page (D), Output downloads and the Jobs list."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from export_service.container import Container
from export_service.domain.accounts import Account, AccountStatus
from export_service.domain.jobs import Job, JobKind, JobStage, JobStatus, OutputKind
from export_service.services.jobs import DefinitionNotRunnable, JobChangeRefused, JobsStopping
from export_service.web.deps import current_account, get_container
from export_service.web.downloads import attachment
from export_service.web.templating import templates

router = APIRouter()

PARAM_PREFIX = "param:"
MEDIA_TYPES = {
    OutputKind.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    OutputKind.JSON: "application/json",
}


@router.get("/definitions/{definition_id:int}/run", response_class=HTMLResponse)
def run_page(
    request: Request,
    definition_id: int,
    account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    definition = container.definitions.get(definition_id)
    if definition is None:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "run.html", {"account": account, "definition": definition})


@router.post("/definitions/{definition_id:int}/run")
async def run_definition(
    request: Request,
    definition_id: int,
    account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> Response:
    form = await request.form()
    params = {key[len(PARAM_PREFIX):]: str(value) for key, value in form.items() if key.startswith(PARAM_PREFIX)}
    try:
        job = await run_in_threadpool(container.jobs.run_export, account, definition_id, params)
    except DefinitionNotRunnable:
        raise HTTPException(404) from None
    except JobsStopping:
        raise HTTPException(503, "The service is shutting down; try again in a minute.") from None
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)


@router.get("/jobs", response_class=HTMLResponse)
def jobs_list(
    request: Request,
    definition: str = "",
    status: str = "",
    person: str = Query("", alias="account"),
    account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    """Filters arrive as text: a select left on "All" sends an empty value."""
    jobs = container.jobs.list(
        account,
        definition_id=_int(definition),
        status=JobStatus(status) if status in JobStatus._value2member_map_ else None,
        requested_by=_int(person),
    )
    return templates.TemplateResponse(
        request,
        "jobs.html",
        {
            "account": account,
            "jobs": jobs,
            "definitions": container.definitions.list(),
            "statuses": list(JobStatus),
            "people": container.access.accounts_with_status(AccountStatus.APPROVED) if account.is_admin else [],
            "chosen": {"definition": _int(definition), "status": status, "account": _int(person)},
        },
    )


@router.get("/jobs/{job_id:int}", response_class=HTMLResponse)
def job_page(
    request: Request, job_id: int, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    return templates.TemplateResponse(request, "job.html", _job_context(container, account, job_id))


@router.get("/jobs/{job_id:int}/progress", response_class=HTMLResponse)
def job_progress(
    request: Request, job_id: int, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    """The live part of the job page; HTMX polls it until the Job ends."""
    return templates.TemplateResponse(request, "_job_progress.html", _job_context(container, account, job_id))


@router.post("/jobs/{job_id:int}/cancel")
def cancel_job(
    job_id: int, account: Account = Depends(current_account), container: Container = Depends(get_container),
) -> Response:
    if not account.is_admin:
        raise HTTPException(403)
    if container.jobs.get(account, job_id) is None:
        raise HTTPException(404)
    try:
        container.jobs.cancel(account, job_id)
    except JobChangeRefused as refused:
        raise HTTPException(409, str(refused)) from None
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@router.get("/jobs/{job_id:int}/download/{kind}")
def download(
    job_id: int, kind: OutputKind, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> Response:
    job = container.jobs.get(account, job_id)
    if (job is None or job.status is not JobStatus.SUCCEEDED or kind not in _wanted_outputs(job)
            or job.kind is JobKind.RAMP_STEP):  # a Ramp Step's Outputs are never kept
        raise HTTPException(404)
    output = container.jobs.output(account, job_id, kind)
    if output is None:
        raise HTTPException(410, "Result expired; run again.")
    filename = f"{job.snapshot.name} - job {job.id}.{kind.value}"
    return Response(output.data, media_type=MEDIA_TYPES[kind], headers={"Content-Disposition": attachment(filename)})


def _job_context(container: Container, account: Account, job_id: int) -> dict:
    job = container.jobs.get(account, job_id)
    if job is None:
        raise HTTPException(404)
    stages = [JobStage.QUEUED, JobStage.FETCHING]
    if job.snapshot.output_xlsx:
        stages.append(JobStage.BUILDING_EXCEL)
    if job.snapshot.output_json:
        stages.append(JobStage.BUILDING_JSON)
    stages.append(JobStage.READY)
    # A Worker that is still starting up is shown on the Queued step.
    current = JobStage.QUEUED if job.stage is JobStage.STARTING else job.stage
    outputs = []
    latest = None
    if job.status is JobStatus.SUCCEEDED and job.kind is JobKind.SCHEDULED:
        latest = container.latest_outputs.latest(job.definition_id)
    elif job.status is JobStatus.SUCCEEDED and job.kind is not JobKind.RAMP_STEP:
        outputs = [(kind, container.jobs.output(account, job.id, kind) is not None) for kind in _wanted_outputs(job)]
    return {
        "account": account,
        "job": job,
        "stages": stages,
        "current": current,
        "current_index": stages.index(current) if current in stages else 0,
        "outputs": outputs,
        "expired": bool(outputs) and not any(available for _, available in outputs),
        # A Scheduled Run's files are its Definition's Latest Output, until a later run replaces them.
        "latest": latest,
        "latest_is_this_run": bool(latest) and any(output.job_id == job.id for output in latest.values()),
        # Jobs queue behind a Ramp Test's steps: say so, rather than leave them wondering.
        "held_by_ramp": (container.ramps.active()
                         if job.status is JobStatus.QUEUED and job.kind is not JobKind.RAMP_STEP else None),
    }


def _wanted_outputs(job: Job) -> list[OutputKind]:
    return [kind for kind, wanted in ((OutputKind.XLSX, job.snapshot.output_xlsx),
                                      (OutputKind.JSON, job.snapshot.output_json)) if wanted]


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None
