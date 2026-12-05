-- Serialize trusted ledger state changes with paid job admission.
-- All ledger writes acquire this short lock. No routing or solving under the lock.
create function tabi_billing.lock_ledger_write() returns trigger
language plpgsql security invoker set search_path = ''
as $$
begin
    perform pg_catalog.pg_advisory_xact_lock(84109, 2);
    return null;
end;
$$;
revoke all on function tabi_billing.lock_ledger_write() from public, anon, authenticated, service_role;
grant execute on function tabi_billing.lock_ledger_write() to tabi_billing_writer;
create trigger grant_admission_lock before insert or update or delete
    on tabi_billing.grants for each statement execute function tabi_billing.lock_ledger_write();
create trigger event_admission_lock before insert or update or delete
    on tabi_billing.events for each statement execute function tabi_billing.lock_ledger_write();

-- The trusted queue role needs only read access to recheck paid admission.
-- Data API roles still have no schema access.
grant usage on schema tabi_billing to tabi_queue_service;
grant select on tabi_billing.grants, tabi_billing.events to tabi_queue_service;
create policy grant_queue_read on tabi_billing.grants for select to tabi_queue_service using (true);
create policy event_queue_read on tabi_billing.events for select to tabi_queue_service using (true);
