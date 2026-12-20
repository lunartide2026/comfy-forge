from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Asset
from app.schemas import AssetRead

router = APIRouter(prefix="/api/assets", tags=["assets"])


@router.get("", response_model=list[AssetRead])
def search_assets(
    q: str | None = Query(default=None, description="Prompt keyword search (uses pg_trgm GIN index)"),
    model: str | None = Query(default=None, description="Filter by model name"),
    seed: int | None = Query(default=None, description="Filter by exact seed"),
    worker_id: str | None = Query(default=None, description="Filter via JSONB containment (@>)"),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[Asset]:
    stmt = select(Asset).order_by(Asset.created_at.desc()).limit(limit)

    if q and q.strip():
        stmt = stmt.where(Asset.prompt.ilike(f"%{q.strip()}%"))
    if model and model.strip():
        stmt = stmt.where(Asset.model_name.ilike(f"%{model.strip()}%"))
    if seed is not None:
        stmt = stmt.where(Asset.seed == seed)
    if worker_id and worker_id.strip():
        stmt = stmt.where(Asset.metadata_json.contains({"worker_id": worker_id.strip()}))

    return list(db.execute(stmt).scalars().all())
