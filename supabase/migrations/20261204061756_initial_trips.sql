-- Bootstrap SQL input for the initial CLI-generated migration.
-- Never apply directly to a hosted project.
create extension if not exists postgis with schema extensions;

create table public.trips (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    revision bigint not null default 1 check (revision >= 1),
    draft jsonb not null check (jsonb_typeof(draft) = 'object' and octet_length(draft::text) <= 524288),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index trips_owner_id_idx on public.trips (owner_id);
alter table public.trips enable row level security;
revoke all on public.trips from public, anon, authenticated;
grant select, delete on public.trips to authenticated;
grant insert (draft), update (draft) on public.trips to authenticated;

create policy trips_select on public.trips for select to authenticated
using ((select auth.uid()) = owner_id and (select auth.jwt()->>'is_anonymous') = 'false');

create policy trips_insert on public.trips for insert to authenticated
with check ((select auth.uid()) = owner_id and (select auth.jwt()->>'is_anonymous') = 'false');

create policy trips_update on public.trips for update to authenticated
using ((select auth.uid()) = owner_id and (select auth.jwt()->>'is_anonymous') = 'false')
with check ((select auth.uid()) = owner_id and (select auth.jwt()->>'is_anonymous') = 'false');

create policy trips_delete on public.trips for delete to authenticated
using ((select auth.uid()) = owner_id and (select auth.jwt()->>'is_anonymous') = 'false');

create function public.bump_trip_revision() returns trigger
language plpgsql security invoker set search_path = ''
as $$
begin
    new.revision := old.revision + 1;
    new.updated_at := now();
    return new;
end;
$$;
revoke execute on function public.bump_trip_revision() from public, anon, authenticated;

create trigger trips_revision_before_update before update on public.trips
for each row execute function public.bump_trip_revision();
