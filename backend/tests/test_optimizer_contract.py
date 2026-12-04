from datetime import date, time
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import (
    ExcludedCandidate,
    Plan,
    PlannedVisit,
    SolveResult,
    validate_result,
)

DAY = date(2027, 4, 1)


def fixture() -> tuple[TripDraft, Plan]:
    location = Location(name="Synthetic fixture", latitude=35, longitude=135)
    required = VisitCandidate(id=uuid4(), location=location, priority="must")
    optional = VisitCandidate(id=uuid4(), location=location, priority="want")
    draft = TripDraft(
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=location,
        end_location=location,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(18))],
        candidates=[required, optional],
    )
    plan = Plan(
        visits=[
            PlannedVisit(
                candidate_id=required.id, day=DAY, arrival=time(10), departure=time(11)
            )
        ],
        excluded=[ExcludedCandidate(candidate_id=optional.id)],
    )
    return draft, plan


def test_optional_exclusion_is_allowed() -> None:
    draft, plan = fixture()
    validate_result(draft, SolveResult(status="feasible", plans=[plan]))


def test_mandatory_exclusion_is_rejected() -> None:
    draft, plan = fixture()
    original = plan.visits[0]
    plan.visits = []
    plan.excluded.append(ExcludedCandidate(candidate_id=original.candidate_id))
    with pytest.raises(ValueError, match="mandatory"):
        validate_result(draft, SolveResult(status="feasible", plans=[plan]))


def test_missing_or_unknown_candidate_rejected() -> None:
    draft, plan = fixture()
    plan.excluded = []
    with pytest.raises(ValueError, match="partition"):
        validate_result(draft, SolveResult(status="feasible", plans=[plan]))


def test_invalid_time_window_rejected() -> None:
    draft, plan = fixture()
    plan.visits[0].departure = time(19)
    with pytest.raises(ValueError, match="activity window"):
        validate_result(draft, SolveResult(status="feasible", plans=[plan]))


def test_non_feasible_status_never_contains_plans() -> None:
    draft, plan = fixture()
    validate_result(draft, SolveResult(status="no_solution_found"))
    validate_result(draft, SolveResult(status="infeasible"))
    with pytest.raises(ValueError, match="must not contain"):
        validate_result(draft, SolveResult(status="failed", plans=[plan]))


def test_duplicate_plans_rejected() -> None:
    draft, plan = fixture()
    with pytest.raises(ValueError, match="duplicate plan"):
        validate_result(draft, SolveResult(status="feasible", plans=[plan, plan]))
