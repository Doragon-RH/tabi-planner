from datetime import datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routing import create_routing_router
from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost


class Provider:
    def __init__(self, cost: TravelCost | None, *, unavailable: bool = False) -> None:
        self.cost = cost
        self.unavailable = unavailable

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        assert origin == Coordinate(35, 135)
        assert destination == Coordinate(35.1, 135.1)
        assert departure.utcoffset() is not None
        if self.unavailable:
            raise RoutingUnavailable("missing graph")
        return self.cost


def payload() -> dict[str, Any]:
    return {
        "origin": {"latitude": 35, "longitude": 135},
        "destination": {"latitude": 35.1, "longitude": 135.1},
        "transport": "car",
        "departure": "2027-04-01T09:00:00+09:00",
    }


def api(provider: Provider, *, enabled: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(create_routing_router(enabled=enabled, provider=lambda _: provider))
    return TestClient(app)


def test_route_preview_reports_static_driving_estimate() -> None:
    response = api(Provider(TravelCost(125.5, 1000))).post("/api/v1/routing/route", json=payload())
    assert response.status_code == 200
    assert response.json() == {
        "status": "route_found",
        "duration_seconds": 125.5,
        "distance_meters": 1000,
        "estimate": "static_driving",
    }


def test_missing_data_is_not_no_route() -> None:
    endpoint = "/api/v1/routing/route"
    assert api(Provider(None, unavailable=True)).post(endpoint, json=payload()).status_code == 503
    result = api(Provider(None)).post(endpoint, json=payload())
    assert result.json()["status"] == "no_route"


def test_requires_timezone_and_disables_public_api() -> None:
    endpoint = "/api/v1/routing/route"
    request = payload()
    assert api(Provider(None), enabled=False).post(endpoint, json=request).status_code == 404
    request["departure"] = "2027-04-01T09:00:00"
    assert api(Provider(None)).post(endpoint, json=request).status_code == 422
