import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings


def save_asset_bytes(content: bytes, ext: str = ".png") -> tuple[str, str]:
    """Save generated image bytes to local mounted storage and return (file_path, url_path)."""
    now = datetime.now(timezone.utc)
    rel_dir = Path(now.strftime("%Y/%m/%d"))
    target_dir = settings.storage_path / rel_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_ext = ext if ext.startswith(".") else f".{ext}"
    filename = f"{uuid.uuid4().hex}{safe_ext}"
    full_path = target_dir / filename
    full_path.write_bytes(content)

    url_path = f"/static/assets/{rel_dir.as_posix()}/{filename}"
    return str(full_path), url_path
