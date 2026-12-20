import json
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Worker
from app.schemas import (
    ClaimedJobResponse,
    JobFailRequest,
    JobRead,
    WorkerHeartbeat,
    WorkerRead,
    WorkerRegister,
)
from app.services.job_service import (
    claim_next_job,
    complete_job,
    extend_worker_heartbeat,
    fail_job,
    utcnow,
)
from app.services.storage import save_asset_bytes

router = APIRouter(prefix="/api/workers", tags=["workers"])


def verify_worker_token(x_worker_token: str | None = Header(default=None)) -> None:
    if not x_worker_token or not secrets.compare_digest(x_worker_token, settings.worker_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid worker token")


@router.get("", response_model=list[WorkerRead])
def list_workers(db: Session = Depends(get_db)) -> list[Worker]:
    return list(db.execute(select(Worker).order_by(Worker.last_heartbeat_at.desc())).scalars().all())


@router.post("/register", response_model=WorkerRead, dependencies=[Depends(verify_worker_token)])
def register_worker(payload: WorkerRegister, db: Session = Depends(get_db)) -> Worker:
    now = utcnow()
    worker = db.get(Worker, payload.id)
    if worker:
        worker.name = payload.name
        worker.worker_type = payload.worker_type
        worker.gpu_info = payload.gpu_info
        worker.status = "online"
        worker.last_heartbeat_at = now
    else:
        worker = Worker(
            id=payload.id,
            name=payload.name,
            worker_type=payload.worker_type,
            gpu_info=payload.gpu_info,
            status="online",
            last_heartbeat_at=now,
        )
        db.add(worker)
    db.commit()
    db.refresh(worker)
    return worker


@router.post("/{worker_id}/heartbeat", response_model=WorkerRead, dependencies=[Depends(verify_worker_token)])
def heartbeat(worker_id: str, payload: WorkerHeartbeat, db: Session = Depends(get_db)) -> Worker:
    return extend_worker_heartbeat(db, worker_id, job_id=payload.job_id, gpu_info=payload.gpu_info)


@router.post(
    "/{worker_id}/claim",
    response_model=ClaimedJobResponse | None,
    dependencies=[Depends(verify_worker_token)],
)
def claim_job(worker_id: str, db: Session = Depends(get_db)) -> ClaimedJobResponse | None:
    claimed = claim_next_job(db, worker_id)
    if not claimed:
        return None
    job, workflow = claimed
    return ClaimedJobResponse(
        job_id=job.id,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
        workflow_version=workflow.version,
        attempt=job.attempt,
        lease_expires_at=job.lease_expires_at,
        params=job.params,
        template_json=workflow.template_json,
    )


@router.post(
    "/jobs/{job_id}/complete",
    response_model=JobRead,
    dependencies=[Depends(verify_worker_token)],
)
async def report_job_complete(
    job_id: UUID,
    worker_id: str = Form(...),
    width: int = Form(...),
    height: int = Form(...),
    seed: int = Form(...),
    duration_ms: int = Form(0),
    metadata_json: str = Form("{}"),
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> JobRead:
    content = await image.read()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty image upload")

    ext = ".png"
    if image.filename and "." in image.filename:
        ext = "." + image.filename.rsplit(".", 1)[-1].lower()

    file_path, url_path = save_asset_bytes(content, ext=ext)

    try:
        extra_meta = json.loads(metadata_json) if metadata_json else {}
    except json.JSONDecodeError:
        extra_meta = {}

    return complete_job(
        db=db,
        job_id=job_id,
        worker_id=worker_id,
        file_path=file_path,
        url_path=url_path,
        width=width,
        height=height,
        seed=seed,
        duration_ms=duration_ms,
        extra_metadata=extra_meta,
    )


@router.post(
    "/jobs/{job_id}/fail",
    response_model=JobRead,
    dependencies=[Depends(verify_worker_token)],
)
def report_job_fail(job_id: UUID, payload: JobFailRequest, db: Session = Depends(get_db)) -> JobRead:
    return fail_job(
        db=db,
        job_id=job_id,
        worker_id=payload.worker_id,
        error_message=payload.error_message,
        retryable=payload.retryable,
    )
