"""Reference job state machine for the future persistent worker."""

from dataclasses import dataclass, replace
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from app.domain.planning import TripDraft
from app.services.optimization.contracts import SolveResult, validate_result
from app.services.planning import validate_draft

JobState = Literal["queued", "running", "completed", "failed", "cancelled"]


class JobNotFound(LookupError):
    pass


class JobConflict(RuntimeError):
    pass


class QueueUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OptimizationJob:
    id: UUID
    owner_id: UUID
    trip_id: UUID
    revision: int
    state: JobState
    draft: TripDraft
    requested_plans: int = 1
    result: SolveResult | None = None


def copy_job(job: OptimizationJob) -> OptimizationJob:
    return replace(
        job,
        draft=job.draft.model_copy(deep=True),
        result=job.result.model_copy(deep=True) if job.result is not None else None,
    )


class InMemoryJobStore:
    """Local tests only. Not a durable or cross-process production queue."""

    def __init__(self, *, max_active_per_owner: int = 1) -> None:
        if max_active_per_owner < 1:
            raise ValueError("active job limit must be positive")
        self._max_active = max_active_per_owner
        self._jobs: dict[UUID, OptimizationJob] = {}
        self._lock = Lock()

    def submit(
        self,
        owner_id: UUID,
        trip_id: UUID,
        revision: int,
        draft: TripDraft,
        *,
        requested_plans: int = 1,
    ) -> OptimizationJob:
        if requested_plans < 1:
            raise ValueError("requested plans must be positive")
        if revision < 1 or validate_draft(draft).status != "ready_for_route_lookup":
            raise ValueError("invalid or incomplete job input")
        with self._lock:
            active = [
                job
                for job in self._jobs.values()
                if job.owner_id == owner_id and job.state in {"queued", "running"}
            ]
            for job in active:
                if job.trip_id == trip_id and job.revision == revision:
                    if job.draft != draft or job.requested_plans != requested_plans:
                        raise JobConflict("same revision has different input")
                    return copy_job(job)
            if len(active) >= self._max_active:
                raise JobConflict("active job limit reached")
            job = OptimizationJob(
                id=uuid4(),
                owner_id=owner_id,
                trip_id=trip_id,
                revision=revision,
                state="queued",
                draft=draft.model_copy(deep=True),
                requested_plans=requested_plans,
            )
            self._jobs[job.id] = job
            return copy_job(job)

    def _owned(self, owner_id: UUID, job_id: UUID) -> OptimizationJob:
        job = self._jobs.get(job_id)
        if job is None or job.owner_id != owner_id:
            raise JobNotFound("job not found")
        return job

    def get(self, owner_id: UUID, job_id: UUID) -> OptimizationJob:
        with self._lock:
            return copy_job(self._owned(owner_id, job_id))

    def claim(self, owner_id: UUID, job_id: UUID) -> OptimizationJob:
        with self._lock:
            job = self._owned(owner_id, job_id)
            if job.state != "queued":
                raise JobConflict("only queued jobs can be claimed")
            updated = replace(job, state="running")
            self._jobs[job.id] = updated
            return copy_job(updated)

    def complete(self, owner_id: UUID, job_id: UUID, result: SolveResult) -> OptimizationJob:
        with self._lock:
            job = self._owned(owner_id, job_id)
            if job.state != "running":
                raise JobConflict("only running jobs can be completed")
            if len(result.plans) > job.requested_plans:
                raise ValueError("solver returned more plans than authorized")
            validate_result(job.draft, result)
            state: JobState = "failed" if result.status == "failed" else "completed"
            updated = replace(job, state=state, result=result.model_copy(deep=True))
            self._jobs[job.id] = updated
            return copy_job(updated)

    def cancel(self, owner_id: UUID, job_id: UUID) -> OptimizationJob:
        with self._lock:
            job = self._owned(owner_id, job_id)
            if job.state not in {"queued", "running"}:
                raise JobConflict("only active jobs can be cancelled")
            updated = replace(job, state="cancelled")
            self._jobs[job.id] = updated
            return copy_job(updated)
