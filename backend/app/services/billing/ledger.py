"""Provider-independent entitlement ledger. No payment or webhook endpoint is exposed."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.services.billing.entitlements import PaidGrant


class GrantConflict(ValueError):
    """An event ID, revision or immutable grant scope conflicts with stored evidence."""


@dataclass(frozen=True, slots=True)
class GrantEvent:
    event_id: UUID
    grant_id: UUID
    owner_id: UUID
    trip_id: UUID | None
    revision: int
    active: bool
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    def __post_init__(self) -> None:
        if type(self.revision) is not int or not 1 <= self.revision <= 2**63 - 1:
            raise ValueError("Invalid authoritative revision")
        if type(self.active) is not bool:
            raise ValueError("Invalid grant state")
        if self.active:
            if (
                self.valid_from is None
                or self.valid_until is None
                or self.valid_from.utcoffset() is None
                or self.valid_until.utcoffset() is None
                or self.valid_from >= self.valid_until
            ):
                raise ValueError("Active grant requires a finite timezone-aware validity window")
        elif self.valid_from is not None or self.valid_until is not None:
            raise ValueError("Revocation must not include a validity window")


def append_verified_event(connection: Any, event: GrantEvent) -> bool:
    """Append verified state inside a caller-owned transaction.

    Caller must authenticate the authority and check the account/trip binding
    before calling. False means an identical replay, never a conflicting update.
    """
    connection.execute(
        "insert into tabi_billing.grants (grant_id,owner_id,trip_id) "
        "values (%s,%s,%s) on conflict do nothing",
        (event.grant_id, event.owner_id, event.trip_id),
    )
    scope = connection.execute(
        "select owner_id,trip_id from tabi_billing.grants where grant_id=%s",
        (event.grant_id,),
    ).fetchone()
    if scope != (event.owner_id, event.trip_id):
        raise GrantConflict("Grant scope differs from verified identity")
    values = (
        event.event_id,
        event.grant_id,
        event.revision,
        event.active,
        event.valid_from,
        event.valid_until,
    )
    inserted = connection.execute(
        "insert into tabi_billing.events "
        "(event_id,grant_id,revision,active,valid_from,valid_until) "
        "values (%s,%s,%s,%s,%s,%s) on conflict do nothing returning event_id",
        values,
    ).fetchone()
    if inserted is not None:
        return True
    prior = connection.execute(
        "select event_id,grant_id,revision,active,valid_from,valid_until "
        "from tabi_billing.events where event_id=%s",
        (event.event_id,),
    ).fetchone()
    if prior != values:
        raise GrantConflict("Event ID or authoritative revision conflict")
    return False


def grants_for(
    connection: Any, owner_id: UUID, trip_id: UUID, *, now: datetime
) -> tuple[PaidGrant, ...]:
    """Read current state only. An expired or revoked latest event cannot revive an old grant."""
    if now.utcoffset() is None:
        raise ValueError("Current time must be timezone-aware")
    rows = connection.execute(
        "select g.trip_id, e.valid_until from tabi_billing.grants g "
        "cross join lateral (select active,valid_from,valid_until "
        "from tabi_billing.events where grant_id=g.grant_id order by revision desc limit 1) e "
        "where g.owner_id=%s and (g.trip_id is null or g.trip_id=%s) "
        "and e.active and e.valid_from<=%s and e.valid_until>%s "
        "order by e.valid_until desc, g.grant_id limit 1",
        (owner_id, trip_id, now, now),
    ).fetchall()
    # Existing policy only needs one active, correctly scoped grant.
    return tuple(PaidGrant(owner_id, row[0], row[1]) for row in rows)
