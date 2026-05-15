"""
Replicate API engine — chạy Wan, Kling, SVD, Luma... trên cloud.

Cài:  pip install replicate
Key:  config.py → REPLICATE_API_TOKEN
Docs: https://replicate.com/docs
"""
from __future__ import annotations

import asyncio
import logging
import urllib.request
from pathlib import Path
from typing import Optional

from services.video_gen.base import BaseVideoEngine
from utils.retry import api_retry

logger = logging.getLogger("VideoFactory")

# Model IDs — cập nhật khi Replicate ra version mới
REPLICATE_MODELS: dict[str, str] = {
    "wan-t2v":  "wavespeedai/wan-2.1-t2v-480p",
    "wan-i2v":  "wavespeedai/wan-2.1-i2v-480p",   # Image-to-Video ← tốt nhất cho character consistency
    "kling-i2v":"klingai/kling-1.6-standard-i2v",
    "svd":      "stability-ai/stable-video-diffusion",
    "luma":     "luma/dream-machine",
}


class ReplicateEngine(BaseVideoEngine):

    def __init__(self, api_token: str, model: str = "wan-i2v"):
        self._token    = api_token
        self._model_key = model
        self._model_id  = REPLICATE_MODELS.get(model, model)

    @property
    def name(self) -> str:
        return f"replicate/{self._model_key}"

    @property
    def is_available(self) -> bool:
        if not self._token:
            return False
        try:
            import replicate  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def supports_reference_image(self) -> bool:
        return "i2v" in self._model_key

    @property
    def max_duration(self) -> int:
        return 10

    @api_retry(max_attempts=2, min_wait=5, max_wait=60)
    async def generate(
        self,
        prompt: str,
        output_path: Path,
        reference_image: Optional[str] = None,
        duration: int = 10,
        **kwargs,
    ) -> Optional[Path]:
        try:
            import replicate
            import os
        except ImportError:
            logger.error("replicate chưa cài. Chạy: pip install replicate")
            return None

        os.environ["REPLICATE_API_TOKEN"] = self._token

        inp: dict = {"prompt": prompt}
        if self._model_key.startswith("wan"):
            inp["num_frames"] = min(duration * 8, 81)

        if reference_image and Path(reference_image).exists() and self.supports_reference_image:
            inp["image"] = open(reference_image, "rb")
            logger.info(f"  [{self.name}] ref image: {Path(reference_image).name}")

        logger.info(f"  [{self.name}] Submit (model: {self._model_id})...")

        def _run():
            return replicate.run(self._model_id, input=inp)

        loop = asyncio.get_event_loop()
        try:
            output = await loop.run_in_executor(None, _run)
        except Exception as e:
            logger.error(f"  [{self.name}] Lỗi: {e}")
            raise

        url = output[0] if isinstance(output, (list, tuple)) else str(output)
        if not url:
            logger.error(f"  [{self.name}] Không có output URL")
            return None

        return await self._download(url, output_path)

    async def _download(self, url: str, output_path: Path) -> Optional[Path]:
        def _dl():
            output_path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, str(output_path))

        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, _dl)
            if output_path.exists() and output_path.stat().st_size > 5_000:
                logger.info(f"  [{self.name}] ✓ {output_path.name}")
                return output_path
        except Exception as e:
            logger.error(f"  [{self.name}] Download lỗi: {e}")
        return None
