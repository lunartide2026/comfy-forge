import hashlib
import io
import os
import random
import textwrap
import time
from typing import Any

from PIL import Image, ImageDraw

from workers.base_worker import BaseWorker


class MockImageWorker(BaseWorker):
    """Generates deterministic abstract PNG cards from seed + prompt for local/CI demos without GPU."""

    def __init__(self, delay_seconds: float = 2.0, **kwargs: Any) -> None:
        super().__init__(worker_type="mock", **kwargs)
        self.delay_seconds = delay_seconds

    def execute_job(self, job: dict[str, Any]) -> tuple[bytes, int, int, int, dict[str, Any]]:
        params = job["params"]
        prompt = str(params.get("prompt", ""))
        model = str(params.get("model", "sdxl_base_1.0"))
        width = int(params.get("width", 768))
        height = int(params.get("height", 768))
        seed = int(params.get("seed", 42))
        steps = int(params.get("steps", 20))

        # Simulate GPU inference latency
        time.sleep(self.delay_seconds)

        # Deterministic RNG seeded by (seed, prompt) so reproducing a job yields the exact same visual
        digest = hashlib.sha256(f"{seed}:{prompt}:{model}".encode("utf-8")).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))

        c1 = (rng.randint(20, 90), rng.randint(30, 120), rng.randint(80, 180))
        c2 = (rng.randint(100, 220), rng.randint(60, 170), rng.randint(120, 240))

        img = Image.new("RGB", (width, height), c1)
        draw = ImageDraw.Draw(img, "RGBA")

        # Vertical gradient
        for y in range(height):
            ratio = y / max(height - 1, 1)
            r = int(c1[0] * (1 - ratio) + c2[0] * ratio)
            g = int(c1[1] * (1 - ratio) + c2[1] * ratio)
            b = int(c1[2] * (1 - ratio) + c2[2] * ratio)
            draw.line([(0, y), (width, y)], fill=(r, g, b))

        # Deterministic geometric art
        for _ in range(14):
            cx = rng.randint(0, width)
            cy = rng.randint(0, height)
            rad = rng.randint(width // 14, width // 4)
            color = (rng.randint(120, 255), rng.randint(120, 255), rng.randint(150, 255), rng.randint(35, 95))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=color)

        # Info overlay bar at bottom
        bar_h = min(190, height // 3)
        draw.rectangle([0, height - bar_h, width, height], fill=(12, 16, 28, 205))
        wrapped = "\n".join(textwrap.wrap(prompt, width=max(28, width // 14))[:4])
        info_text = (
            f"ComfyForge Mock Render  |  Worker: {self.worker_id}\n"
            f"Model: {model}  |  Seed: {seed}  |  Steps: {steps}  |  {width}x{height}\n"
            f"Prompt: {wrapped}"
        )
        draw.multiline_text((20, height - bar_h + 16), info_text, fill=(235, 242, 255), spacing=6)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return (
            buf.getvalue(),
            width,
            height,
            seed,
            {"renderer": "mock_pillow", "workflow": f"{job['workflow_name']}:{job['workflow_version']}"},
        )


def main() -> None:
    worker = MockImageWorker(
        api_base_url=os.getenv("API_BASE_URL", "http://localhost:8000"),
        worker_token=os.getenv("WORKER_TOKEN", "dev-worker-token-change-me"),
        worker_id=os.getenv("WORKER_ID", "mock-worker-01"),
        worker_name=os.getenv("WORKER_NAME", "Local Mock GPU"),
        gpu_info=os.getenv("GPU_INFO", "Mock Virtual GPU (Pillow)"),
        delay_seconds=float(os.getenv("MOCK_DELAY_SECONDS", "2.0")),
    )
    worker.run_forever()


if __name__ == "__main__":
    main()
