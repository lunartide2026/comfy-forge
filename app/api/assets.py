from uuid import UUID

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Asset
from app.schemas import AssetRead
from app.services.storage import delete_asset_file, read_asset_bytes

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


@router.get("/{asset_id}/download")
def download_asset(asset_id: UUID, db: Session = Depends(get_db)) -> Response:
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    try:
        content, content_type, ext = read_asset_bytes(asset.file_path)
    except (FileNotFoundError, ClientError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Asset file unavailable in storage: {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to read asset from storage: {exc}",
        ) from exc

    filename = f"comfyforge_{asset.seed}_{str(asset.id)[:8]}{ext}"
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{asset_id}")
def delete_asset(asset_id: UUID, db: Session = Depends(get_db)) -> dict[str, str | bool]:
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    try:
        storage_backend = delete_asset_file(asset.file_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to delete file from storage: {exc}",
        ) from exc

    db.delete(asset)
    db.commit()
    return {"deleted": True, "asset_id": str(asset_id), "storage": storage_backend}
