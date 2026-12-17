"""FastAPI dependencies: who is logged in, and what they may do."""

from fastapi import Request

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.web.session import COOKIE_NAME


class LoginRequired(Exception):
    """No valid session: pages redirect to /login, the API answers 401."""


class PasswordChangeRequired(Exception):
    """The Account must change its password before doing anything else."""


class AdminRequired(Exception):
    """A logged-in Account without the Admin Role asked for an Admin-only route."""

    def __init__(self, account: Account) -> None:
        super().__init__(account.username)
        self.account = account


def get_container(request: Request) -> Container:
    return request.app.state.container


def signed_in_account(request: Request) -> Account:
    """The logged-in Account, even if it still has to change its password."""
    container = get_container(request)
    account_id = container.sessions.account_id(request.cookies.get(COOKIE_NAME))
    account = container.auth.account_for_session(account_id) if account_id is not None else None
    if account is None:
        raise LoginRequired()
    request.state.account = account
    return account


def current_account(request: Request) -> Account:
    """The logged-in Account, ready to use the service."""
    account = signed_in_account(request)
    if account.must_change_password:
        raise PasswordChangeRequired()
    return account


def admin_account(request: Request) -> Account:
    """The logged-in Account, which must hold the Admin Role."""
    account = current_account(request)
    if not account.is_admin:
        raise AdminRequired(account)
    return account
