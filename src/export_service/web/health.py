from fastapi import APIRouter

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def live() -> dict[str, str]:
    """Answers as long as the process is up. Checks no dependencies."""
    return {"status": "ok"}
