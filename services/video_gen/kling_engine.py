"""
Kling AI API engine (api.klingai.com).

Cài:  pip install requests PyJWT
Key:  config.py → KLING_ACCESS_KEY + KLING_SECRET_KEY
Docs: https://docs.qingque.cn/d/home/eZQm5D1RCBkJr8j4poeFwSmm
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

KLING_API_BASE = "https://api.klingai.com/v1"


class KlingEngine(BaseVideoEngine):

    def __init__(self, access_key: str, secret_key: str, model: str = "kling-v1"):
        self._access_key = access_key
        self._secret_key = secret_key
        self._model = model

    @property
    def name(self) -> str:
        return f"kling/{self._model}"

    @property
    def is_available(self) -> bool:
        if not self._access_key or not self._secret_key:
            return False
        try:
            import requests  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def supports_reference_image(self) -> bool:
        return True

    @property
    def max_duration(self) -> int:
        return 10

    def _jwt_token(self) -> str:
        try:
            import jwt
            return jwt.encode(
                {"iss": self._access_key, "exp": int(time.time()) + 1800, "nbf": int(time.time()) - 5},
                self._secret_key,
                algorithm="HS256",
            )
        except ImportError:
            logger.warning("PyJWT chưa cài (pip install PyJWT) — dùng access_key thô")
            return self._access_key

    @api_retry(max_attempts=2, min_wait=5, max_wait=60)
    async def generate(
        self,
        prompt: str,
        output_path: Path,
        reference_image: Optional[str] = None,
        duration: int = 10,
        **kwargs,
    ) -> Optional[Path]:
        import requests

        headers = {"Authorization": f"Bearer {self._jwt_token()}", "Content-Type": "application/json"}

        if reference_image and Path(reference_image).exists():
            with open(reference_image, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode()
            endpoint = f"{KLING_API_BASE}/videos/image2video"
            payload = {"model_name": self._model, "image": img_b64, "prompt": prompt,
                       "duration": str(min(duration, 10)), "mode": "std", "cfg_scale": 0.5}
        else:
            endpoint = f"{KLING_API_BASE}/videos/text2video"
            payload = {"model_name": self._model, "prompt": prompt,
                       "duration": str(min(duration, 10)), "mode": "std",
                       "cfg_scale": 0.5, "aspect_ratio": "9:16"}

        def _submit():
            r = requests.post(endpoint, headers=headers, json=payload, timeout=30)
            r.raise_for_status()
            return r.json()

        loop = asyncio.get_event_loop()
        try:
            resp = await loop.run_in_executor(None, _submit)
        except Exception as e:
            logger.error(f"  [Kling] Submit lỗi: {e}")
            raise

        task_id = resp.get("data", {}).get("task_id")
        if not task_id:
            logger.error(f"  [Kling] Không có task_id: {resp}")
            return None

        logger.info(f"  [Kling] Task: {task_id}")
        return await self._poll(task_id, headers, output_path)

    async def _poll(self, task_id: str, headers: dict, output_path: Path, timeout: int = 300) -> Optional[Path]:
        import requests
        poll_url = f"{KLING_API_BASE}/videos/text2video/{task_id}"
        deadline = time.time() + timeout

        while time.time() < deadline:
            await asyncio.sleep(10)
            try:
                def _check():
                    r = requests.get(poll_url, headers=headers, timeout=15)
                    r.raise_for_status()
                    return r.json()
                loop = asyncio.get_event_loop()
                data = await loop.run_in_executor(None, _check)
                status = data.get("data", {}).get("task_status", "")
                logger.info(f"  [Kling] Status: {status}")
                if status == "succeed":
                    videos = data.get("data", {}).get("task_result", {}).get("videos", [])
                    if videos:
                        url = videos[0].get("url", "")
                        if url:
                            return await self._download(url, output_path)
                elif status in ("failed", "error"):
                    logger.error(f"  [Kling] Task thất bại: {data}")
                    return None
            except Exception as e:
                logger.warning(f"  [Kling] Poll lỗi: {e}")

        logger.error(f"  [Kling] Timeout {timeout}s")
        return None

    async def _download(self, url: str, output_path: Path) -> Optional[Path]:
        def _dl():
            output_path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, str(output_path))
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, _dl)
            if output_path.exists() and output_path.stat().st_size > 5_000:
                logger.info(f"  [Kling] ✓ {output_path.name}")
                return output_path
        except Exception as e:
            logger.error(f"  [Kling] Download lỗi: {e}")
        return None
