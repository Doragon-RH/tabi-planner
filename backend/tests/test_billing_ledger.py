from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.services.billing.ledger import GrantEvent

NOW = datetime(2027, 4, 1, tzinfo=UTC)


def fixture() -> GrantEvent:
    return GrantEvent(uuid4(), uuid4(), uuid4(), uuid4(), 1, True, NOW, NOW + timedelta(days=1))


@pytest.mark.parametrize(
    "changes",
    [
        {"revision": 0},
        {"revision": True},
        {"revision": 2**63},
        {"valid_from": None},
        {"valid_until": None},
        {"valid_until": NOW},
        {"valid_until": NOW.replace(tzinfo=None)},
        {"active": False},
    ],
)
def test_invalid_state_is_rejected_before_database_access(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(fixture(), **changes)


def test_revocation_requires_explicit_state_and_no_window() -> None:
    event = replace(fixture(), active=False, valid_from=None, valid_until=None)
    assert not event.active and event.revision == 1
