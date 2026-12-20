from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WorkflowCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    version: str = Field(default="v1", min_length=1, max_length=40)
    description: str = Field(default="")
    template_json: dict[str, Any]


class WorkflowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    version: str
    description: str
    template_json: dict[str, Any]
    created_at: datetime


class JobParams(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)
    negative_prompt: str = Field(default="lowres, blurry, bad anatomy, watermark", max_length=1000)
    model: str = Field(default="sdxl_base_1.0.safetensors", max_length=160)
    width: int = Field(default=768, ge=256, le=2048)
    height: int = Field(default=768, ge=256, le=2048)
    steps: int = Field(default=20, ge=1, le=100)
    cfg: float = Field(default=7.0, ge=1.0, le=20.0)
    seed: int | None = Field(default=None, ge=0, le=2147483647)


class JobCreate(BaseModel):
    workflow_id: UUID | None = None
    params: JobParams
    max_attempts: int | None = Field(default=None, ge=1, le=10)


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    url_path: str
    width: int
    height: int
    seed: int
    prompt: str
    model_name: str
    duration_ms: int
    metadata_json: dict[str, Any]
    created_at: datetime


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_id: UUID
    status: str
    params: dict[str, Any]
    worker_id: str | None
    attempt: int
    max_attempts: int
    lease_expires_at: datetime | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    asset: AssetRead | None = None


class WorkerRegister(BaseModel):
    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    worker_type: str = Field(default="mock", pattern="^(mock|comfyui)$")
    gpu_info: str = Field(default="CPU / Mock", max_length=160)


class WorkerHeartbeat(BaseModel):
    job_id: UUID | None = None
    gpu_info: str | None = None


class WorkerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    worker_type: str
    gpu_info: str
    status: str
    last_heartbeat_at: datetime
    created_at: datetime


class ClaimedJobResponse(BaseModel):
    job_id: UUID
    workflow_id: UUID
    workflow_name: str
    workflow_version: str
    attempt: int
    lease_expires_at: datetime
    params: dict[str, Any]
    template_json: dict[str, Any]


class JobFailRequest(BaseModel):
    worker_id: str
    error_message: str = Field(..., min_length=1, max_length=2000)
    retryable: bool = True


class SystemStats(BaseModel):
    pending_jobs: int
    running_jobs: int
    succeeded_jobs: int
    failed_jobs: int
    online_workers: int
    total_assets: int
