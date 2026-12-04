from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import (
    ExcludedCandidate,
    Plan,
    PlannedTravelLeg,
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
            PlannedVisit(candidate_id=required.id, day=DAY, arrival=time(10), departure=time(11))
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


def test_travel_evidence_matches_itinerary_and_preserves_unknown_distance() -> None:
    draft, plan = fixture()
    jst = timezone(timedelta(hours=9))
    name = draft.candidates[0].location.name
    plan.travel_legs = [
        PlannedTravelLeg(
            day=DAY,
            origin=name,
            destination=name,
            depart_at=datetime.combine(DAY, time(9), tzinfo=jst),
            arrive_at=datetime.combine(DAY, time(9, 20), tzinfo=jst),
            duration_seconds=1200,
            distance_meters=1000,
        ),
        PlannedTravelLeg(
            day=DAY,
            origin=name,
            destination=name,
            depart_at=datetime.combine(DAY, time(11), tzinfo=jst),
            arrive_at=datetime.combine(DAY, time(11, 5), tzinfo=jst),
            duration_seconds=300,
        ),
    ]
    result = SolveResult(status="feasible", plans=[plan])
    validate_result(draft, result)
    restored = SolveResult.model_validate_json(result.model_dump_json())
    validate_result(draft, restored)
    assert restored == result
    assert plan.travel_legs[1].distance_meters is None
    for key, value in [
        ("origin", "unknown"),
        ("arrive_at", datetime.combine(DAY, time(10, 1), tzinfo=jst)),
        ("duration_seconds", 100),
        ("depart_at", datetime.combine(DAY, time(9))),
        ("distance_meters", -1),
    ]:
        invalid = plan.model_copy(deep=True)
        assert invalid.travel_legs is not None
        setattr(invalid.travel_legs[0], key, value)
        with pytest.raises(ValueError, match="Travel leg"):
            validate_result(draft, SolveResult(status="feasible", plans=[invalid]))
    incomplete = plan.model_copy(update={"travel_legs": plan.travel_legs[:1]})
    with pytest.raises(ValueError, match="Incomplete travel"):
        validate_result(draft, SolveResult(status="feasible", plans=[incomplete]))
    draft.days[0].max_travel_minutes = 24
    with pytest.raises(ValueError, match="Daily travel limit"):
        validate_result(draft, result)


def test_time_only_variants_are_rejected_as_duplicate_plans() -> None:
    draft, plan = fixture()
    shifted = plan.model_copy(deep=True)
    shifted.visits[0].arrival = time(11)
    shifted.visits[0].departure = time(12)
    with pytest.raises(ValueError, match="duplicate plan"):
        validate_result(draft, SolveResult(status="feasible", plans=[plan, shifted]))
