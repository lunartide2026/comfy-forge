"""
Concurrent claim verification script.
Submits N pending jobs, then fires M concurrent workers claiming simultaneously
to verify PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` prevents duplicate consumption.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE_URL = os.getenv("TEST_BASE_URL", "http://127.0.0.1:8080")
TOKEN = os.getenv("WORKER_TOKEN", "dev-worker-token-change-me")
HEADERS = {"X-Worker-Token": TOKEN}


def run_test(num_jobs: int = 5, num_workers: int = 8) -> None:
    with httpx.Client(timeout=15.0) as client:
        # Register test workers
        worker_ids = [f"conc-worker-{i}" for i in range(num_workers)]
        for wid in worker_ids:
            r = client.post(
                f"{BASE_URL}/api/workers/register",
                json={"id": wid, "name": wid, "worker_type": "mock", "gpu_info": "Test"},
                headers=HEADERS,
            )
            r.raise_for_status()

        # Submit N jobs
        submitted_ids = set()
        for i in range(num_jobs):
            r = client.post(
                f"{BASE_URL}/api/jobs",
                json={"params": {"prompt": f"concurrency test job #{i} cyberpunk"}},
            )
            r.raise_for_status()
            submitted_ids.add(r.json()["id"])

    def claim(wid: str) -> str | None:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(f"{BASE_URL}/api/workers/{wid}/claim", headers=HEADERS)
            r.raise_for_status()
            body = r.json()
            return body["job_id"] if body else None

    with ThreadPoolExecutor(max_workers=num_workers) as pool:
        results = list(pool.map(claim, worker_ids))

    claimed = [jid for jid in results if jid is not None]
    unique_claimed = set(claimed)

    print(f"Submitted jobs: {len(submitted_ids)}")
    print(f"Concurrent workers: {num_workers}")
    print(f"Claimed total: {len(claimed)}, unique: {len(unique_claimed)}")

    assert len(claimed) == len(unique_claimed), "Duplicate job claimed!"
    assert len(claimed) <= num_jobs, "Claimed more than submitted!"
    print("PASS: Zero duplicate claims under concurrent SKIP LOCKED contention.")


if __name__ == "__main__":
    run_test()
