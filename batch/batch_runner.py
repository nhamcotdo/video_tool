"""
BatchRunner – sản xuất nhiều video tuần tự với 1 Grok session dùng chung.

Flow:
  GrokAgent.start() once
    → cho từng project:
        parse script → images_map → generate_clips (grok) → assemble
  GrokAgent.stop() once

Mọi project lỗi đều bị cô lập — pipeline tiếp tục với project tiếp theo.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import config
from orchestrator import _build_images_map, _find_resumable_run
from script_parser import auto_parse
from video.processor import VideoProcessor

_logger = logging.getLogger("BatchRunner")


class BatchRunner:
    """Run a list of projects with a single shared Grok browser session."""

    def __init__(
        self,
        projects: list,                         # list of BatchProjectModel or plain dict
        global_settings: dict,
        logger,                                 # GUILogger
        progress_cb: Optional[Callable] = None,             # (done, total, label)
        project_status_cb: Optional[Callable] = None,       # (project_id, status, data_dict)
        stop_event: Optional[threading.Event] = None,
    ):
        self.projects        = projects
        self.settings        = global_settings
        self.logger          = logger
        self.progress_cb     = progress_cb
        self.project_status_cb = project_status_cb
        self.stop_event      = stop_event or threading.Event()

    # ── Public ──────────────────────────────────────────────────────────────

    def run_in_thread(self) -> threading.Thread:
        """Spawn a daemon thread; returns immediately."""
        t = threading.Thread(target=self._run_sync, daemon=True)
        t.start()
        return t

    # ── Internals ────────────────────────────────────────────────────────────

    def _run_sync(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.run_all())
        except Exception as e:
            self.logger.error(f"Batch lỗi nghiêm trọng: {e}")
            _logger.exception("Batch critical error")
        finally:
            loop.close()

    async def run_all(self):
        """Main batch coroutine – one Grok session for all projects."""
        from agents.grok_agent import GrokAgent

        grok = GrokAgent(
            self.logger,
            profile_name=self.settings.get("grok_profile", "grok"),
            chrome_profile=self.settings.get("chrome_profile"),
            connect_existing=self.settings.get("connect_existing", False),
        )

        pending = [p for p in self.projects if self._status(p) not in ("done", "skipped")]
        total   = len(pending)

        if total == 0:
            self.logger.warning("Không có dự án nào cần xử lý (tất cả đã xong/bỏ qua)")
            return

        await grok.start()
        try:
            if not await grok.ensure_logged_in():
                self.logger.error("Không đăng nhập được Grok — hủy batch")
                return

            self.logger.success(f"Batch: {total} dự án sẵn sàng — bắt đầu!")

            done_count = 0
            for project in self.projects:
                if self.stop_event.is_set():
                    self.logger.warning("Đã dừng batch theo yêu cầu")
                    break

                if self._status(project) in ("done", "skipped"):
                    continue

                name = self._display_name(project)
                done_count += 1

                self._set_status(project, "running")
                self._notify(project)
                if self.progress_cb:
                    self.progress_cb(done_count - 1, total,
                                     f"Dự án {done_count}/{total}: {name}")

                t0 = time.time()
                try:
                    output = await self._run_project(grok, project)
                    self._set_status(project, "done")
                    self._set_field(project, "output_path", str(output) if output else "")
                    elapsed = round(time.time() - t0, 1)
                    self._set_field(project, "elapsed_sec", elapsed)
                    self.logger.success(f"  ✓ XONG: {name}  ({elapsed}s)")

                except Exception as e:
                    self._set_status(project, "failed")
                    self._set_field(project, "error", str(e)[:300])
                    elapsed = round(time.time() - t0, 1)
                    self._set_field(project, "elapsed_sec", elapsed)
                    self.logger.error(f"  ✗ THẤT BẠI: {name} — {e}")
                    _logger.exception(f"Project failed: {name}")

                self._notify(project)
                if self.progress_cb:
                    self.progress_cb(done_count, total,
                                     f"Dự án {done_count}/{total}: {self._status(project)}")

        finally:
            await grok.stop()

        done   = sum(1 for p in self.projects if self._status(p) == "done")
        failed = sum(1 for p in self.projects if self._status(p) == "failed")
        self.logger.success(f"═══ Batch hoàn tất: {done} thành công, {failed} thất bại ═══")

        # ── Ghép tất cả output videos thành 1 mega video (nếu có ≥2 project xong) ──
        done_paths = [
            Path(self._field(p, "output_path", ""))
            for p in self.projects
            if self._status(p) == "done" and self._field(p, "output_path", "")
        ]
        done_paths = [p for p in done_paths if p.exists() and p.stat().st_size > 5_000]
        if len(done_paths) >= 2:
            self.logger.step(f"Ghep {len(done_paths)} videos thanh 1 mega video...")
            processor = VideoProcessor(self.logger)
            base_out  = Path(self.settings.get("output_dir", "") or str(config.OUTPUT_DIR))
            mega_file = base_out / f"mega_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
            # Không thêm nhạc mới (mỗi project video đã có nhạc)
            mega = processor.assemble(done_paths, mega_file, music_path=None)
            if mega:
                self.logger.success(f"✓ Mega video: {mega.name} ({mega.stat().st_size // 1_048_576}MB)")
                if self.progress_cb:
                    self.progress_cb(done, done, f"Mega video: {mega.name}")
            else:
                self.logger.warning("Khong ghep duoc mega video")

    # ── Per-project logic ─────────────────────────────────────────────────────

    async def _run_project(self, grok, project) -> Optional[Path]:
        """Execute one project using the shared grok browser."""
        # ── Kịch bản ─────────────────────────────────────────────────────
        script_file = self._field(project, "script_file", "")
        if script_file and Path(script_file).exists():
            script_text = Path(script_file).read_text(encoding="utf-8")
        else:
            script_text = self._field(project, "script_text", "")

        if not script_text.strip():
            raise ValueError("Kịch bản trống")

        # ── Resolve settings (project > global) ──────────────────────────
        char_img   = self._field(project, "char_img", "") or self.settings.get("char_img", "")
        char_desc  = self._field(project, "char_desc", "") or self.settings.get("char_desc", "")
        film_style = self._field(project, "film_style", "") or self.settings.get("film_style", "TikTok/Reels")
        scene_dur  = int(self._field(project, "scene_dur", 0) or self.settings.get("scene_dur", 10))
        music      = self._field(project, "music", "") or self.settings.get("music", "")
        output_dir = self._field(project, "output_dir", "") or self.settings.get("output_dir", "")

        # ── Parse cảnh ───────────────────────────────────────────────────
        scenes, fmt = auto_parse(script_text, default_duration=scene_dur)
        if not scenes:
            raise ValueError("Không parse được cảnh nào từ kịch bản")
        self.logger.info(f"  {len(scenes)} cảnh [{fmt}] | style: {film_style}")

        # ── Images map ───────────────────────────────────────────────────
        images_map = _build_images_map(char_img or None, scenes)

        # ── Output dirs ──────────────────────────────────────────────────
        raw_name = self._display_name(project)
        safe_name = re.sub(r"[^\w\s-]", "", raw_name).replace(" ", "_")[:30] or "batch"
        base_out  = Path(output_dir) if output_dir else config.OUTPUT_DIR
        proj_dir  = base_out / safe_name

        resume = _find_resumable_run(proj_dir, len(scenes))
        if resume:
            run_dir, clip_dir = resume
            self.logger.info(f"  Resume từ: {run_dir.name}")
        else:
            run_id  = datetime.now().strftime("%Y%m%d_%H%M%S")
            run_dir = proj_dir / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            clip_dir = run_dir / "clips"
            clip_dir.mkdir(exist_ok=True)

        # ── Generate clips (shared Grok) ──────────────────────────────────
        self.logger.step(f"  Grok: tạo {len(scenes)} clips...")
        clip_paths = await grok.generate_clips(
            scenes=scenes,
            character_image_path=char_img or None,
            output_dir=clip_dir,
            character_desc=char_desc,
            film_style=film_style,
            character_images_map=images_map,
        )

        if not clip_paths:
            raise ValueError("Không tạo được clip nào")
        self.logger.info(f"  Đã tải {len(clip_paths)}/{len(scenes)} clips")

        # ── TTS voice-over (nếu cảnh có voice_text) ──────────────────────
        voice_paths: dict[int, Path] = {}
        has_voice_text = any(
            (s.get("voice_text") if isinstance(s, dict) else getattr(s, "voice_text", ""))
            for s in scenes
        )
        if has_voice_text:
            tts_voice_key = self.settings.get("tts_voice", "female")
            _VI_VOICES = {"female": "vi-VN-HoaiMyNeural", "male": "vi-VN-NamMinhNeural"}
            voice_name = _VI_VOICES.get(tts_voice_key, "vi-VN-HoaiMyNeural")
            try:
                from services.tts import get_tts_engine
                tts = get_tts_engine("edge", voice=voice_name)
                if tts:
                    self.logger.step(f"  TTS [{voice_name}]: tạo voice-over...")
                    voice_dir = run_dir / "voices"
                    if hasattr(tts, "synthesize_batch"):
                        voice_paths = await tts.synthesize_batch(scenes, voice_dir)
                    self.logger.info(f"  TTS: {len(voice_paths)}/{len(scenes)} cảnh có audio")
            except Exception as e:
                self.logger.warning(f"  TTS lỗi (bỏ qua): {e}")

        # ── Assemble clips → 1 project video ─────────────────────────────
        processor = VideoProcessor(self.logger)
        music_p   = (
            Path(music) if music and Path(music).exists()
            else processor.pick_random_music()
        )
        out_file = run_dir / f"{safe_name}.mp4"
        self.logger.step(f"  Ghép {len(clip_paths)} clips → {out_file.name}...")
        result   = processor.assemble(clip_paths, out_file, music_path=music_p,
                                      voice_paths=voice_paths if voice_paths else None)
        if result:
            self.logger.success(f"  ✓ Video: {result.name} ({result.stat().st_size // 1024}KB)")
        else:
            self.logger.warning("  Ghép video thất bại")
        return result

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _field(project, key: str, default=""):
        """Works for both Pydantic models and plain dicts."""
        if isinstance(project, dict):
            return project.get(key, default)
        return getattr(project, key, default)

    def _status(self, project) -> str:
        return self._field(project, "status", "pending")

    def _display_name(self, project) -> str:
        name = self._field(project, "name", "")
        if name:
            return name
        sf = self._field(project, "script_file", "")
        if sf:
            return Path(sf).stem
        st = self._field(project, "script_text", "")
        lines = [ln.strip() for ln in st.splitlines() if ln.strip()]
        return lines[0][:40] if lines else f"Dự án {self._field(project, 'id', '?')}"

    def _set_status(self, project, status: str):
        if isinstance(project, dict):
            project["status"] = status
        else:
            project.status = status

    def _set_field(self, project, key: str, value):
        if isinstance(project, dict):
            project[key] = value
        else:
            try:
                setattr(project, key, value)
            except Exception:
                pass

    def _notify(self, project):
        if self.project_status_cb:
            pid    = self._field(project, "id", 0)
            status = self._status(project)
            data   = {
                "status":      status,
                "output_path": self._field(project, "output_path", ""),
                "error":       self._field(project, "error", ""),
                "elapsed_sec": self._field(project, "elapsed_sec", 0.0),
            }
            self.project_status_cb(pid, status, data)
