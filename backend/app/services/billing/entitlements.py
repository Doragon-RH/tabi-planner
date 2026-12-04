"""Server-side entitlement policy, separate from any payment provider."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

Tier = Literal["free", "paid"]


class PlanAccessDenied(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class PaidGrant:
    owner_id: UUID
    # A trip-scoped grant supports pay-per-trip. None permits all trips.
    trip_id: UUID | None
    valid_until: datetime | None

    def __post_init__(self) -> None:
        if self.valid_until is not None and self.valid_until.utcoffset() is None:
            raise ValueError("grant expiry must be timezone-aware")


@dataclass(frozen=True, slots=True)
class PlanEntitlement:
    tier: Tier
    max_plans: int


def resolve_entitlement(
    owner_id: UUID,
    trip_id: UUID,
    grants: tuple[PaidGrant, ...],
    *,
    now: datetime,
    paid_max_plans: int = 3,
) -> PlanEntitlement:
    """Grants must come from trusted server-side storage, not the request body."""
    if now.utcoffset() is None:
        raise ValueError("current time must be timezone-aware")
    if paid_max_plans < 2:
        raise ValueError("paid comparison requires at least two plans")
    paid = any(
        grant.owner_id == owner_id
        and (grant.trip_id is None or grant.trip_id == trip_id)
        and (grant.valid_until is None or now < grant.valid_until)
        for grant in grants
    )
    return PlanEntitlement("paid", paid_max_plans) if paid else PlanEntitlement("free", 1)


def authorize_plan_count(requested: int, entitlement: PlanEntitlement) -> int:
    """Reject unauthorized work instead of silently generating extra plans."""
    if requested < 1:
        raise ValueError("at least one plan must be requested")
    if requested > entitlement.max_plans:
        raise PlanAccessDenied("requested plan count exceeds entitlement")
    return requested
