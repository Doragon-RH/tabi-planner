-- Development draft only. Apply in a disposable local transaction, then roll back.
create role tabi_billing_reader nologin noinherit nosuperuser nobypassrls;
create role tabi_billing_writer nologin noinherit nosuperuser nobypassrls;
create schema tabi_billing;
revoke all on schema tabi_billing from public, anon, authenticated, service_role;
grant usage on schema tabi_billing to tabi_billing_reader, tabi_billing_writer;

-- Identity and scope are immutable; one grant can never move to another account/trip.
create table tabi_billing.grants (
    grant_id uuid primary key,
    owner_id uuid not null,
    trip_id uuid
);
create index billing_grants_scope on tabi_billing.grants (owner_id, trip_id);

-- A verified authority must supply a stable event ID and monotonic state revision.
-- An older event can be recorded for audit without changing the current state.
create table tabi_billing.events (
    event_id uuid primary key,
    grant_id uuid not null references tabi_billing.grants(grant_id),
    revision bigint not null check (revision > 0),
    active boolean not null,
    valid_from timestamptz,
    valid_until timestamptz,
    recorded_at timestamptz not null default now(),
    unique (grant_id, revision),
    check (
        (active and valid_from is not null and valid_until is not null
            and isfinite(valid_from) and isfinite(valid_until) and valid_from < valid_until)
        or (not active and valid_from is null and valid_until is null)
    )
);

alter table tabi_billing.grants enable row level security;
alter table tabi_billing.events enable row level security;
revoke all on all tables in schema tabi_billing from public, anon, authenticated, service_role;
grant select on all tables in schema tabi_billing to tabi_billing_reader, tabi_billing_writer;
grant insert on all tables in schema tabi_billing to tabi_billing_writer;
create policy grant_read on tabi_billing.grants for select
    to tabi_billing_reader, tabi_billing_writer using (true);
create policy grant_append on tabi_billing.grants for insert to tabi_billing_writer with check (true);
create policy event_read on tabi_billing.events for select
    to tabi_billing_reader, tabi_billing_writer using (true);
create policy event_append on tabi_billing.events for insert to tabi_billing_writer with check (true);
