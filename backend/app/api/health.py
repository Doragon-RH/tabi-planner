from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "tabi-planner-backend"


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness only; external dependencies are not checked yet."""
    return HealthResponse()
