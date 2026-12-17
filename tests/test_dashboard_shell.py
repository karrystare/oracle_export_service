import re

import pytest
from conftest import act_as, add_ldap_account

from export_service.domain.accounts import Role

SECTIONS = ["Dashboard", "Definitions", "Jobs", "Ramp tests"]


def dashboard_as(client, container, clock, role, display_name):
    act_as(client, container, add_ldap_account(container, clock, role, display_name=display_name))
    return client.get("/").text


def test_admin_sees_every_section_and_who_is_logged_in(client, container, clock):
    page = dashboard_as(client, container, clock, Role.ADMIN, "Ana Admin")

    for section in SECTIONS:
        assert section in page
    assert 'href="/users"' in page
    assert "Ana Admin · Admin" in page
    assert 'action="/logout"' in page


def test_user_role_does_not_see_the_users_section(client, container, clock):
    page = dashboard_as(client, container, clock, Role.USER, "Uma User")

    for section in SECTIONS:
        assert section in page
    assert 'href="/users"' not in page
    assert "Uma User · User" in page


@pytest.mark.parametrize("path", ["/login", "/"])
def test_pages_load_only_assets_bundled_with_the_app(client, container, clock, path):
    act_as(client, container, add_ldap_account(container, clock, Role.ADMIN))
    page = client.get(path).text

    references = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert "/static/htmx.min.js" in references
    assert [ref for ref in references if re.match(r"(https?:)?//", ref)] == []
    for asset in (ref for ref in references if ref.startswith("/static/")):
        assert client.get(asset).status_code == 200, asset
