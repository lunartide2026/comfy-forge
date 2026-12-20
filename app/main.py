import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import assets, jobs, workers, workflows
from app.config import settings
from app.database import SessionLocal
from app.models import Workflow
from app.services.job_service import reap_expired_jobs_and_workers

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("comfy_forge")

BASE_DIR = Path(__file__).resolve().parent.parent


def seed_default_workflow() -> None:
    wf_file = BASE_DIR / "workflows" / "sdxl_basic_v1.json"
    if not wf_file.exists():
        return
    with SessionLocal() as db:
        exists = db.execute(
            select(Workflow).where(Workflow.name == "sdxl-txt2img", Workflow.version == "v1")
        ).scalar_one_or_none()
        if not exists:
            template_json = json.loads(wf_file.read_text(encoding="utf-8"))
            db.add(
                Workflow(
                    name="sdxl-txt2img",
                    version="v1",
                    description="Default SDXL text-to-image ComfyUI API workflow",
                    template_json=template_json,
                )
            )
            db.commit()
            logger.info("Seeded default workflow: sdxl-txt2img v1")


async def reaper_loop() -> None:
    while True:
        try:
            with SessionLocal() as db:
                result = reap_expired_jobs_and_workers(db)
                if any(result.values()):
                    logger.warning("Reaper reclaimed resources: %s", result)
        except Exception as exc:
            logger.exception("Reaper loop error: %s", exc)
        await asyncio.sleep(settings.reaper_interval_seconds)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.storage_path.mkdir(parents=True, exist_ok=True)
    try:
        seed_default_workflow()
    except Exception as exc:
        logger.warning("Skipping default workflow seed: %s", exc)

    reaper_task = asyncio.create_task(reaper_loop())
    try:
        yield
    finally:
        reaper_task.cancel()
        try:
            await reaper_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="ComfyForge - Async AI Image Task Scheduler",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(workflows.router)
app.include_router(jobs.router)
app.include_router(workers.router)
app.include_router(assets.router)

app.mount("/static/assets", StaticFiles(directory=str(settings.storage_path)), name="assets")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(BASE_DIR / "web" / "index.html")
