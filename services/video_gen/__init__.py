"""Video generation engine factory."""
from __future__ import annotations

import logging
from typing import Optional

from services.video_gen.base import BaseVideoEngine

logger = logging.getLogger("VideoFactory")


def get_video_engine(engine: str = "grok", **kwargs) -> Optional[BaseVideoEngine]:
    """
    Factory trả về video engine theo tên.

    engine:
        "grok"      — browser automation (mặc định, không cần API key)
        "replicate" — Replicate API (REPLICATE_API_TOKEN)
        "kling"     — Kling AI API (KLING_ACCESS_KEY + KLING_SECRET_KEY)
        "luma"      — Luma Dream Machine (LUMA_API_KEY)
        "comfyui"   — ComfyUI local server (cần ComfyUI chạy sẵn)

    Trả về None khi engine == "grok" (caller tự dùng GrokAgent).
    Trả về None khi thiếu API key hoặc thư viện.
    """
    if engine == "grok":
        return None  # Caller dùng GrokAgent trực tiếp

    if engine == "replicate":
        token = kwargs.get("api_token", "")
        if not token:
            logger.warning("Replicate: REPLICATE_API_TOKEN trống → fallback Grok")
            return None
        from services.video_gen.replicate_engine import ReplicateEngine
        e = ReplicateEngine(api_token=token, model=kwargs.get("model", "wan-i2v"))
        return e if e.is_available else None

    if engine == "kling":
        ak = kwargs.get("access_key", "")
        sk = kwargs.get("secret_key", "")
        if not ak or not sk:
            logger.warning("Kling: thiếu KLING_ACCESS_KEY hoặc KLING_SECRET_KEY → fallback Grok")
            return None
        from services.video_gen.kling_engine import KlingEngine
        e = KlingEngine(access_key=ak, secret_key=sk, model=kwargs.get("model", "kling-v1"))
        return e if e.is_available else None

    if engine == "luma":
        key = kwargs.get("api_key", "")
        if not key:
            logger.warning("Luma: LUMA_API_KEY trống → fallback Grok")
            return None
        from services.video_gen.luma_engine import LumaEngine
        e = LumaEngine(api_key=key)
        return e if e.is_available else None

    if engine == "comfyui":
        from services.video_gen.comfyui_engine import ComfyUIEngine
        e = ComfyUIEngine(
            comfyui_url=kwargs.get("url", "http://127.0.0.1:8188"),
            workflow_json=kwargs.get("workflow"),
        )
        return e if e.is_available else None

    logger.warning(f"Engine không rõ: '{engine}' → dùng Grok")
    return None
