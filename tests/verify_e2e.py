"""End-to-end verification against the live Nginx + FastAPI + Postgres + MockWorker stack."""
import os
import time
import httpx

BASE_URL = os.getenv("TEST_BASE_URL", "http://127.0.0.1:8080")


def main() -> None:
    with httpx.Client(timeout=15.0) as client:
        # 1. Health & default workflow seed
        assert client.get(f"{BASE_URL}/health").json()["status"] == "ok"
        wfs = client.get(f"{BASE_URL}/api/workflows").json()
        assert len(wfs) >= 1, "Default workflow not seeded"
        print(f"[1/5] Health OK, seeded workflows: {[w['name'] + ':' + w['version'] for w in wfs]}")

        # 2. Submit job
        r = client.post(
            f"{BASE_URL}/api/jobs",
            json={"params": {"prompt": "cyberpunk neon street rain e2e test", "seed": 123456}},
        )
        r.raise_for_status()
        job_id = r.json()["id"]
        print(f"[2/5] Submitted job: {job_id}")

        # 3. Wait for Mock Worker to finish
        job = None
        for _ in range(20):
            job = client.get(f"{BASE_URL}/api/jobs/{job_id}").json()
            if job["status"] == "succeeded":
                break
            assert job["status"] != "failed", f"Job failed: {job}"
            time.sleep(0.8)
        assert job and job["status"] == "succeeded", f"Job timed out: {job}"
        asset_url = job["asset"]["url_path"]
        print(f"[3/5] Job succeeded via {job['worker_id']}, asset: {asset_url}")

        # 4. Verify Nginx static asset serving & pg_trgm prompt search
        img_resp = client.get(f"{BASE_URL}{asset_url}")
        assert img_resp.status_code == 200 and img_resp.content[:8] == b"\x89PNG\r\n\x1a\n"
        found = client.get(f"{BASE_URL}/api/assets", params={"q": "cyberpunk", "seed": 123456}).json()
        assert any(a["job_id"] == job_id for a in found), "Asset not found via pg_trgm search"
        print(f"[4/5] Static PNG served ({len(img_resp.content)} bytes) & pg_trgm search matched {len(found)} asset(s)")

        # 5. Verify reproduce endpoint
        rep = client.post(f"{BASE_URL}/api/jobs/{job_id}/reproduce")
        rep.raise_for_status()
        rep_job = rep.json()
        assert rep_job["params"]["seed"] == 123456
        print(f"[5/5] Reproduce endpoint OK -> new job {rep_job['id']} with identical seed={rep_job['params']['seed']}")
        print("ALL E2E CHECKS PASSED!")


if __name__ == "__main__":
    main()
