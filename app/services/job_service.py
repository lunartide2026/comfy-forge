import random
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import Asset, Job, Worker, Workflow
from app.schemas import JobCreate


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_job(db: Session, payload: JobCreate) -> Job:
    if payload.workflow_id:
        workflow = db.get(Workflow, payload.workflow_id)
        if not workflow:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    else:
        workflow = db.execute(
            select(Workflow).order_by(Workflow.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        if not workflow:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No workflow template available. Please create a workflow first.",
            )

    params_dict = payload.params.model_dump()
    if params_dict.get("seed") is None:
        params_dict["seed"] = random.randint(1, 2147483647)

    job = Job(
        workflow_id=workflow.id,
        status="pending",
        params=params_dict,
        attempt=0,
        max_attempts=payload.max_attempts or settings.default_max_attempts,
    )
    db.add(job)
    db.commit()
    return db.execute(
        select(Job).options(joinedload(Job.asset)).where(Job.id == job.id)
    ).scalar_one()


def claim_next_job(db: Session, worker_id: str) -> tuple[Job, Workflow] | None:
    """Atomically claim one pending job using PostgreSQL SELECT ... FOR UPDATE SKIP LOCKED."""
    now = utcnow()
    worker = db.get(Worker, worker_id)
    if not worker:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worker not registered")

    worker.status = "online"
    worker.last_heartbeat_at = now

    stmt = (
        select(Job)
        .where(Job.status == "pending")
        .order_by(Job.created_at.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    job = db.execute(stmt).scalar_one_or_none()
    if not job:
        db.commit()
        return None

    job.status = "running"
    job.worker_id = worker_id
    job.attempt += 1
    job.started_at = now
    job.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)
    job.error_message = None

    workflow = db.get(Workflow, job.workflow_id)
    db.commit()
    return db.execute(
        select(Job).options(joinedload(Job.asset)).where(Job.id == job.id)
    ).scalar_one(), workflow


def extend_worker_heartbeat(
    db: Session, worker_id: str, job_id: UUID | None = None, gpu_info: str | None = None
) -> Worker:
    now = utcnow()
    worker = db.get(Worker, worker_id)
    if not worker:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worker not registered")

    worker.status = "online"
    worker.last_heartbeat_at = now
    if gpu_info:
        worker.gpu_info = gpu_info

    if job_id:
        job = db.get(Job, job_id)
        if job and job.status == "running" and job.worker_id == worker_id:
            job.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)

    db.commit()
    db.refresh(worker)
    return worker


def complete_job(
    db: Session,
    job_id: UUID,
    worker_id: str,
    file_path: str,
    url_path: str,
    width: int,
    height: int,
    seed: int,
    duration_ms: int,
    extra_metadata: dict | None = None,
) -> Job:
    now = utcnow()
    job = db.execute(
        select(Job).where(Job.id == job_id).with_for_update()
    ).scalar_one_or_none()

    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status != "running" or job.worker_id != worker_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job lease mismatch (status={job.status}, owner={job.worker_id})",
        )

    metadata = {
        **(job.params or {}),
        **(extra_metadata or {}),
        "worker_id": worker_id,
        "attempt": job.attempt,
    }

    asset = Asset(
        job_id=job.id,
        file_path=file_path,
        url_path=url_path,
        width=width,
        height=height,
        seed=seed,
        prompt=str(job.params.get("prompt", "")),
        model_name=str(job.params.get("model", "sdxl_base_1.0")),
        duration_ms=duration_ms,
        metadata_json=metadata,
    )
    db.add(asset)

    job.status = "succeeded"
    job.finished_at = now
    job.lease_expires_at = None
    job.error_message = None

    db.commit()
    return db.execute(
        select(Job).options(joinedload(Job.asset)).where(Job.id == job.id)
    ).scalar_one()


def fail_job(
    db: Session,
    job_id: UUID,
    worker_id: str,
    error_message: str,
    retryable: bool = True,
) -> Job:
    now = utcnow()
    job = db.execute(select(Job).where(Job.id == job_id).with_for_update()).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status != "running" or job.worker_id != worker_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job lease mismatch (status={job.status}, owner={job.worker_id})",
        )

    if retryable and job.attempt < job.max_attempts:
        job.status = "pending"
        job.worker_id = None
        job.lease_expires_at = None
        job.error_message = f"[Attempt {job.attempt}/{job.max_attempts}] {error_message} (requeued)"
    else:
        job.status = "failed"
        job.finished_at = now
        job.lease_expires_at = None
        job.error_message = error_message

    db.commit()
    return db.execute(
        select(Job).options(joinedload(Job.asset)).where(Job.id == job.id)
    ).scalar_one()


def reap_expired_jobs_and_workers(db: Session) -> dict[str, int]:
    """Reclaim jobs whose worker lease expired and mark stale workers offline."""
    now = utcnow()
    requeued = 0
    failed = 0

    expired_jobs = (
        db.execute(
            select(Job)
            .where(Job.status == "running", Job.lease_expires_at < now)
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )

    for job in expired_jobs:
        if job.attempt < job.max_attempts:
            job.status = "pending"
            job.worker_id = None
            job.lease_expires_at = None
            job.error_message = f"Worker lease expired on attempt {job.attempt}; requeued automatically"
            requeued += 1
        else:
            job.status = "failed"
            job.finished_at = now
            job.lease_expires_at = None
            job.error_message = f"Exceeded max_attempts ({job.max_attempts}) after worker timeout"
            failed += 1

    offline_cutoff = now - timedelta(seconds=settings.worker_offline_seconds)
    stale_workers = (
        db.execute(
            select(Worker).where(Worker.status == "online", Worker.last_heartbeat_at < offline_cutoff)
        )
        .scalars()
        .all()
    )
    for worker in stale_workers:
        worker.status = "offline"

    if requeued or failed or stale_workers:
        db.commit()

    return {"requeued": requeued, "failed": failed, "offline_workers": len(stale_workers)}
