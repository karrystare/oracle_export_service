"""Definition rules, through the definition service."""

import hashlib
from dataclasses import replace

import pytest
from conftest import add_ldap_account, make_template

from export_service.domain.accounts import Role
from export_service.domain.definitions import DefinitionDraft, TemplateFile
from export_service.services.definitions import DefinitionChangeRefused, DefinitionInvalid

TEMPLATE = TemplateFile("sales.xlsx", make_template("Data", "Notes"))


@pytest.fixture
def definitions(client, container):
    return container.definitions


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana")


def draft(**changes) -> DefinitionDraft:
    values = dict(
        name="Monthly sales",
        description="All sales lines for a month",
        connection_name="DWH",
        sql_text="select * from sales where period = TO_DATE(:period, 'YYYY-MM') and region = :region",
        output_xlsx=True,
        output_json=True,
        template=TEMPLATE,
        target_sheet="Data",
        start_cell="C5",
        write_headers=True,
        rows_per_sheet=1_000_000,
    )
    values.update(changes)
    return DefinitionDraft(**values)


def errors_for(definitions, admin, **changes) -> dict[str, str]:
    with pytest.raises(DefinitionInvalid) as refused:
        definitions.create(admin, draft(**changes))
    return refused.value.errors


def test_an_admin_creates_a_definition(definitions, admin, clock):
    created = definitions.create(admin, draft())

    assert created.name == "Monthly sales"
    assert created.parameters == ["period", "region"]
    assert created.template_filename == "sales.xlsx"
    assert created.template_sha256 == hashlib.sha256(TEMPLATE.data).hexdigest()
    assert (created.updated_by, created.updated_at) == (admin.id, clock.now())
    assert definitions.template(created.id).data == TEMPLATE.data


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"name": "  "}, "name", "needs a name"),
        ({"connection_name": "NOPE"}, "connection_name", "Choose one of the connections"),
        ({"sql_text": " "}, "sql_text", "needs SQL"),
        ({"output_xlsx": False, "output_json": False}, "outputs", "at least one Output"),
        ({"template": None}, "template", "Upload a Template, or choose a Plain Workbook"),
        ({"template": TemplateFile("broken.xlsx", b"not a workbook")}, "template", "isn't an Excel workbook"),
        ({"template": TemplateFile("sales.csv", TEMPLATE.data)}, "template", ".xlsx"),
        ({"target_sheet": "Missing"}, "target_sheet", "Choose a sheet"),
        ({"start_cell": "5C"}, "start_cell", "like C5"),
        ({"start_cell": "A0"}, "start_cell", "like C5"),
        ({"start_cell": "XFE1"}, "start_cell", "past Excel's last column"),
        ({"start_cell": "A1048577"}, "start_cell", "past Excel's last row"),
        ({"start_cell": "A1", "write_headers": True}, "start_cell", "row 2 or lower"),
        ({"start_cell": "C5", "rows_per_sheet": 1_048_573}, "rows_per_sheet", "at most 1,048,572"),
        ({"rows_per_sheet": 0}, "rows_per_sheet", "at least 1"),
    ],
    ids=[
        "no-name",
        "unknown-connection",
        "no-sql",
        "no-outputs",
        "excel-without-template",
        "unreadable-template",
        "not-xlsx",
        "sheet-not-in-template",
        "start-cell-backwards",
        "start-cell-row-0",
        "start-cell-past-last-column",
        "start-cell-past-last-row",
        "headers-above-row-1",
        "rows-past-sheet-end",
        "no-rows",
    ],
)
def test_a_definition_that_breaks_a_rule_is_refused(definitions, admin, changes, field, message):
    errors = errors_for(definitions, admin, **changes)

    assert message in errors[field]


def test_the_largest_rows_per_sheet_that_fits_is_accepted(definitions, admin):
    assert definitions.create(admin, draft(start_cell="C5", rows_per_sheet=1_048_572)).rows_per_sheet == 1_048_572


def test_a_json_only_definition_needs_no_template(definitions, admin):
    created = definitions.create(admin, draft(output_xlsx=False, template=None, target_sheet=None))

    assert created.template_filename is None


def test_an_excel_definition_can_skip_the_template_and_get_a_plain_workbook(definitions, admin):
    created = definitions.create(admin, draft(use_template=False, template=None, target_sheet=None, start_cell="B2"))

    assert created.output_xlsx and not created.uses_template
    assert (created.template_filename, created.target_sheet, created.start_cell) == (None, None, "B2")
    assert definitions.template(created.id) is None


def test_a_plain_workbook_ignores_a_template_chosen_before_switching(definitions, admin):
    created = definitions.create(admin, draft(use_template=False, template=TEMPLATE, target_sheet="Missing"))

    assert (created.template_filename, created.target_sheet) == (None, None)
    assert definitions.template(created.id) is None


def test_a_plain_workbook_keeps_the_placement_rules(definitions, admin):
    errors = errors_for(definitions, admin, use_template=False, template=None, start_cell="A1", write_headers=True)

    assert errors.keys() == {"start_cell"} and "row 2 or lower" in errors["start_cell"]


def test_switching_to_a_plain_workbook_drops_the_template_and_switching_back_needs_one(definitions, admin):
    created = definitions.create(admin, draft())

    plain = definitions.update(admin, created.id, draft(use_template=False, template=None))
    assert (plain.uses_template, plain.template_filename, plain.template_sha256, plain.target_sheet) == (
        False, None, None, None)
    assert definitions.template(created.id) is None

    with pytest.raises(DefinitionInvalid) as refused:
        definitions.update(admin, created.id, draft(template=None))
    assert "Upload a Template" in refused.value.errors["template"]
    again = definitions.update(admin, created.id, draft())
    assert again.uses_template and definitions.template(created.id).data == TEMPLATE.data


def test_a_copy_of_a_plain_workbook_definition_is_plain_too(definitions, admin):
    original = definitions.create(admin, draft(use_template=False, template=None, target_sheet=None))

    prefilled = definitions.copy_draft(original.id)
    assert not prefilled.use_template
    assert not definitions.create(admin, prefilled).uses_template


def test_names_are_unique_among_definitions_that_are_not_deleted(definitions, admin):
    first = definitions.create(admin, draft())

    assert "already" in errors_for(definitions, admin, name="MONTHLY SALES")["name"]

    definitions.delete(admin, first.id)
    assert definitions.create(admin, draft()).name == "Monthly sales"


def test_editing_keeps_the_template_unless_a_new_one_is_uploaded(definitions, admin):
    created = definitions.create(admin, draft())

    edited = definitions.update(admin, created.id, draft(description="changed", template=None))
    assert (edited.description, edited.template_sha256) == ("changed", created.template_sha256)

    new_template = TemplateFile("v2.xlsx", make_template("Report"))
    replaced = definitions.update(admin, created.id, draft(template=new_template, target_sheet="Report"))
    assert replaced.template_filename == "v2.xlsx"
    assert definitions.template(created.id).data == new_template.data


def test_a_new_template_must_still_have_the_target_sheet(definitions, admin):
    created = definitions.create(admin, draft())

    with pytest.raises(DefinitionInvalid) as refused:
        definitions.update(admin, created.id, draft(template=TemplateFile("v2.xlsx", make_template("Report"))))

    assert "Choose a sheet" in refused.value.errors["target_sheet"]


def test_a_copy_starts_from_the_original_and_keeps_its_template(definitions, admin):
    original = definitions.create(admin, draft())

    prefilled = definitions.copy_draft(original.id)
    assert prefilled.name == "Monthly sales (copy)"
    assert prefilled.use_template
    copy = definitions.create(admin, prefilled)

    assert copy.id != original.id
    assert copy.template_sha256 == original.template_sha256
    assert copy.sql_text == original.sql_text


def test_a_deleted_definition_disappears_from_the_list_but_stays_readable(definitions, admin):
    kept = definitions.create(admin, draft(name="Kept"))
    gone = definitions.create(admin, draft(name="Gone"))

    definitions.delete(admin, gone.id)

    assert [d.name for d in definitions.list()] == ["Kept"]
    assert definitions.get(gone.id) is None
    assert definitions.get(gone.id, include_deleted=True).deleted_at is not None


def test_the_list_is_searched_by_name_or_sql_and_filtered_by_connection(definitions, admin):
    definitions.create(admin, draft(name="Monthly sales"))
    definitions.create(admin, draft(name="Customers", connection_name="CRM", sql_text="select * from customer"))
    definitions.create(admin, draft(name="Stock", sql_text="select * from stock_levels"))

    assert [d.name for d in definitions.list(search="sales")] == ["Monthly sales"]
    assert [d.name for d in definitions.list(search="STOCK_LEV")] == ["Stock"]
    assert [d.name for d in definitions.list(connection="CRM")] == ["Customers"]
    assert [d.name for d in definitions.list()] == ["Customers", "Monthly sales", "Stock"]


def test_only_admins_change_definitions(definitions, admin, container, clock):
    user = add_ldap_account(container, clock, Role.USER, username="uma")
    created = definitions.create(admin, draft())

    for change in (
        lambda: definitions.create(user, draft(name="Other")),
        lambda: definitions.update(user, created.id, replace(draft(), description="x")),
        lambda: definitions.delete(user, created.id),
    ):
        with pytest.raises(DefinitionChangeRefused):
            change()


def test_creates_edits_and_deletes_are_audited(definitions, admin, container):
    created = definitions.create(admin, draft())
    definitions.update(admin, created.id, draft(description="changed", template=None))
    definitions.delete(admin, created.id)

    entries = list(reversed(container.audit.recent(limit=3)))
    assert [e.action for e in entries] == ["definition_created", "definition_updated", "definition_deleted"]
    assert {(e.actor_account_id, e.target_type, e.target_id) for e in entries} == {(admin.id, "definition", created.id)}
    assert entries[0].details["name"] == "Monthly sales"


def test_template_sheet_names_are_read_for_the_editor(definitions):
    assert definitions.sheet_names(make_template("Data", "Summary", "Notes")) == ["Data", "Summary", "Notes"]
