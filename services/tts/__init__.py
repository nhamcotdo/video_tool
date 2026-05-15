"""TTS factory — trả về engine phù hợp theo config."""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("VideoFactory")


def get_tts_engine(engine: str = "edge", **kwargs):
    """
    Factory cho TTS engine.

    engine: "edge" (miễn phí, mặc định) | "elevenlabs" (có API key)
    kwargs:
        api_key   — ElevenLabs API key
        voice_id  — ElevenLabs voice ID
        voice     — edge-tts voice name (mặc định: vi-VN-HoaiMyNeural)
    """
    if engine == "elevenlabs":
        api_key = kwargs.get("api_key", "")
        if not api_key:
            logger.warning("ElevenLabs: API key trống → fallback sang edge-tts")
            engine = "edge"
        else:
            try:
                from services.tts.elevenlabs_tts import ElevenLabsTTS
                svc = ElevenLabsTTS(
                    api_key=api_key,
                    voice_id=kwargs.get("voice_id", ""),
                )
                if svc.is_available:
                    return svc
                logger.warning("ElevenLabs không khả dụng → fallback sang edge-tts")
            except Exception as e:
                logger.warning(f"ElevenLabs init lỗi: {e} → fallback sang edge-tts")

    # Default: edge-tts miễn phí
    try:
        from services.tts.edge_tts_service import EdgeTTSService
        svc = EdgeTTSService(voice=kwargs.get("voice", "vi-VN-HoaiMyNeural"))
        if svc.is_available:
            return svc
        logger.warning("edge-tts không khả dụng. pip install edge-tts")
    except Exception as e:
        logger.warning(f"edge-tts init lỗi: {e}")

    return None
