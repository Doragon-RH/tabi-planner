"""Disposable local database contract and independent-session race tests.

Run only in CI against the CLI-created local stack. No hosted connection string.
"""

import concurrent.futures
import json
import subprocess
from uuid import uuid4

CONTAINER = "supabase_db_tabi-planner"
OWNER, OTHER, THIRD = [str(uuid4()) for _ in range(3)]
TRIP, OTHER_TRIP, THIRD_TRIP = [str(uuid4()) for _ in range(3)]
RESULT = '{"status":"infeasible","plans":[]}'
ROLE = "set role tabi_queue_service; "


def sql(statement: str, *, error: str | None = None) -> str:
    proc = subprocess.run(
        [
            "docker", "exec", "-i", CONTAINER, "psql",
            "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres",
        ],
        input=statement, capture_output=True, text=True, timeout=30,
    )
    if error:
        assert proc.returncode != 0 and error in proc.stderr, proc.stderr
    else:
        assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def submit(owner: str, trip: str, revision: int = 1, maximum: int = 1) -> str:
    request = json.dumps({"revision": revision, "requested_plans": 1, "windows": []})
    return (
        f"select (tabi_queue.submit('{owner}','{trip}',{revision},"
        f"'{request}'::jsonb,{maximum})).id;"
    )


def claim() -> tuple[str, str] | None:
    value = sql(ROLE + "select job_id,token from tabi_queue.claim_next();")
    if not value:
        return None
    job, token = value.split("|")
    return job, token


def finish(job: str, token: str, result: str = RESULT) -> str:
    return sql(ROLE + f"select tabi_queue.finish('{job}','{token}','{result}'::jsonb);")


def main() -> None:
    for identity, trip in [(OWNER, TRIP), (OTHER, OTHER_TRIP), (THIRD, THIRD_TRIP)]:
        sql(
            f"insert into auth.users(id,email) values('{identity}','{identity}@example.test');"
            f"insert into public.trips(id,owner_id,draft) values('{trip}','{identity}','{{}}');"
        )
    for role in ("anon", "authenticated", "service_role"):
        sql(f"set role {role}; select * from tabi_queue.jobs;", error="permission denied")
        sql(f"set role {role}; select * from tabi_queue.claim_next();", error="permission denied")
    assert sql(
        "select rolcanlogin || ':' || rolbypassrls from pg_roles where rolname='tabi_queue_service';"
    ) == "false:false"
    sql(ROLE + submit(OTHER, TRIP), error="trip unavailable")
    sql(ROLE + submit(OWNER, TRIP, 2), error="revision changed")
    sql(
        ROLE + f"select tabi_queue.submit('{OWNER}','{TRIP}',1,"
        "'{\"revision\":1,\"requested_plans\":3}'::jsonb,1);",
        error="plan count not authorized",
    )

    # Concurrent independent clients submitting identical revision create one job.
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        jobs = list(executor.map(lambda _: sql(ROLE + submit(OWNER, TRIP)), range(4)))
    assert len(set(jobs)) == 1
    old = jobs[0]
    assert sql(ROLE + f"select count(*) from tabi_queue.current_job('{OTHER}','{TRIP}');") == "0"
    assert sql(
        f"select count(*) from tabi_queue.usage_events where owner_id='{OWNER}';"
    ) == "1"
    other_job = sql(ROLE + submit(OTHER, OTHER_TRIP))
    third_job = sql(ROLE + submit(THIRD, THIRD_TRIP))

    # Two distinct jobs may run, but a third worker cannot exceed the global capacity.
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        claimed = list(executor.map(lambda _: claim(), range(6)))
    active = {item[0]: item[1] for item in claimed if item is not None}
    assert len([item for item in claimed if item is not None]) == 2
    assert set(active) == {old, other_job}
    assert finish(old, str(uuid4())) == "f"
    sql(
        ROLE + f"select tabi_queue.finish('{old}','{active[old]}',"
        "'{\"status\":\"feasible\",\"plans\":[{},{}]}'::jsonb);",
        error="invalid result status or plan count",
    )
    assert sql(ROLE + f"select tabi_queue.cancel('{OTHER}','{TRIP}','{old}');") == "f"

    # A saved revision invalidates the old result and prevents concurrent work for that owner.
    sql(f"update public.trips set draft='{{\"title\":\"revised\"}}' where id='{TRIP}';")
    new = sql(ROLE + submit(OWNER, TRIP, 2))
    assert new != old
    assert sql(ROLE + f"select id from tabi_queue.current_job('{OWNER}','{TRIP}');") == new
    assert claim() is None
    assert finish(old, active[old]) == "f"
    third_claim = claim()
    assert third_claim is not None and third_claim[0] == third_job

    # Deleting a trip removes its snapshots in the same transaction; lease survives.
    sql(
        "set role authenticated; "
        f"set request.jwt.claims = '{{\"sub\":\"{OTHER}\",\"role\":\"authenticated\",\"is_anonymous\":false}}'; "
        f"delete from public.trips where id='{OTHER_TRIP}';"
    )
    assert sql(f"select count(*) from tabi_queue.jobs where id='{other_job}';") == "0"
    assert sql(f"select count(*) from tabi_queue.leases where job_id='{other_job}';") == "1"
    assert sql(f"select count(*) from tabi_queue.usage_events where job_id='{other_job}';") == "1"
    assert claim() is None
    assert finish(other_job, active[other_job]) == "f"
    new_claim = claim()
    assert new_claim is not None and new_claim[0] == new
    assert finish(new, new_claim[1]) == "t"
    assert finish(new, new_claim[1]) == "f"
    assert sql(f"select state from tabi_queue.jobs where id='{new}';") == "completed"

    # Force expiry with the database clock, never wait two minutes.
    sql(
        f"update tabi_queue.leases set expires_at=clock_timestamp()-interval '1 second' "
        f"where job_id='{third_job}';"
    )
    # Polling alone must show an expired worker as failed.
    assert sql(
        ROLE + f"select state from tabi_queue.current_job('{THIRD}','{THIRD_TRIP}');"
    ) == "failed"
    assert finish(third_job, third_claim[1]) == "f"
    assert sql(f"select state from tabi_queue.jobs where id='{third_job}';") == "failed"
    sql(f"update tabi_queue.jobs set created_at=clock_timestamp()-interval '7 days';")
    sql(ROLE + "select tabi_queue.maintain();")
    assert sql("select count(*) from tabi_queue.jobs;") == "0"
    assert sql("select count(*) from tabi_queue.leases;") == "0"

    # Repeated deletion cannot evade the hourly submission cap.
    for _ in range(8):
        temporary_trip = str(uuid4())
        sql(f"insert into public.trips(id,owner_id,draft) values('{temporary_trip}','{OWNER}','{{}}');")
        sql(ROLE + submit(OWNER, temporary_trip))
        sql(f"delete from public.trips where id='{temporary_trip}';")
    assert sql(f"select count(*) from tabi_queue.usage_events where owner_id='{OWNER}';") == "10"
    sql(ROLE + submit(OWNER, TRIP, 2), error="queue capacity reached")
    sql(f"update tabi_queue.usage_events set created_at=clock_timestamp()-interval '1 hour';")
    assert sql(ROLE + submit(OWNER, TRIP, 2))
    print("Shared PostgreSQL queue draft: owner scope, concurrency, lease, revision and deletion passed")


if __name__ == "__main__":
    main()
