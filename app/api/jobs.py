from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Asset, Job, Worker
from app.schemas import JobCreate, JobRead, SystemStats
from app.services.job_service import create_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.post("", response_model=JobRead, status_code=status.HTTP_201_CREATED)
def submit_job(payload: JobCreate, db: Session = Depends(get_db)) -> Job:
    return create_job(db, payload)


@router.get("", response_model=list[JobRead])
def list_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[Job]:
    stmt = select(Job).options(joinedload(Job.asset)).order_by(Job.created_at.desc()).limit(limit)
    if status_filter:
        stmt = stmt.where(Job.status == status_filter)
    return list(db.execute(stmt).scalars().all())


@router.get("/stats", response_model=SystemStats)
def get_stats(db: Session = Depends(get_db)) -> SystemStats:
    counts = dict(
        db.execute(select(Job.status, func.count(Job.id)).group_by(Job.status)).all()
    )
    online_workers = db.execute(
        select(func.count(Worker.id)).where(Worker.status == "online")
    ).scalar_one()
    total_assets = db.execute(select(func.count(Asset.id))).scalar_one()

    return SystemStats(
        pending_jobs=counts.get("pending", 0),
        running_jobs=counts.get("running", 0),
        succeeded_jobs=counts.get("succeeded", 0),
        failed_jobs=counts.get("failed", 0),
        online_workers=online_workers,
        total_assets=total_assets,
    )


@router.get("/{job_id}", response_model=JobRead)
def get_job(job_id: UUID, db: Session = Depends(get_db)) -> Job:
    job = db.execute(
        select(Job).options(joinedload(Job.asset)).where(Job.id == job_id)
    ).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/{job_id}/retry", response_model=JobRead)
def retry_job(job_id: UUID, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status not in ("failed", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only failed or cancelled jobs can be retried (current={job.status})",
        )
    job.status = "pending"
    job.worker_id = None
    job.lease_expires_at = None
    job.finished_at = None
    job.error_message = None
    if job.attempt >= job.max_attempts:
        job.max_attempts = job.attempt + 1
    db.commit()
    db.refresh(job)
    return job


@router.post("/{job_id}/reproduce", response_model=JobRead, status_code=status.HTTP_201_CREATED)
def reproduce_job(job_id: UUID, db: Session = Depends(get_db)) -> Job:
    """Create a new job with the exact same workflow and parameters (including seed) for reproducibility."""
    orig = db.get(Job, job_id)
    if not orig:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original job not found")

    new_job = Job(
        workflow_id=orig.workflow_id,
        status="pending",
        params=dict(orig.params),
        attempt=0,
        max_attempts=orig.max_attempts,
    )
    db.add(new_job)
    db.commit()
    db.refresh(new_job)
    return new_job
