"""Abstract base class cho TTS engines."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional


class BaseTTS(ABC):
    """Interface chung — mọi TTS engine đều implement."""

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        output_path: Path,
        voice_id: Optional[str] = None,
    ) -> Optional[Path]:
        """
        Chuyển text → file audio (mp3/wav).
        Trả về path nếu thành công, None nếu lỗi.
        """
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Tên engine hiển thị trong log."""
        ...

    @property
    def is_available(self) -> bool:
        """
        Kiểm tra engine có dùng được không:
        thư viện đã cài, API key hợp lệ, server đang chạy...
        """
        return True
