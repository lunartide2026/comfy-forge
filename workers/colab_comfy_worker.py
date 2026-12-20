"""
Real Colab ComfyUI Worker.

Run this script inside Google Colab (alongside a running ComfyUI on 127.0.0.1:8188):
    export API_BASE_URL=https://your-vps-domain.com
    export WORKER_TOKEN=your-secret-token
    export WORKER_ID=colab-t4-01
    python -m workers.colab_comfy_worker

Because the worker pulls tasks outbound over HTTPS, Colab needs NO public IP or ngrok tunnel.
"""
import copy
import io
import os
import subprocess
import time
from typing import Any

import httpx
from PIL import Image

from workers.base_worker import BaseWorker


def detect_gpu_info() -> str:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return out.splitlines()[0] if out else "NVIDIA GPU"
    except Exception:
        return "Colab GPU (nvidia-smi unavailable)"


def render_workflow_template(template: Any, params: dict[str, Any]) -> Any:
    """Recursively replace '{{key}}' placeholders in a ComfyUI API workflow JSON."""
    if isinstance(template, dict):
        return {k: render_workflow_template(v, params) for k, v in template.items()}
    if isinstance(template, list):
        return [render_workflow_template(item, params) for item in template]
    if isinstance(template, str) and template.startswith("{{") and template.endswith("}}"):
        key = template[2:-2].strip()
        if key in params:
            return params[key]
    return template


class ColabComfyWorker(BaseWorker):
    def __init__(self, comfy_url: str = "http://127.0.0.1:8188", job_timeout: int = 300, **kwargs: Any) -> None:
        super().__init__(worker_type="comfyui", **kwargs)
        self.comfy_url = comfy_url.rstrip("/")
        self.job_timeout = job_timeout

    def execute_job(self, job: dict[str, Any]) -> tuple[bytes, int, int, int, dict[str, Any]]:
        params = job["params"]
        seed = int(params.get("seed", 42))
        prompt_graph = render_workflow_template(copy.deepcopy(job["template_json"]), params)

        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{self.comfy_url}/prompt",
                json={"prompt": prompt_graph, "client_id": self.worker_id},
            )
            resp.raise_for_status()
            prompt_id = resp.json()["prompt_id"]

            deadline = time.time() + self.job_timeout
            output_image_info: dict[str, Any] | None = None
            while time.time() < deadline:
                hist_resp = client.get(f"{self.comfy_url}/history/{prompt_id}")
                hist_resp.raise_for_status()
                hist = hist_resp.json()
                if prompt_id in hist:
                    outputs = hist[prompt_id].get("outputs", {})
                    for node_out in outputs.values():
                        images = node_out.get("images")
                        if images:
                            output_image_info = images[0]
                            break
                    if output_image_info:
                        break
                time.sleep(1.5)

            if not output_image_info:
                raise TimeoutError(f"ComfyUI prompt {prompt_id} did not produce an image within {self.job_timeout}s")

            view_resp = client.get(
                f"{self.comfy_url}/view",
                params={
                    "filename": output_image_info["filename"],
                    "subfolder": output_image_info.get("subfolder", ""),
                    "type": output_image_info.get("type", "output"),
                },
                timeout=60.0,
            )
            view_resp.raise_for_status()
            img_bytes = view_resp.content

        with Image.open(io.BytesIO(img_bytes)) as im:
            width, height = im.size

        return (
            img_bytes,
            width,
            height,
            seed,
            {
                "renderer": "comfyui",
                "comfy_prompt_id": prompt_id,
                "workflow": f"{job['workflow_name']}:{job['workflow_version']}",
            },
        )


def main() -> None:
    worker = ColabComfyWorker(
        comfy_url=os.getenv("COMFY_URL", "http://127.0.0.1:8188"),
        api_base_url=os.getenv("API_BASE_URL", "http://localhost:8000"),
        worker_token=os.getenv("WORKER_TOKEN", "dev-worker-token-change-me"),
        worker_id=os.getenv("WORKER_ID", "colab-worker-01"),
        worker_name=os.getenv("WORKER_NAME", "Colab ComfyUI GPU"),
        gpu_info=os.getenv("GPU_INFO") or detect_gpu_info(),
    )
    worker.run_forever()


if __name__ == "__main__":
    main()
