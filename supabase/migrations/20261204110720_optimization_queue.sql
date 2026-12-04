-- Private optimization queue. Do not apply to hosted projects without release review.
-- The trusted backend supplies a verified owner UUID and validated activity evidence.
-- All queue transitions take the same short transaction lock; solver execution is outside it.
begin;
create role tabi_queue_service nologin noinherit nobypassrls;
create schema tabi_queue;
revoke all on schema tabi_queue from public, anon, authenticated, service_role;
grant usage on schema tabi_queue to tabi_queue_service;

-- Composite reference prevents cross-owner job snapshots, including during trip deletion.
alter table public.trips add constraint trips_id_owner_unique unique (id, owner_id);
grant select (id, owner_id, revision, draft) on public.trips to tabi_queue_service;
create policy trips_queue_read on public.trips for select to tabi_queue_service using (true);

create table tabi_queue.jobs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null,
    trip_id uuid not null,
    revision bigint not null check (revision >= 1),
    draft jsonb not null check (jsonb_typeof(draft) = 'object' and octet_length(draft::text) <= 524288),
    request jsonb not null check (jsonb_typeof(request) = 'object' and octet_length(request::text) <= 524288),
    requested_plans integer not null check (requested_plans between 1 and 3),
    state text not null default 'queued' check (state in ('queued','running','completed','failed','cancelled')),
    result jsonb check (jsonb_typeof(result) = 'object' and octet_length(result::text) <= 1000000),
    created_at timestamptz not null default clock_timestamp(),
    unique (owner_id, trip_id, revision),
    foreign key (trip_id, owner_id) references public.trips (id, owner_id) on delete cascade,
    check ((state in ('completed','failed')) = (result is not null))
);
create unique index queue_one_active_per_owner on tabi_queue.jobs(owner_id)
where state in ('queued','running');
create index queue_pending on tabi_queue.jobs(created_at, id) where state = 'queued';

-- No job FK: deleting a trip must not release an executing worker's slot prematurely.
-- No payload or token from a user is stored in the usage ledger.
create table tabi_queue.leases (
    job_id uuid primary key,
    owner_id uuid not null unique,
    token uuid not null unique default gen_random_uuid(),
    expires_at timestamptz not null
);
create table tabi_queue.usage_events (
    job_id uuid primary key,
    owner_id uuid not null references auth.users(id) on delete cascade,
    created_at timestamptz not null default clock_timestamp()
);
create index queue_usage_by_owner on tabi_queue.usage_events(owner_id, created_at);

alter table tabi_queue.jobs enable row level security;
alter table tabi_queue.leases enable row level security;
alter table tabi_queue.usage_events enable row level security;
revoke all on all tables in schema tabi_queue from public, anon, authenticated, service_role;
grant select, insert, update, delete on all tables in schema tabi_queue to tabi_queue_service;
create policy jobs_service_only on tabi_queue.jobs for all to tabi_queue_service
using (true) with check (true);
create policy leases_service_only on tabi_queue.leases for all to tabi_queue_service
using (true) with check (true);
create policy usage_service_only on tabi_queue.usage_events for all to tabi_queue_service
using (true) with check (true);

create function tabi_queue.maintain() returns void
language plpgsql security invoker set search_path = ''
as $$
declare
    cutoff timestamptz;
begin
    perform pg_catalog.pg_advisory_xact_lock(84109, 1);
    cutoff := clock_timestamp();
    update tabi_queue.jobs j
    set state = 'failed', result = '{"status":"failed","plans":[],"detail":"Worker lease expired"}'
    from tabi_queue.leases l
    where j.id = l.job_id and j.state = 'running' and l.expires_at <= cutoff;
    delete from tabi_queue.leases where expires_at <= cutoff;
    -- Draft changes invalidate pending work even if no replacement has been submitted.
    update tabi_queue.jobs j set state = 'cancelled'
    where j.state in ('queued','running') and not exists (
        select 1 from public.trips t
        where t.id = j.trip_id and t.owner_id = j.owner_id and t.revision = j.revision
    );
    delete from tabi_queue.jobs j
    where j.created_at <= cutoff - interval '7 days'
      and not exists (select 1 from tabi_queue.leases l where l.job_id = j.id);
    delete from tabi_queue.usage_events where created_at <= cutoff - interval '1 hour';
end;
$$;

create function tabi_queue.submit(
    p_owner uuid, p_trip uuid, p_revision bigint, p_request jsonb, p_authorized_max integer
) returns tabi_queue.jobs
language plpgsql security invoker set search_path = ''
as $$
declare
    snapshot jsonb;
    prior tabi_queue.jobs%rowtype;
    active tabi_queue.jobs%rowtype;
    submitted tabi_queue.jobs%rowtype;
    plans integer;
begin
    perform tabi_queue.maintain();
    if p_owner is null or p_trip is null or p_revision is null or p_revision < 1
       or p_authorized_max is null or p_authorized_max not between 1 and 3
       or p_request is null or jsonb_typeof(p_request) <> 'object'
       or p_request->'revision' is distinct from to_jsonb(p_revision)
       or coalesce(p_request->>'requested_plans', '') not in ('1','2','3')
       or jsonb_typeof(p_request->'requested_plans') is distinct from 'number'
       or octet_length(p_request::text) > 524288 then
        raise exception 'invalid queue request' using errcode = '22023';
    end if;
    plans := (p_request->>'requested_plans')::integer;
    if plans > p_authorized_max then
        raise exception 'plan count not authorized' using errcode = '42501';
    end if;
    select t.draft into snapshot from public.trips t
    where t.id = p_trip and t.owner_id = p_owner and t.revision = p_revision;
    if not found then
        raise exception 'trip unavailable or revision changed' using errcode = 'P0002';
    end if;
    select * into prior from tabi_queue.jobs
    where owner_id = p_owner and trip_id = p_trip and revision = p_revision;
    if found then
        if prior.request <> p_request or prior.draft <> snapshot then
            raise exception 'same revision has different input' using errcode = '23505';
        end if;
        return prior;
    end if;
    select * into active from tabi_queue.jobs
    where owner_id = p_owner and state in ('queued','running');
    if found and (active.trip_id <> p_trip or active.revision >= p_revision) then
        raise exception 'one active job per owner' using errcode = '23505';
    end if;
    if (select count(*) from tabi_queue.usage_events
        where owner_id = p_owner and created_at > clock_timestamp() - interval '1 hour') >= 10
       or (select count(*) from tabi_queue.jobs where state in ('queued','running'))
           - (case when active.id is null then 0 else 1 end) >= 50
       or (select count(*) from tabi_queue.jobs) >= 1000 then
        raise exception 'queue capacity reached' using errcode = '54000';
    end if;
    if active.id is not null then
        update tabi_queue.jobs set state = 'cancelled' where id = active.id;
    end if;
    insert into tabi_queue.jobs(owner_id, trip_id, revision, draft, request, requested_plans)
    values (p_owner, p_trip, p_revision, snapshot, p_request, plans)
    returning * into submitted;
    insert into tabi_queue.usage_events(job_id, owner_id) values (submitted.id, p_owner);
    return submitted;
end;
$$;

create function tabi_queue.current_job(p_owner uuid, p_trip uuid) returns setof tabi_queue.jobs
language plpgsql security invoker set search_path = ''
as $$
begin
    perform tabi_queue.maintain();
    return query select j.* from tabi_queue.jobs j join public.trips t
      on (t.id, t.owner_id, t.revision) = (j.trip_id, j.owner_id, j.revision)
    where j.owner_id = p_owner and j.trip_id = p_trip
      and j.created_at > clock_timestamp() - interval '7 days';
end;
$$;

create function tabi_queue.cancel(p_owner uuid, p_trip uuid, p_job uuid) returns boolean
language plpgsql security invoker set search_path = ''
as $$
begin
    perform tabi_queue.maintain();
    update tabi_queue.jobs j set state = 'cancelled'
    where j.id = p_job and j.owner_id = p_owner and j.trip_id = p_trip
      and j.state in ('queued','running');
    return found;
end;
$$;

create function tabi_queue.claim_next()
returns table(job_id uuid, token uuid, draft jsonb, request jsonb, expires_at timestamptz)
language plpgsql security invoker set search_path = ''
as $$
declare
    picked tabi_queue.jobs%rowtype;
    assigned tabi_queue.leases%rowtype;
begin
    perform tabi_queue.maintain();
    -- Temporary global capacity for the disposable database test; not a production sizing promise.
    if (select count(*) from tabi_queue.leases) >= 2 then
        return;
    end if;
    select j.* into picked from tabi_queue.jobs j
    join public.trips t on (t.id, t.owner_id, t.revision) = (j.trip_id, j.owner_id, j.revision)
    where j.state = 'queued'
      and not exists (select 1 from tabi_queue.leases l where l.owner_id = j.owner_id)
    order by j.created_at, j.id
    limit 1 for update of j skip locked;
    if not found then return; end if;
    insert into tabi_queue.leases(job_id, owner_id, expires_at)
    values (picked.id, picked.owner_id, clock_timestamp() + interval '120 seconds')
    returning * into assigned;
    update tabi_queue.jobs j set state = 'running' where j.id = picked.id;
    return query select picked.id, assigned.token, picked.draft, picked.request, assigned.expires_at;
end;
$$;

create function tabi_queue.finish(p_job uuid, p_token uuid, p_result jsonb) returns boolean
language plpgsql security invoker set search_path = ''
as $$
declare
    job tabi_queue.jobs%rowtype;
    status text;
    plan_count integer;
begin
    perform tabi_queue.maintain();
    if not exists (
        select 1 from tabi_queue.leases l where l.job_id = p_job and l.token = p_token
        and l.expires_at > clock_timestamp()
    ) then
        return false;
    end if;
    select * into job from tabi_queue.jobs where id = p_job for update;
    if not found or job.state <> 'running' then
        delete from tabi_queue.leases l where l.job_id = p_job and l.token = p_token;
        return false;
    end if;
    -- Application must still validate the complete SolveResult against this immutable snapshot.
    if p_result is null or jsonb_typeof(p_result) <> 'object'
       or jsonb_typeof(p_result->'plans') is distinct from 'array'
       or octet_length(p_result::text) > 1000000 then
        raise exception 'invalid result envelope' using errcode = '22023';
    end if;
    status := p_result->>'status';
    plan_count := jsonb_array_length(p_result->'plans');
    if status is null or status not in ('feasible','infeasible','no_solution_found','failed')
       or plan_count > job.requested_plans or ((status = 'feasible') <> (plan_count > 0)) then
        raise exception 'invalid result status or plan count' using errcode = '22023';
    end if;
    update tabi_queue.jobs j
    set state = case when status = 'failed' then 'failed' else 'completed' end,
        result = p_result
    where j.id = p_job and j.state = 'running' and exists (
        select 1 from public.trips t where (t.id, t.owner_id, t.revision) =
        (j.trip_id, j.owner_id, j.revision)
    );
    if not found then
        update tabi_queue.jobs set state = 'cancelled' where id = p_job and state = 'running';
        delete from tabi_queue.leases l where l.job_id = p_job and l.token = p_token;
        return false;
    end if;
    delete from tabi_queue.leases l where l.job_id = p_job and l.token = p_token;
    return true;
end;
$$;

-- No callable functions for browser or service-key roles, including PUBLIC defaults.
revoke execute on all functions in schema tabi_queue from public, anon, authenticated, service_role;
grant execute on all functions in schema tabi_queue to tabi_queue_service;
commit;
