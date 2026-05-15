"""
ElevenLabs TTS — voice cloning chất lượng cao, đa ngôn ngữ.

Cài:  pip install elevenlabs
Key:  config.py → ELEVENLABS_API_KEY
Docs: https://elevenlabs.io/docs
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from services.tts.base import BaseTTS
from utils.retry import api_retry

logger = logging.getLogger("VideoFactory")

# Giọng mặc định hỗ trợ tiếng Việt tốt (multilingual v2)
DEFAULT_VOICE_ID = "ThT5KcBeYPX3keUQqHPh"  # Nicole — đa ngôn ngữ


class ElevenLabsTTS(BaseTTS):

    def __init__(self, api_key: str, voice_id: str = DEFAULT_VOICE_ID):
        self._api_key  = api_key
        self._voice_id = voice_id or DEFAULT_VOICE_ID
        self._client   = None

    def _get_client(self):
        if self._client is None:
            try:
                from elevenlabs.client import ElevenLabs
                self._client = ElevenLabs(api_key=self._api_key)
            except ImportError:
                raise RuntimeError("elevenlabs chưa cài. Chạy: pip install elevenlabs")
        return self._client

    @property
    def name(self) -> str:
        return f"elevenlabs/{self._voice_id[:8]}"

    @property
    def is_available(self) -> bool:
        if not self._api_key:
            return False
        try:
            from elevenlabs.client import ElevenLabs  # noqa: F401
            return True
        except ImportError:
            return False

    @api_retry(max_attempts=3, min_wait=3, max_wait=30)
    async def synthesize(
        self,
        text: str,
        output_path: Path,
        voice_id: Optional[str] = None,
    ) -> Optional[Path]:
        if not text or not text.strip():
            return None

        voice = voice_id or self._voice_id

        def _sync_generate():
            client = self._get_client()
            audio_iter = client.text_to_speech.convert(
                voice_id=voice,
                text=text.strip(),
                model_id="eleven_multilingual_v2",
                output_format="mp3_44100_128",
            )
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(output_path), "wb") as f:
                for chunk in audio_iter:
                    if chunk:
                        f.write(chunk)

        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, _sync_generate)
            if output_path.exists() and output_path.stat().st_size > 100:
                logger.info(f"TTS [{self.name}] ✓ {output_path.name}")
                return output_path
        except Exception as e:
            logger.error(f"TTS [{self.name}] lỗi: {e}")
            raise  # tenacity retry
        return None
