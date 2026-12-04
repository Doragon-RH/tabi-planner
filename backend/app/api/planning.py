from fastapi import APIRouter

from app.domain.planning import DraftValidation, TripDraft
from app.services.planning import validate_draft

router = APIRouter(prefix="/api/v1/planning", tags=["planning"])


@router.post("/validate", response_model=DraftValidation)
def validate(draft: TripDraft) -> DraftValidation:
    """Stateless input check. No data is stored and no solver is invoked."""
    return validate_draft(draft)
