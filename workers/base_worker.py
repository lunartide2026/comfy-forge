import json
import logging
import threading
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("comfy_forge.worker")


class BaseWorker(ABC):
    """Outbound-only worker: registers, sends periodic heartbeats/lease renewals, and claims jobs."""

    def __init__(
        self,
        api_base_url: str,
        worker_token: str,
        worker_id: str,
        worker_name: str,
        worker_type: str,
        gpu_info: str,
        poll_interval: float = 2.0,
        heartbeat_interval: float = 15.0,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.headers = {"X-Worker-Token": worker_token}
        self.worker_id = worker_id
        self.worker_name = worker_name
        self.worker_type = worker_type
        self.gpu_info = gpu_info
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval

        self._stop_event = threading.Event()
        self._current_job_id: str | None = None
        self._job_lock = threading.Lock()

    def register(self) -> None:
        payload = {
            "id": self.worker_id,
            "name": self.worker_name,
            "worker_type": self.worker_type,
            "gpu_info": self.gpu_info,
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(f"{self.api_base_url}/api/workers/register", json=payload, headers=self.headers)
            resp.raise_for_status()
        logger.info("Registered worker id=%s type=%s gpu=%s", self.worker_id, self.worker_type, self.gpu_info)

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(self.heartbeat_interval):
            with self._job_lock:
                job_id = self._current_job_id
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(
                        f"{self.api_base_url}/api/workers/{self.worker_id}/heartbeat",
                        json={"job_id": job_id, "gpu_info": self.gpu_info},
                        headers=self.headers,
                    )
                    resp.raise_for_status()
            except Exception as exc:
                logger.warning("Heartbeat failed: %s", exc)

    def _claim_job(self) -> dict[str, Any] | None:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{self.api_base_url}/api/workers/{self.worker_id}/claim",
                headers=self.headers,
            )
            resp.raise_for_status()
            return resp.json()

    def _report_complete(
        self,
        job_id: str,
        image_bytes: bytes,
        width: int,
        height: int,
        seed: int,
        duration_ms: int,
        extra_metadata: dict[str, Any] | None = None,
    ) -> None:
        files = {"image": (f"{job_id}.png", image_bytes, "image/png")}
        data = {
            "worker_id": self.worker_id,
            "width": str(width),
            "height": str(height),
            "seed": str(seed),
            "duration_ms": str(duration_ms),
            "metadata_json": json.dumps(extra_metadata or {}, ensure_ascii=False),
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                f"{self.api_base_url}/api/workers/jobs/{job_id}/complete",
                data=data,
                files=files,
                headers=self.headers,
            )
            resp.raise_for_status()

    def _report_fail(self, job_id: str, error_message: str, retryable: bool = True) -> None:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{self.api_base_url}/api/workers/jobs/{job_id}/fail",
                json={
                    "worker_id": self.worker_id,
                    "error_message": error_message[:1900],
                    "retryable": retryable,
                },
                headers=self.headers,
            )
            resp.raise_for_status()

    @abstractmethod
    def execute_job(self, job: dict[str, Any]) -> tuple[bytes, int, int, int, dict[str, Any]]:
        """Return (png_bytes, width, height, seed, extra_metadata)."""

    def run_forever(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.register()
                break
            except Exception as exc:
                logger.warning("API not ready yet (%s), retrying in 3s...", exc)
                time.sleep(3)

        hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        hb_thread.start()

        logger.info("Worker %s started polling %s", self.worker_id, self.api_base_url)
        try:
            while not self._stop_event.is_set():
                try:
                    job = self._claim_job()
                except Exception as exc:
                    logger.warning("Claim error: %s", exc)
                    time.sleep(self.poll_interval)
                    continue

                if not job:
                    time.sleep(self.poll_interval)
                    continue

                job_id = job["job_id"]
                logger.info("Claimed job %s (attempt %s)", job_id, job["attempt"])
                with self._job_lock:
                    self._current_job_id = job_id

                t0 = time.perf_counter()
                try:
                    img_bytes, width, height, seed, meta = self.execute_job(job)
                    duration_ms = int((time.perf_counter() - t0) * 1000)
                    self._report_complete(job_id, img_bytes, width, height, seed, duration_ms, meta)
                    logger.info("Completed job %s in %dms", job_id, duration_ms)
                except Exception as exc:
                    logger.exception("Job %s failed: %s", job_id, exc)
                    try:
                        self._report_fail(job_id, str(exc), retryable=True)
                    except Exception as report_exc:
                        logger.warning("Failed to report job failure: %s", report_exc)
                finally:
                    with self._job_lock:
                        self._current_job_id = None
        except KeyboardInterrupt:
            logger.info("Stopping worker %s...", self.worker_id)
            self._stop_event.set()
