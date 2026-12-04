"""Local-only diagnostics for configured route engines."""

import os
from collections.abc import Callable
from datetime import datetime
from threading import BoundedSemaphore
from typing import Literal, Self

from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator

from app.domain.planning import DomainModel, Transport
from app.services.routing.contracts import Coordinate, RoutingProvider, RoutingUnavailable
from app.services.routing.osrm import OsrmProvider
from app.services.routing.otp import OtpProvider


class RoutePoint(DomainModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)

    def coordinate(self) -> Coordinate:
        return Coordinate(self.latitude, self.longitude)


class RouteInput(DomainModel):
    origin: RoutePoint
    destination: RoutePoint
    transport: Transport
    departure: datetime

    @model_validator(mode="after")
    def timezone_required(self) -> Self:
        if self.departure.utcoffset() is None:
            raise ValueError("departure must include a timezone offset")
        return self


class RouteResponse(DomainModel):
    status: Literal["route_found", "no_route"]
    duration_seconds: float | None = None
    distance_meters: float | None = None
    estimate: Literal["static_driving", "scheduled_transit"]


def configured_provider(transport: Transport) -> RoutingProvider:
    try:
        if transport == "car":
            return OsrmProvider(os.environ.get("OSRM_BASE_URL", ""))
        return OtpProvider(os.environ.get("OTP_BASE_URL", ""))
    except ValueError as exc:
        raise HTTPException(503, "Routing engine is not configured") from exc


def create_routing_router(
    *,
    enabled: bool,
    provider: Callable[[Transport], RoutingProvider] = configured_provider,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/routing", tags=["routing"])
    slots = BoundedSemaphore(2)

    @router.post("/route", response_model=RouteResponse)
    def route(request: RouteInput) -> RouteResponse:
        if not enabled:
            raise HTTPException(404, "Not found")
        engine = provider(request.transport)
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "Route lookup busy")
        try:
            cost = engine.route(
                request.origin.coordinate(), request.destination.coordinate(), request.departure
            )
        except RoutingUnavailable as exc:
            raise HTTPException(503, "Route data unavailable or inconclusive") from exc
        finally:
            slots.release()
        estimate: Literal["static_driving", "scheduled_transit"] = (
            "static_driving" if request.transport == "car" else "scheduled_transit"
        )
        if cost is None:
            return RouteResponse(status="no_route", estimate=estimate)
        return RouteResponse(
            status="route_found",
            duration_seconds=cost.duration_seconds,
            distance_meters=cost.distance_meters,
            estimate=estimate,
        )

    return router
