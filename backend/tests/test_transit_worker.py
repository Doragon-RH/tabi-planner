from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

import pytest
from test_draft_time_cell import DAY, fixture

from app.services.optimization.contracts import SolveResult, validate_result
from app.services.optimization.draft_time_cell import DraftTimeCellSolver, prepare_choices
from app.services.optimization.local_jobs import ActivityEvidence, JobRequest, LocalJobStore
from app.services.optimization.local_worker import (
    configured_worker_provider,
    encode_result,
    solve_claim,
)
from app.services.optimization.route_verification import verify_plan_timing
from app.services.routing.contracts import RoutingUnavailable
from app.services.routing.osrm import OsrmProvider
from app.services.routing.otp import OtpProvider


def test_worker_selects_saved_transport_without_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSRM_BASE_URL", "http://localhost:5000")
    monkeypatch.setenv("OTP_BASE_URL", "http://localhost:8080")
    assert isinstance(configured_worker_provider("car"), OsrmProvider)
    assert isinstance(configured_worker_provider("public_transport"), OtpProvider)
    monkeypatch.setenv("OTP_BASE_URL", "")
    with pytest.raises(RoutingUnavailable, match="not configured"):
        configured_worker_provider("public_transport")


def test_scheduled_draft_requires_no_static_matrix() -> None:
    draft, windows = fixture()
    draft.transport = "public_transport"
    provider = OtpProvider("http://localhost:8080")
    days, _, _, _ = prepare_choices(draft, windows, provider, deadline=monotonic() + 5)
    assert days[0][0].travel_at is not None
    assert days[0][0].travel_minutes == {}
    driving = draft.model_copy(update={"transport": "car"})
    result = DraftTimeCellSolver(driving, windows, provider).solve(
        driving, max_plans=1, deadline=monotonic() + 5
    )
    assert result.status == "failed"
    assert result.detail == "Driving requires a static matrix provider"


def test_public_transport_job_solves_with_otp_and_persists_verified_legs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    draft.transport = "public_transport"
    calls: list[datetime] = []
    shape_requests: list[bool] = []

    def query(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert url == "http://localhost:8080/otp/gtfs/v1"
        departure = datetime.fromisoformat(payload["variables"]["dateTime"]["earliestDeparture"])
        assert departure.date() == DAY
        assert departure.utcoffset() == timedelta(hours=9)
        calls.append(departure)
        shape_requests.append("legGeometry" in payload["query"])
        return {
            "data": {
                "planConnection": {
                    "edges": [
                        {
                            "node": {
                                "start": (departure + timedelta(minutes=5)).isoformat(),
                                "end": (departure + timedelta(minutes=10)).isoformat(),
                                "numberOfTransfers": 0,
                                "legs": [
                                    {
                                        "distance": 1200,
                                        "mode": "BUS",
                                        "legGeometry": {
                                            "length": 3,
                                            "points": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
                                        },
                                        "from": {"name": "Fixture stop A"},
                                        "to": {"name": "Fixture stop B"},
                                        "start": {
                                            "scheduledTime": (
                                                departure + timedelta(minutes=5)
                                            ).isoformat(),
                                            "estimated": None,
                                        },
                                        "end": {
                                            "scheduledTime": (
                                                departure + timedelta(minutes=10)
                                            ).isoformat(),
                                            "estimated": None,
                                        },
                                        "route": {"shortName": "1", "longName": "Fixture route"},
                                        "headsign": "Fixture terminal",
                                        "interlineWithPreviousLeg": False,
                                    }
                                ],
                            }
                        }
                    ],
                    "routingErrors": [],
                }
            }
        }

    provider = OtpProvider("http://localhost:8080", request=query)
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=w.candidate_id,
                day=w.day,
                kind=w.kind,
                opens=w.opens,
                closes=w.closes,
                score=w.score,
                source=w.source,
            )
            for w in windows
        ],
    )
    owner, trip = uuid4(), uuid4()
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    job = store.submit(owner, trip, draft, request)
    claim = store.claim_next()
    assert claim is not None
    result = solve_claim(claim, provider=provider)
    assert result.status == "feasible", result.detail
    plan = result.plans[0]
    assert [visit.candidate_id for visit in plan.visits] == [c.id for c in draft.candidates[:3]]
    assert plan.travel_legs is not None
    assert len(plan.travel_legs) == 4
    assert sum(leg.duration_seconds for leg in plan.travel_legs) == 2400
    assert all(leg.distance_meters == 1200 for leg in plan.travel_legs)
    assert calls[-4:] == [leg.depart_at for leg in plan.travel_legs]
    assert shape_requests[-4:] == [True] * 4
    assert not any(shape_requests[:-4])
    assert all(leg.geometry is not None for leg in plan.travel_legs)
    assert all(leg.transit_details is not None for leg in plan.travel_legs)
    details = plan.travel_legs[0].transit_details
    assert details is not None
    assert details.transfers == 0
    assert details.segments[0].route_name == "Fixture route"
    assert details.segments[0].depart_at == plan.travel_legs[0].depart_at + timedelta(minutes=5)
    assert SolveResult.model_validate_json(encode_result(result)) == result
    validate_result(draft, result)
    # A forged route-detail window must not be persisted.
    forged = result.model_copy(deep=True)
    assert forged.plans[0].travel_legs is not None
    first_leg = forged.plans[0].travel_legs[0]
    assert first_leg.transit_details is not None
    bad = first_leg.transit_details.segments[0].model_copy(
        update={"arrive_at": first_leg.arrive_at + timedelta(minutes=1)}
    )
    first_leg.transit_details = first_leg.transit_details.model_copy(update={"segments": (bad,)})
    with pytest.raises(ValueError, match="Transit segment"):
        store.finish(claim, forged)

    # Drop geometry before sacrificing the existing transit directions.
    without_geometry = result.model_copy(deep=True)
    assert without_geometry.plans[0].travel_legs is not None
    for leg in without_geometry.plans[0].travel_legs:
        leg.geometry = None
    monkeypatch.setattr(
        "app.services.optimization.local_worker.MAX_RESULT_BYTES",
        len(without_geometry.model_dump_json().encode("utf-8")),
    )
    assert SolveResult.model_validate_json(encode_result(result)) == without_geometry
    # When optional details exceed IPC budget, retain the checked aggregate result.
    reduced = result.model_copy(deep=True)
    assert reduced.plans[0].travel_legs is not None
    for leg in reduced.plans[0].travel_legs:
        leg.geometry = None
        leg.transit_details = None
    monkeypatch.setattr(
        "app.services.optimization.local_worker.MAX_RESULT_BYTES",
        len(reduced.model_dump_json().encode("utf-8")),
    )
    assert SolveResult.model_validate_json(encode_result(result)) == reduced
    assert plan.travel_legs[0].transit_details is not None
    store.finish(claim, result)
    assert store.get(owner, trip, job.id).result == result
    with pytest.raises(TimeoutError, match="verification deadline"):
        verify_plan_timing(draft, plan, provider, calculation_deadline=monotonic() - 1)


def test_missing_gtfs_date_is_not_a_proof_of_infeasibility() -> None:
    draft, windows = fixture()
    draft.transport = "public_transport"
    provider = OtpProvider(
        "http://localhost:8080",
        request=lambda *_: {
            "data": {
                "planConnection": {
                    "edges": [],
                    "routingErrors": [{"code": "OUTSIDE_SERVICE_PERIOD"}],
                }
            }
        },
    )
    result = DraftTimeCellSolver(draft, windows, provider).solve(
        draft, max_plans=1, deadline=monotonic() + 5
    )
    assert result.status == "failed"
    assert result.plans == []
