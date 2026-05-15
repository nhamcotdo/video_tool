"""Pydantic models for batch video production."""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Literal, Optional

try:
    from pydantic import BaseModel, Field
    _HAS_PYDANTIC = True
except ImportError:
    _HAS_PYDANTIC = False


if _HAS_PYDANTIC:

    class BatchProjectModel(BaseModel):
        id: int = 0
        name: str = ""
        script_file: str = ""   # path to .txt/.md file  (priority 1)
        script_text: str = ""   # inline kịch bản        (priority 2)
        # Per-project overrides (empty = inherit from global)
        char_img: str = ""
        char_desc: str = ""
        film_style: str = ""
        scene_dur: int = 0      # 0 = inherit
        music: str = ""
        output_dir: str = ""
        # Runtime state
        status: Literal["pending", "running", "done", "failed", "skipped"] = "pending"
        error: str = ""
        output_path: str = ""
        elapsed_sec: float = 0.0

        def effective_script(self) -> str:
            if self.script_file and Path(self.script_file).exists():
                return Path(self.script_file).read_text(encoding="utf-8")
            return self.script_text

        def display_name(self) -> str:
            if self.name:
                return self.name
            if self.script_file:
                return Path(self.script_file).stem
            lines = [ln.strip() for ln in self.script_text.splitlines() if ln.strip()]
            return lines[0][:40] if lines else f"Dự án {self.id}"

    class BatchConfigModel(BaseModel):
        projects: List[BatchProjectModel] = Field(default_factory=list)
        global_char_img: str = ""
        global_char_desc: str = ""
        global_film_style: str = "TikTok/Reels"
        global_scene_dur: int = 10
        global_music: str = ""
        global_output_dir: str = ""
        grok_profile: str = "grok"
        connect_existing: bool = False

        @classmethod
        def from_json(cls, path: Path) -> "BatchConfigModel":
            return cls.model_validate_json(path.read_text(encoding="utf-8"))

        def to_json(self, path: Path):
            path.write_text(
                self.model_dump_json(indent=2, exclude_none=True),
                encoding="utf-8",
            )

else:
    # Fallback without pydantic — plain dataclass-style

    class BatchProjectModel:  # type: ignore[no-redef]
        __slots__ = (
            "id", "name", "script_file", "script_text",
            "char_img", "char_desc", "film_style", "scene_dur", "music", "output_dir",
            "status", "error", "output_path", "elapsed_sec",
        )

        def __init__(self, **kwargs):
            self.id           = kwargs.get("id", 0)
            self.name         = kwargs.get("name", "")
            self.script_file  = kwargs.get("script_file", "")
            self.script_text  = kwargs.get("script_text", "")
            self.char_img     = kwargs.get("char_img", "")
            self.char_desc    = kwargs.get("char_desc", "")
            self.film_style   = kwargs.get("film_style", "")
            self.scene_dur    = kwargs.get("scene_dur", 0)
            self.music        = kwargs.get("music", "")
            self.output_dir   = kwargs.get("output_dir", "")
            self.status       = kwargs.get("status", "pending")
            self.error        = kwargs.get("error", "")
            self.output_path  = kwargs.get("output_path", "")
            self.elapsed_sec  = kwargs.get("elapsed_sec", 0.0)

        def effective_script(self) -> str:
            if self.script_file and Path(self.script_file).exists():
                return Path(self.script_file).read_text(encoding="utf-8")
            return self.script_text

        def display_name(self) -> str:
            if self.name:
                return self.name
            if self.script_file:
                return Path(self.script_file).stem
            lines = [ln.strip() for ln in self.script_text.splitlines() if ln.strip()]
            return lines[0][:40] if lines else f"Dự án {self.id}"

        def dict(self) -> dict:
            return {s: getattr(self, s) for s in self.__slots__}

    class BatchConfigModel:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            self.projects          = kwargs.get("projects", [])
            self.global_char_img   = kwargs.get("global_char_img", "")
            self.global_char_desc  = kwargs.get("global_char_desc", "")
            self.global_film_style = kwargs.get("global_film_style", "TikTok/Reels")
            self.global_scene_dur  = kwargs.get("global_scene_dur", 10)
            self.global_music      = kwargs.get("global_music", "")
            self.global_output_dir = kwargs.get("global_output_dir", "")
            self.grok_profile      = kwargs.get("grok_profile", "grok")
            self.connect_existing  = kwargs.get("connect_existing", False)

        @classmethod
        def from_json(cls, path: Path) -> "BatchConfigModel":
            data = json.loads(path.read_text(encoding="utf-8"))
            projects = [
                BatchProjectModel(**p) for p in data.pop("projects", [])
            ]
            obj = cls(**data)
            obj.projects = projects
            return obj

        def to_json(self, path: Path):
            data = {
                "global_char_img":   self.global_char_img,
                "global_char_desc":  self.global_char_desc,
                "global_film_style": self.global_film_style,
                "global_scene_dur":  self.global_scene_dur,
                "global_music":      self.global_music,
                "global_output_dir": self.global_output_dir,
                "grok_profile":      self.grok_profile,
                "connect_existing":  self.connect_existing,
                "projects": [p.dict() for p in self.projects],
            }
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
