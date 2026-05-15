"""Abstract base class cho video generation engines."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional


class BaseVideoEngine(ABC):
    """Interface chung — mọi API video engine đều implement."""

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        output_path: Path,
        reference_image: Optional[str] = None,
        duration: int = 10,
        **kwargs,
    ) -> Optional[Path]:
        """
        Tạo 1 video clip từ prompt (+ optional reference image).
        Trả về Path nếu thành công, None nếu thất bại.
        """
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Tên engine hiển thị trong log."""
        ...

    @property
    def is_available(self) -> bool:
        """True nếu thư viện đã cài và config hợp lệ."""
        return True

    @property
    def supports_reference_image(self) -> bool:
        """True nếu engine hỗ trợ image-to-video (character consistency)."""
        return False

    @property
    def max_duration(self) -> int:
        """Thời lượng clip tối đa tính bằng giây."""
        return 10
