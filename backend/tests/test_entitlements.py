from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.services.billing.entitlements import (
    PaidGrant,
    PlanAccessDenied,
    PlanEntitlement,
    authorize_plan_count,
    resolve_entitlement,
)

NOW = datetime(2027, 4, 1, tzinfo=UTC)


def test_free_user_can_request_one_plan_but_not_multiple() -> None:
    policy = resolve_entitlement(uuid4(), uuid4(), (), now=NOW)
    assert policy == PlanEntitlement("free", 1)
    assert authorize_plan_count(1, policy) == 1
    with pytest.raises(PlanAccessDenied):
        authorize_plan_count(2, policy)


def test_trip_scoped_grant_cannot_be_used_for_another_trip_or_owner() -> None:
    owner, trip = uuid4(), uuid4()
    grant = PaidGrant(owner, trip, NOW + timedelta(days=1))
    policy = resolve_entitlement(owner, trip, (grant,), now=NOW)
    assert policy == PlanEntitlement("paid", 3)
    assert authorize_plan_count(3, policy) == 3
    assert resolve_entitlement(owner, uuid4(), (grant,), now=NOW).tier == "free"
    assert resolve_entitlement(uuid4(), trip, (grant,), now=NOW).tier == "free"
    with pytest.raises(PlanAccessDenied):
        authorize_plan_count(4, policy)


def test_expired_grants_are_not_accepted() -> None:
    owner, trip = uuid4(), uuid4()
    grant = PaidGrant(owner, None, NOW)
    assert resolve_entitlement(owner, trip, (grant,), now=NOW).tier == "free"


def test_unbounded_account_grant_and_configurable_limit() -> None:
    owner, trip = uuid4(), uuid4()
    grant = PaidGrant(owner, None, None)
    assert resolve_entitlement(owner, trip, (grant,), now=NOW, paid_max_plans=4) == (
        PlanEntitlement("paid", 4)
    )


def test_invalid_values_rejected() -> None:
    with pytest.raises(ValueError):
        authorize_plan_count(0, PlanEntitlement("free", 1))
    with pytest.raises(ValueError):
        resolve_entitlement(uuid4(), uuid4(), (), now=NOW, paid_max_plans=1)
