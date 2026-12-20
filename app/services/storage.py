import logging
import mimetypes
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config

from app.config import settings

logger = logging.getLogger("comfy_forge.storage")


@lru_cache(maxsize=1)
def _get_r2_client():
    if not settings.r2_configured:
        raise RuntimeError(
            "STORAGE_BACKEND=r2 requires R2_ENDPOINT_URL, R2_BUCKET_NAME, "
            "R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, and R2_PUBLIC_BASE_URL."
        )
    return boto3.client(
        "s3",
        endpoint_url=settings.r2_endpoint_url.strip().rstrip("/"),
        aws_access_key_id=settings.r2_access_key_id.strip(),
        aws_secret_access_key=settings.r2_secret_access_key.strip(),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def _save_to_local(content: bytes, safe_ext: str) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    rel_dir = Path(now.strftime("%Y/%m/%d"))
    target_dir = settings.storage_path / rel_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{uuid.uuid4().hex}{safe_ext}"
    full_path = target_dir / filename
    full_path.write_bytes(content)

    url_path = f"/static/assets/{rel_dir.as_posix()}/{filename}"
    return str(full_path), url_path


def _save_to_r2(content: bytes, safe_ext: str) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    prefix = settings.r2_key_prefix.strip().strip("/")
    date_path = now.strftime("%Y/%m/%d")
    filename = f"{uuid.uuid4().hex}{safe_ext}"
    object_key = f"{prefix}/{date_path}/{filename}" if prefix else f"{date_path}/{filename}"

    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    bucket = settings.r2_bucket_name.strip()

    client = _get_r2_client()
    client.put_object(
        Bucket=bucket,
        Key=object_key,
        Body=content,
        ContentType=content_type,
        CacheControl="public, max-age=31536000, immutable",
    )

    public_base = settings.r2_public_base_url.strip().rstrip("/")
    url_path = f"{public_base}/{object_key}"
    logger.info("Uploaded asset to R2: r2://%s/%s (%d bytes)", bucket, object_key, len(content))
    return f"r2://{bucket}/{object_key}", url_path


def save_asset_bytes(content: bytes, ext: str = ".png") -> tuple[str, str]:
    """Save generated image bytes to Cloudflare R2 (when configured) or local mounted storage."""
    safe_ext = ext if ext.startswith(".") else f".{ext}"
    if settings.use_r2:
        return _save_to_r2(content, safe_ext)
    return _save_to_local(content, safe_ext)


def parse_r2_uri(file_path: str) -> tuple[str, str] | None:
    if not file_path.startswith("r2://"):
        return None
    rest = file_path[5:]
    bucket, sep, key = rest.partition("/")
    if not sep or not bucket or not key:
        raise ValueError(f"Invalid R2 URI: {file_path}")
    return bucket, key


def read_asset_bytes(file_path: str) -> tuple[bytes, str, str]:
    """Read asset bytes from R2 or local disk. Returns (content, content_type, ext)."""
    r2_target = parse_r2_uri(file_path)
    if r2_target:
        bucket, key = r2_target
        client = _get_r2_client()
        obj = client.get_object(Bucket=bucket, Key=key)
        content = obj["Body"].read()
        ext = Path(key).suffix or ".png"
        content_type = obj.get("ContentType") or mimetypes.guess_type(key)[0] or "application/octet-stream"
        return content, content_type, ext

    local_path = Path(file_path).resolve()
    storage_root = settings.storage_path.resolve()
    if storage_root not in local_path.parents or not local_path.is_file():
        raise FileNotFoundError(f"Local asset not found: {file_path}")
    ext = local_path.suffix or ".png"
    content_type = mimetypes.guess_type(local_path.name)[0] or "application/octet-stream"
    return local_path.read_bytes(), content_type, ext


def delete_asset_file(file_path: str) -> str:
    """Delete an asset from R2 or local disk. Returns storage backend ('r2' or 'local')."""
    r2_target = parse_r2_uri(file_path)
    if r2_target:
        bucket, key = r2_target
        client = _get_r2_client()
        client.delete_object(Bucket=bucket, Key=key)
        logger.info("Deleted asset from R2: r2://%s/%s", bucket, key)
        return "r2"

    local_path = Path(file_path).resolve()
    storage_root = settings.storage_path.resolve()
    if storage_root in local_path.parents and local_path.exists():
        local_path.unlink(missing_ok=True)
        logger.info("Deleted local asset: %s", local_path)
    return "local"
