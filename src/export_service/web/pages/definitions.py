"""The Definitions list (C0, every approved Account) and editor (C, Admins only)."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.domain.definitions import DEFAULT_ROWS_PER_SHEET, DefinitionDraft, TemplateFile, sql_parameters
from export_service.services.definitions import TEMPLATE_MAX_BYTES, DefinitionInvalid
from export_service.web.deps import admin_account, current_account, get_container
from export_service.web.downloads import attachment
from export_service.web.schedule_view import local_time, schedule_section
from export_service.web.templating import templates

router = APIRouter(prefix="/definitions")


@router.get("", response_class=HTMLResponse)
def definitions_list(
    request: Request,
    q: str = "",
    connection: str = "",
    account: Account = Depends(current_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "definitions.html",
        {
            "account": account,
            "definitions": container.definitions.list(q, connection or None),
            "q": q,
            "connection": connection,
            "connections": container.definitions.connection_names,
            "last_runs": container.jobs.last_runs(),
            "schedules": container.schedules.by_definition(),
            "latest": container.latest_outputs.all(),
            "local_time": local_time(container),
            "schedule_zone": str(container.schedules.zone),
        },
    )


@router.get("/new", response_class=HTMLResponse)
def new_definition(
    request: Request, account: Account = Depends(admin_account), container: Container = Depends(get_container)
) -> HTMLResponse:
    blank = DefinitionDraft(
        name="",
        description="",
        connection_name="",
        sql_text="",
        output_xlsx=True,
        output_json=False,
        template=None,
        target_sheet=None,
        start_cell="A2",
        write_headers=True,
        use_template=False,  # a Template is optional: start with a Plain Workbook
    )
    return _editor(request, container, account, blank, action="/definitions", title="New definition")


@router.post("")
async def create_definition(
    request: Request, account: Account = Depends(admin_account), container: Container = Depends(get_container)
) -> Response:
    draft = await _draft_from(request)
    try:
        await run_in_threadpool(container.definitions.create, account, draft)
    except DefinitionInvalid as invalid:
        return _editor(
            request, container, account, draft, action="/definitions", title="New definition", errors=invalid.errors
        )
    return RedirectResponse("/definitions", status_code=303)


@router.post("/template-sheets", response_class=HTMLResponse)
async def template_sheets(
    request: Request, account: Account = Depends(admin_account), container: Container = Depends(get_container)
) -> HTMLResponse:
    """HTMX: the Target Sheet dropdown for the Template just chosen in the editor."""
    form = await request.form()
    upload = form.get("template")
    sheets, error = [], None
    if isinstance(upload, UploadFile) and upload.filename:
        try:
            sheets = await run_in_threadpool(container.definitions.sheet_names, await upload.read())
        except DefinitionInvalid as invalid:
            error = invalid.errors.get("template")
    return templates.TemplateResponse(
        request,
        "_target_sheet.html",
        {"sheets": sheets, "selected": form.get("target_sheet"), "error": error},
    )


@router.post("/parameters", response_class=HTMLResponse)
async def parameters(request: Request, account: Account = Depends(admin_account)) -> HTMLResponse:
    """HTMX: the Parameters found in the SQL being typed."""
    form = await request.form()
    return templates.TemplateResponse(
        request, "_parameters.html", {"parameters": sql_parameters(str(form.get("sql_text", "")))}
    )


@router.get("/{definition_id:int}/edit", response_class=HTMLResponse)
def edit_definition(
    request: Request,
    definition_id: int,
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    definition = _found(container.definitions.get(definition_id))
    return render_editor(request, container, account, definition, schedule_section(container, definition))


def render_editor(request: Request, container: Container, account: Account, definition, schedule: dict) -> HTMLResponse:
    """The editor for a stored Definition, with its Schedule section; a 400 if that section shows an error."""
    return _editor(
        request,
        container,
        account,
        _stored_draft(definition),
        action=f"/definitions/{definition.id}",
        title=f"Edit {definition.name}",
        template_source=definition.id,
        schedule=schedule,
    )


def _stored_draft(definition) -> DefinitionDraft:
    return DefinitionDraft(
        name=definition.name,
        description=definition.description,
        connection_name=definition.connection_name,
        sql_text=definition.sql_text,
        output_xlsx=definition.output_xlsx,
        output_json=definition.output_json,
        template=None,
        target_sheet=definition.target_sheet,
        start_cell=definition.start_cell,
        write_headers=definition.write_headers,
        rows_per_sheet=definition.rows_per_sheet,
        use_template=definition.uses_template,
    )


@router.post("/{definition_id:int}")
async def update_definition(
    request: Request,
    definition_id: int,
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> Response:
    definition = _found(container.definitions.get(definition_id))
    draft = await _draft_from(request)
    try:
        await run_in_threadpool(container.definitions.update, account, definition_id, draft)
    except DefinitionInvalid as invalid:
        return _editor(
            request,
            container,
            account,
            draft,
            action=f"/definitions/{definition_id}",
            title=f"Edit {definition.name}",
            template_source=definition_id,
            errors=invalid.errors,
            schedule=schedule_section(container, definition),
        )
    return RedirectResponse("/definitions", status_code=303)


@router.get("/{definition_id:int}/copy", response_class=HTMLResponse)
def copy_definition(
    request: Request,
    definition_id: int,
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    _found(container.definitions.get(definition_id))
    draft = container.definitions.copy_draft(definition_id)
    return _editor(
        request, container, account, draft, action="/definitions", title="Copy definition", template_source=definition_id
    )


@router.get("/{definition_id:int}/template")
def download_template(
    definition_id: int, account: Account = Depends(admin_account), container: Container = Depends(get_container)
) -> Response:
    _found(container.definitions.get(definition_id))
    template = container.definitions.template(definition_id)
    if template is None:
        raise HTTPException(404)
    return Response(
        template.data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": attachment(template.filename)},
    )


@router.get("/{definition_id:int}/delete", response_class=HTMLResponse)
def confirm_delete(
    request: Request,
    definition_id: int,
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    definition = _found(container.definitions.get(definition_id))
    return templates.TemplateResponse(
        request, "definition_delete.html", {"account": account, "definition": definition}
    )


@router.post("/{definition_id:int}/delete")
def delete_definition(
    definition_id: int, account: Account = Depends(admin_account), container: Container = Depends(get_container)
) -> Response:
    _found(container.definitions.get(definition_id))
    container.definitions.delete(account, definition_id)
    return RedirectResponse("/definitions", status_code=303)


async def _draft_from(request: Request) -> DefinitionDraft:
    form = await request.form()
    upload = form.get("template")
    template = None
    if isinstance(upload, UploadFile) and upload.filename:
        # Read one byte past the limit, so the service can say the file is too large.
        template = TemplateFile(upload.filename, await upload.read(TEMPLATE_MAX_BYTES + 1))
    copy_of = str(form.get("copy_of", ""))
    return DefinitionDraft(
        name=str(form.get("name", "")),
        description=str(form.get("description", "")),
        connection_name=str(form.get("connection_name", "")),
        sql_text=str(form.get("sql_text", "")),
        output_xlsx="output_xlsx" in form,
        output_json="output_json" in form,
        template=template,
        target_sheet=str(form.get("target_sheet", "")) or None,
        start_cell=str(form.get("start_cell", "")),
        write_headers="write_headers" in form,
        rows_per_sheet=_whole_number(form.get("rows_per_sheet")),
        copy_template_from=int(copy_of) if copy_of.isdigit() else None,
        use_template=form.get("excel_layout", "template") != "plain",
    )


def _editor(
    request: Request,
    container: Container,
    account: Account,
    draft: DefinitionDraft,
    action: str,
    title: str,
    template_source: int | None = None,
    errors: dict[str, str] | None = None,
    schedule: dict | None = None,
) -> HTMLResponse:
    """The editor page. The sheet dropdown comes from the stored Template, if there is one.

    The Schedule section belongs to a stored Definition only: a new one or a copy has none yet.
    """
    source = draft.copy_template_from or template_source
    stored = container.definitions.template(source) if source else None
    sheets: list[str] = []
    if stored is not None:
        try:
            sheets = container.definitions.sheet_names(stored.data)
        except DefinitionInvalid:
            sheets = []
    values = asdict(draft)
    values.pop("template")
    return templates.TemplateResponse(
        request,
        "definition_editor.html",
        {
            "account": account,
            "title": title,
            "action": action,
            "values": values,
            "errors": errors or {},
            "connections": container.definitions.connection_names,
            "sheets": sheets,
            "stored_template": stored.filename if stored else None,
            "template_source": template_source if draft.copy_template_from is None else None,
            "uploaded_template": draft.template.filename if draft.template else None,
            "parameters": sql_parameters(draft.sql_text),
            "default_rows_per_sheet": DEFAULT_ROWS_PER_SHEET,
            "schedule": schedule,
        },
        status_code=400 if errors or (schedule and schedule["error"]) else 200,
    )


def _found(definition):
    if definition is None:
        raise HTTPException(404, "No such definition.")
    return definition


def _whole_number(value) -> int:
    try:
        return int(str(value).replace(",", "").strip())
    except ValueError:
        return 0

