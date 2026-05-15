"""
edge-tts: Microsoft Edge TTS — miễn phí, không cần API key.
Hỗ trợ tiếng Việt: HoaiMyNeural (nữ) / NamMinhNeural (nam).

Cài: pip install edge-tts
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from services.tts.base import BaseTTS

logger = logging.getLogger("VideoFactory")

VI_VOICES = {
    "female": "vi-VN-HoaiMyNeural",
    "male":   "vi-VN-NamMinhNeural",
}
DEFAULT_VOICE = VI_VOICES["female"]


class EdgeTTSService(BaseTTS):

    def __init__(
        self,
        voice: str = DEFAULT_VOICE,
        rate: str = "+0%",
        volume: str = "+0%",
    ):
        self.voice = voice
        self.rate = rate
        self.volume = volume

    @property
    def name(self) -> str:
        return f"edge-tts/{self.voice}"

    @property
    def is_available(self) -> bool:
        try:
            import edge_tts  # noqa: F401
            return True
        except ImportError:
            return False

    async def synthesize(
        self,
        text: str,
        output_path: Path,
        voice_id: Optional[str] = None,
    ) -> Optional[Path]:
        if not text or not text.strip():
            return None
        try:
            import edge_tts
        except ImportError:
            logger.error("edge-tts chưa cài. Chạy: pip install edge-tts")
            return None

        voice = voice_id or self.voice
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            communicate = edge_tts.Communicate(text.strip(), voice, rate=self.rate)
            await communicate.save(str(output_path))
            if output_path.exists() and output_path.stat().st_size > 100:
                size_kb = output_path.stat().st_size // 1024
                logger.info(f"TTS [{self.name}] ✓ {output_path.name} ({size_kb}KB)")
                return output_path
            logger.warning(f"TTS [{self.name}] file trống: {output_path.name}")
        except Exception as e:
            logger.error(f"TTS [{self.name}] lỗi: {e}")
        return None

    async def synthesize_batch(
        self,
        scenes: list,
        output_dir: Path,
    ) -> dict[int, Path]:
        """
        Tạo TTS cho nhiều cảnh đồng thời (asyncio.gather).
        Trả về {scene_id: audio_path}.

        scenes: list[SceneModel] hoặc list[dict]
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        results: dict[int, Path] = {}

        async def _one(scene):
            # Hỗ trợ cả Pydantic model lẫn plain dict
            if hasattr(scene, "voice_text"):
                text = scene.voice_text
                sid  = scene.id
            else:
                text = scene.get("voice_text") or scene.get("script_vi", "")
                sid  = scene.get("id", 0)

            if not text:
                return
            out  = output_dir / f"voice_{sid:03d}.mp3"
            path = await self.synthesize(text, out)
            if path:
                results[sid] = path

        await asyncio.gather(*[_one(s) for s in scenes])
        logger.info(f"TTS batch: {len(results)}/{len(scenes)} cảnh có audio")
        return results
