"""Ramp Test setup (Admin), the result page (B) and the Ramp Tests list."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.domain.jobs import JobStatus, OutputKind
from export_service.domain.ramp import DEFAULT_STEPS, RampTest, is_narrowing_step, parse_row_counts
from export_service.services.jobs import DefinitionNotRunnable, JobsStopping
from export_service.services.ramp import RampRefused
from export_service.web.charts import ramp_chart, short_rows
from export_service.web.deps import admin_account, current_account, get_container
from export_service.web.pages.jobs import PARAM_PREFIX
from export_service.web.templating import templates

router = APIRouter()

GB = 1024**3


@router.get("/definitions/{definition_id:int}/ramp-test", response_class=HTMLResponse)
def setup_page(
    request: Request, definition_id: int, account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    definition = container.definitions.get(definition_id)
    if definition is None:
        raise HTTPException(404)
    form = {
        "steps": ", ".join(short_rows(count) for count in DEFAULT_STEPS),
        "memory_cap_gb": f"{container.ramps.default_memory_cap() / GB:.1f}",
        "outputs": {"xlsx"} if definition.output_xlsx else {"json"},
        "narrow_down": False,
        "params": {},
    }
    return _setup(request, account, container, definition, form)


@router.post("/definitions/{definition_id:int}/ramp-test")
async def start_ramp_test(
    request: Request, definition_id: int, account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> Response:
    definition = container.definitions.get(definition_id)
    if definition is None:
        raise HTTPException(404)
    data = await request.form()
    form = {
        "steps": str(data.get("steps", "")),
        "memory_cap_gb": str(data.get("memory_cap_gb", "")),
        "outputs": {str(value) for value in data.getlist("output") if value},
        "narrow_down": bool(data.get("narrow_down")),
        "params": {key[len(PARAM_PREFIX):]: str(value) for key, value in data.items() if key.startswith(PARAM_PREFIX)},
    }
    try:
        steps = parse_row_counts(form["steps"])
        cap = _gigabytes(form["memory_cap_gb"])
        outputs = {OutputKind(value) for value in form["outputs"] if value in OutputKind._value2member_map_}
        ramp = await run_in_threadpool(container.ramps.start, account, definition_id, form["params"], steps, cap,
                                       outputs, form["narrow_down"])
    except (ValueError, RampRefused) as problem:
        return _setup(request, account, container, definition, form, error=str(problem), status_code=400)
    except DefinitionNotRunnable:
        raise HTTPException(404) from None
    except JobsStopping:
        raise HTTPException(503, "The service is shutting down; try again in a minute.") from None
    return RedirectResponse(f"/ramp-tests/{ramp.id}", status_code=303)


@router.get("/ramp-tests", response_class=HTMLResponse)
def ramp_tests(
    request: Request, account: Account = Depends(current_account), container: Container = Depends(get_container),
) -> HTMLResponse:
    return templates.TemplateResponse(request, "ramp_tests.html",
                                      {"account": account, "ramps": container.ramps.list()})


@router.get("/ramp-tests/{ramp_test_id:int}", response_class=HTMLResponse)
def ramp_page(
    request: Request, ramp_test_id: int, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    return templates.TemplateResponse(request, "ramp.html", _ramp_context(container, account, ramp_test_id))


@router.get("/ramp-tests/{ramp_test_id:int}/progress", response_class=HTMLResponse)
def ramp_progress(
    request: Request, ramp_test_id: int, account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    """The live part of the result page; HTMX polls it until the Ramp Test ends."""
    return templates.TemplateResponse(request, "_ramp_result.html", _ramp_context(container, account, ramp_test_id))


@router.post("/ramp-tests/{ramp_test_id:int}/cancel")
def cancel_ramp_test(
    ramp_test_id: int, account: Account = Depends(admin_account), container: Container = Depends(get_container),
) -> Response:
    if container.ramps.get(ramp_test_id) is None:
        raise HTTPException(404)
    try:
        container.ramps.cancel(account, ramp_test_id)
    except RampRefused as refused:
        raise HTTPException(409, str(refused)) from None
    return RedirectResponse(f"/ramp-tests/{ramp_test_id}", status_code=303)


@router.post("/ramp-tests/{ramp_test_id:int}/narrow-down")
def narrow_down_ramp_test(
    ramp_test_id: int, account: Account = Depends(admin_account), container: Container = Depends(get_container),
) -> Response:
    if container.ramps.get(ramp_test_id) is None:
        raise HTTPException(404)
    try:
        container.ramps.narrow_down(account, ramp_test_id)
    except RampRefused as refused:
        raise HTTPException(409, str(refused)) from None
    except JobsStopping:
        raise HTTPException(503, "The service is shutting down; try again in a minute.") from None
    return RedirectResponse(f"/ramp-tests/{ramp_test_id}", status_code=303)


def _setup(request, account, container, definition, form, error=None, status_code=200) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "ramp_setup.html",
        {"account": account, "definition": definition, "form": form, "error": error,
         "default_cap": container.ramps.default_memory_cap(), "resolution": container.ramps.narrow_resolution},
        status_code=status_code,
    )


def _ramp_context(container: Container, account: Account, ramp_test_id: int) -> dict:
    ramp = container.ramps.get(ramp_test_id)
    if ramp is None:
        raise HTTPException(404)
    steps = container.ramps.steps(ramp.id)
    return {
        "account": account,
        "ramp": ramp,
        "steps": steps,
        "chart": ramp_chart(ramp, steps),
        "running_text": _running_text(ramp, steps),
        "can_narrow_down": account.is_admin and container.ramps.can_narrow_down(ramp),
        "resolution": container.ramps.narrow_resolution,
        "server_ram": next((job.host_total_mem for job in steps if job.host_total_mem), None),
    }


def _running_text(ramp: RampTest, steps) -> str | None:
    if ramp.status.is_finished:
        return None
    current = steps[-1] if steps else None
    if current is None:
        return "Starting…"
    retry = " (retry)" if current.retry_of_job_id else ""
    if is_narrowing_step(ramp.steps, current):
        step = f"step {current.ramp_step_no} ({current.row_limit:,} rows){retry}"
        if current.status is JobStatus.QUEUED:
            return f"Narrowing: {step}: waiting for an idle server…"
        return f"Narrowing: running {step}…"
    if current.status is JobStatus.QUEUED:
        return (f"Step {current.ramp_step_no} of {len(ramp.steps)} ({current.row_limit:,} rows){retry}: "
                "waiting for an idle server…")
    return (f"Running step {current.ramp_step_no} of {len(ramp.steps)} "
            f"({current.row_limit:,} rows){retry}…")


def _gigabytes(text: str) -> int:
    try:
        value = float(text.strip().lower().removesuffix("gb").strip())
    except ValueError:
        raise ValueError("The Memory Cap must be a number of GB, like 24 or 7.5.") from None
    if value <= 0:
        raise ValueError("The Memory Cap must be above zero.")
    return int(value * GB)
