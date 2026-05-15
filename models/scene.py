"""Pydantic models cho scene — đảm bảo kiểu dữ liệu nhất quán, tránh crash runtime."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class SceneModel(BaseModel):
    id: int = Field(..., ge=1)
    duration: int = Field(default=10, ge=3, le=60)
    description: str = Field(..., min_length=1)
    video_prompt: str = Field(default="")
    voice_text: str = Field(default="", description="Lời thoại/narration cho TTS")
    reference_image: Optional[str] = Field(default=None)
    purpose: str = Field(default="")
    emotion: str = Field(default="")

    @field_validator("description")
    @classmethod
    def description_not_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("description không được rỗng")
        return v

    @field_validator("video_prompt", "voice_text", "purpose", "emotion", mode="before")
    @classmethod
    def strip_str(cls, v) -> str:
        return (v or "").strip()

    def to_dict(self) -> dict:
        return self.model_dump()

    @classmethod
    def from_dict(cls, d: dict) -> "SceneModel":
        # Compat với plain dict từ script_parser cũ
        return cls(**{k: v for k, v in d.items() if k in cls.model_fields})


class ScriptModel(BaseModel):
    title: str = Field(default="Untitled")
    character_anchor: str = Field(default="")
    scenes: List[SceneModel] = Field(..., min_length=1)
    total_duration: int = Field(default=0)
    format: str = Field(default="simple")

    def model_post_init(self, __context) -> None:
        if not self.total_duration:
            object.__setattr__(self, "total_duration", sum(s.duration for s in self.scenes))

    @classmethod
    def from_scenes(
        cls,
        scenes: list,
        fmt: str = "simple",
        title: str = "Untitled",
        character_anchor: str = "",
    ) -> "ScriptModel":
        parsed = []
        for s in scenes:
            if isinstance(s, SceneModel):
                parsed.append(s)
            elif isinstance(s, dict):
                parsed.append(SceneModel.from_dict(s))
            else:
                raise TypeError(f"Không rõ kiểu scene: {type(s)}")
        return cls(
            title=title,
            character_anchor=character_anchor,
            scenes=parsed,
            format=fmt,
        )
