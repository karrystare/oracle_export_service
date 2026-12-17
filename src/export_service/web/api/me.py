"""GET /api/me: the logged-in Account, for scripts and the UI."""

from fastapi import APIRouter, Depends

from export_service.domain.accounts import Account
from export_service.web.deps import current_account

router = APIRouter(prefix="/api")


@router.get("/me")
def me(account: Account = Depends(current_account)) -> dict:
    return {
        "id": account.id,
        "username": account.username,
        "display_name": account.display_name,
        "role": account.role.value if account.role else None,
    }
