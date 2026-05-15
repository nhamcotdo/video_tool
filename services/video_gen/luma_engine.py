"""
Luma AI Dream Machine engine.

Cài:  pip install lumaai
Key:  config.py → LUMA_API_KEY
Docs: https://docs.lumalabs.ai
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time
import urllib.request
from pathlib import Path
from typing import Optional

from services.video_gen.base import BaseVideoEngine
from utils.retry import api_retry

logger = logging.getLogger("VideoFactory")


class LumaEngine(BaseVideoEngine):

    def __init__(self, api_key: str):
        self._api_key = api_key
        self._client  = None

    def _get_client(self):
        if self._client is None:
            try:
                from lumaai import LumaAI
                self._client = LumaAI(auth_token=self._api_key)
            except ImportError:
                raise RuntimeError("lumaai chưa cài. Chạy: pip install lumaai")
        return self._client

    @property
    def name(self) -> str:
        return "luma/dream-machine"

    @property
    def is_available(self) -> bool:
        if not self._api_key:
            return False
        try:
            from lumaai import LumaAI  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def supports_reference_image(self) -> bool:
        return True

    @property
    def max_duration(self) -> int:
        return 9

    @api_retry(max_attempts=2, min_wait=5, max_wait=60)
    async def generate(
        self,
        prompt: str,
        output_path: Path,
        reference_image: Optional[str] = None,
        duration: int = 9,
        **kwargs,
    ) -> Optional[Path]:
        loop = asyncio.get_event_loop()

        def _create():
            client = self._get_client()
            params: dict = {"prompt": prompt, "aspect_ratio": "9:16", "loop": False}

            if reference_image and Path(reference_image).exists():
                with open(reference_image, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode()
                ext  = Path(reference_image).suffix.lower().lstrip(".")
                mime = f"image/{ext}" if ext in ("jpg","jpeg","png","webp") else "image/jpeg"
                params["keyframes"] = {
                    "frame0": {"type": "image", "url": f"data:{mime};base64,{b64}"}
                }

            return client.generations.create(**params).id

        try:
            gen_id = await loop.run_in_executor(None, _create)
        except Exception as e:
            logger.error(f"  [Luma] Create lỗi: {e}")
            raise

        logger.info(f"  [Luma] Generation: {gen_id}")
        return await self._poll(gen_id, output_path)

    async def _poll(self, gen_id: str, output_path: Path, timeout: int = 300) -> Optional[Path]:
        loop = asyncio.get_event_loop()
        deadline = time.time() + timeout

        while time.time() < deadline:
            await asyncio.sleep(8)
            def _check():
                return self._get_client().generations.get(gen_id)
            try:
                gen = await loop.run_in_executor(None, _check)
                state = gen.state
                logger.info(f"  [Luma] State: {state}")
                if state == "completed":
                    url = gen.assets.video if gen.assets else None
                    if url:
                        return await self._download(url, output_path)
                    logger.error("  [Luma] Completed nhưng không có video URL")
                    return None
                elif state == "failed":
                    logger.error(f"  [Luma] Thất bại: {gen.failure_reason}")
                    return None
            except Exception as e:
                logger.warning(f"  [Luma] Poll lỗi: {e}")

        logger.error("  [Luma] Timeout")
        return None

    async def _download(self, url: str, output_path: Path) -> Optional[Path]:
        def _dl():
            output_path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, str(output_path))
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, _dl)
            if output_path.exists() and output_path.stat().st_size > 5_000:
                logger.info(f"  [Luma] ✓ {output_path.name}")
                return output_path
        except Exception as e:
            logger.error(f"  [Luma] Download lỗi: {e}")
        return None
