"""The Definitions list (C0) and editor (C), through HTTP."""

import re
from html import unescape

import pytest
from conftest import ORACLE_CONNECTIONS, act_as, add_ldap_account, make_template

from export_service.domain.accounts import Role

SQL = "select * from sales where period = TO_DATE(:period, 'YYYY-MM') and region = :region"


@pytest.fixture
def admin(client, container, clock):
    act_as(client, container, add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana"))
    return client


def form(**changes) -> dict:
    values = {
        "name": "Monthly sales",
        "description": "All sales lines for a month",
        "connection_name": "DWH",
        "sql_text": SQL,
        "output_xlsx": "on",
        "output_json": "on",
        "target_sheet": "Data",
        "start_cell": "C5",
        "write_headers": "on",
        "rows_per_sheet": "1000000",
    }
    values.update(changes)
    return {key: value for key, value in values.items() if value is not None}


def save(client, url="/definitions", template=make_template("Data", "Notes"), **changes):
    files = {"template": ("sales.xlsx", template)} if template else {"template": ("", b"")}
    return client.post(url, data=form(**changes), files=files, follow_redirects=False)


def rows(page: str) -> list[str]:
    return re.findall(r'<tr data-definition="([^"]+)"', page)


def test_an_admin_creates_a_definition_and_sees_it_in_the_list(admin):
    response = save(admin)

    assert response.status_code == 303
    assert response.headers["location"] == "/definitions"
    page = unescape(admin.get("/definitions").text)
    assert rows(page) == ["Monthly sales"]
    for shown in ["All sales lines for a month", "DWH", "Excel, JSON", "sales.xlsx", "Data!C5", "never run", "Ana"]:
        assert shown in page


def test_the_editor_shows_the_parameters_found_in_the_sql(admin, container):
    save(admin)
    definition = container.definitions.list()[0]

    page = admin.get(f"/definitions/{definition.id}/edit").text

    assert re.search(r'data-parameter="period".*data-parameter="region"', page, re.S)
    assert '<option value="Data" selected>' in page


def test_the_connection_dropdown_lists_names_and_never_passwords(admin, var_dir):
    page = admin.get("/definitions/new").text
    save(admin)

    assert all(f'<option value="{name}"' in page for name in ORACLE_CONNECTIONS)
    stored = b"".join(path.read_bytes() for path in var_dir.glob("app.db*"))
    for connection in ORACLE_CONNECTIONS.values():
        assert connection["password"] not in page
        assert connection["password"].encode() not in stored


def test_choosing_a_template_fills_the_sheet_dropdown(admin):
    response = admin.post(
        "/definitions/template-sheets",
        files={"template": ("t.xlsx", make_template("Data", "Summary"))},
        data={"target_sheet": "Summary"},
    )

    assert response.status_code == 200
    assert re.findall(r'<option value="([^"]+)"', response.text) == ["Data", "Summary"]
    assert '<option value="Summary" selected>' in response.text


def test_a_template_that_cannot_be_read_is_reported_when_chosen(admin):
    response = admin.post("/definitions/template-sheets", files={"template": ("t.xlsx", b"nope")})

    assert "isn't an Excel workbook" in unescape(response.text)


def test_mistakes_are_shown_next_to_what_was_typed(admin):
    response = save(admin, name="Typo test", start_cell="5C", rows_per_sheet="0")

    assert response.status_code == 400
    page = unescape(response.text)
    assert "like C5" in page
    assert "at least 1" in page
    assert 'value="Typo test"' in page
    assert rows(admin.get("/definitions").text) == []


def test_editing_without_a_new_template_keeps_the_old_one(admin, container):
    save(admin)
    definition = container.definitions.list()[0]

    response = save(admin, url=f"/definitions/{definition.id}", template=None, description="Changed")

    assert response.status_code == 303
    edited = container.definitions.get(definition.id)
    assert (edited.description, edited.template_sha256) == ("Changed", definition.template_sha256)


def layout_chosen(page: str) -> str:
    [chosen] = re.findall(r'name="excel_layout" value="(\w+)" checked', page)
    return chosen


def test_a_new_definition_starts_as_a_plain_workbook_and_saves_without_a_template(admin, container):
    assert layout_chosen(admin.get("/definitions/new").text) == "plain"

    response = save(admin, template=None, excel_layout="plain", target_sheet=None, start_cell="A2")

    assert response.status_code == 303
    definition = container.definitions.list()[0]
    assert definition.output_xlsx and not definition.uses_template
    page = unescape(admin.get("/definitions").text)
    assert "Plain Workbook" in page and "Data!A2" in page
    assert "Plain Workbook · Data!A2" in unescape(admin.get(f"/definitions/{definition.id}/run").text)


def test_choosing_template_without_uploading_one_says_how_to_fix_it(admin):
    response = save(admin, template=None, excel_layout="template")

    assert response.status_code == 400
    assert "Upload a Template, or choose a Plain Workbook" in unescape(response.text)


def test_an_edit_switches_a_definition_to_a_plain_workbook(admin, container):
    save(admin)
    definition = container.definitions.list()[0]
    assert layout_chosen(admin.get(f"/definitions/{definition.id}/edit").text) == "template"

    response = save(admin, url=f"/definitions/{definition.id}", template=None, excel_layout="plain")

    assert response.status_code == 303
    assert container.definitions.template(definition.id) is None
    assert layout_chosen(admin.get(f"/definitions/{definition.id}/edit").text) == "plain"
    assert "sales.xlsx" not in admin.get("/definitions").text


def test_copy_opens_a_prefilled_editor_and_saves_a_second_definition(admin, container):
    save(admin)
    original = container.definitions.list()[0]

    editor = admin.get(f"/definitions/{original.id}/copy").text
    assert 'value="Monthly sales (copy)"' in editor
    copy_of = re.search(r'name="copy_of" value="(\d+)"', editor).group(1)

    response = save(admin, template=None, name="Monthly sales (copy)", copy_of=copy_of)

    assert response.headers["location"] == "/definitions"
    assert rows(admin.get("/definitions").text) == ["Monthly sales", "Monthly sales (copy)"]
    copy = container.definitions.list(search="(copy)")[0]
    assert copy.template_sha256 == original.template_sha256


def test_delete_asks_first_then_removes_the_definition_from_the_list(admin, container):
    save(admin)
    definition = container.definitions.list()[0]

    confirm = admin.get(f"/definitions/{definition.id}/delete")
    assert "Delete Monthly sales?" in confirm.text

    response = admin.post(f"/definitions/{definition.id}/delete", follow_redirects=False)
    assert response.headers["location"] == "/definitions"
    assert rows(admin.get("/definitions").text) == []


def test_the_list_can_be_searched_and_filtered(admin):
    save(admin, name="Monthly sales")
    save(admin, name="Customers", connection_name="CRM", sql_text="select * from customer", template=make_template("Data"))

    assert rows(admin.get("/definitions?q=customer").text) == ["Customers"]
    assert rows(admin.get("/definitions?connection=DWH").text) == ["Monthly sales"]


def test_the_user_role_sees_only_run_and_cannot_open_the_editor(admin, client, container, clock):
    save(admin)
    definition = container.definitions.list()[0]
    act_as(client, container, add_ldap_account(container, clock, Role.USER, username="uma"))

    page = client.get("/definitions").text
    assert rows(page) == ["Monthly sales"]
    assert "/definitions/new" not in page
    row = re.search(r'<tr data-definition="Monthly sales".*?</tr>', page, re.S).group(0)
    assert "Run" in row
    for admin_only in ("/edit", "/copy", "/delete", "Ramp test"):
        assert admin_only not in row

    for method, url in [
        ("GET", "/definitions/new"),
        ("GET", f"/definitions/{definition.id}/edit"),
        ("GET", f"/definitions/{definition.id}/copy"),
        ("GET", f"/definitions/{definition.id}/delete"),
        ("POST", f"/definitions/{definition.id}/delete"),
        ("POST", "/definitions/template-sheets"),
    ]:
        assert client.request(method, url).status_code == 403, url
    assert save(client).status_code == 403


def test_a_missing_definition_is_not_found(admin):
    assert admin.get("/definitions/999/edit").status_code == 404
