"""
Video processor — MoviePy 2.x.

Tính năng:
  - Ghép video clips + fade in/out
  - Mix TTS voice-over vào từng clip
  - Thêm nhạc nền (auto-loop, tự điều chỉnh volume)
  - Render subtitle SRT thành overlay text
  - Fallback: ghép ảnh thành slideshow
"""
from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Optional

logger = logging.getLogger("VideoFactory")


class VideoProcessor:

    def __init__(self, log_queue=None):
        # Hỗ trợ cả GUILogger lẫn standard logger
        self._queue = log_queue

    # ── Public API ────────────────────────────────────────────────────────

    def assemble(
        self,
        clip_paths: list[Path],
        output_path: Path,
        music_path: Optional[Path] = None,
        music_volume: float = 0.15,
        fade_duration: float = 0.5,
        voice_paths: Optional[dict[int, Path]] = None,  # {scene_idx: mp3_path}
        subtitle_srt: Optional[str] = None,             # SRT text (không phải file path)
    ) -> Optional[Path]:
        """
        Ghép clips thành video hoàn chỉnh.

        voice_paths  : dict {1-based scene index: path tới file TTS audio}
        subtitle_srt : nội dung SRT để burn vào video (optional)
        """
        if not clip_paths:
            self._log("error", "Không có clip nào để ghép")
            return None

        self._log("step", f"Đang ghép {len(clip_paths)} clip...")

        video_exts = {".mp4", ".mov", ".avi", ".webm", ".mkv"}
        image_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

        video_files = [p for p in clip_paths if p.suffix.lower() in video_exts]
        image_files = [p for p in clip_paths if p.suffix.lower() in image_exts]

        if video_files:
            return self._assemble_videos(
                clip_paths, output_path, music_path, music_volume,
                fade_duration, voice_paths, subtitle_srt,
            )
        if image_files:
            return self._assemble_images(image_files, output_path, music_path, music_volume)

        self._log("error", "Không nhận diện được định dạng clip")
        return None

    # ── Videos ───────────────────────────────────────────────────────────

    def _assemble_videos(
        self,
        clip_paths: list[Path],
        output_path: Path,
        music_path: Optional[Path],
        music_volume: float,
        fade_duration: float,
        voice_paths: Optional[dict[int, Path]],
        subtitle_srt: Optional[str],
    ) -> Optional[Path]:
        try:
            from moviepy import (
                VideoFileClip, ImageClip, concatenate_videoclips,
                AudioFileClip, CompositeAudioClip,
            )
            from moviepy import vfx, afx
        except ImportError:
            self._log("error", "MoviePy chưa cài. Chạy: pip install moviepy")
            return None

        target_size = None  # auto-detect from first clip
        clips = []
        image_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
        video_exts = {".mp4", ".mov", ".avi", ".webm", ".mkv"}

        for idx, p in enumerate(clip_paths, 1):
            try:
                suffix = p.suffix.lower()
                if suffix in image_exts:
                    clip = ImageClip(str(p), duration=10.0)
                elif suffix in video_exts:
                    clip = VideoFileClip(str(p))
                else:
                    self._log("warning", f"  Bỏ qua {p.name}: định dạng không hỗ trợ")
                    continue

                if target_size is None:
                    target_size = clip.size  # native size of first clip
                w, h = clip.size
                if (w, h) != target_size:
                    clip = clip.resized(target_size)

                # Mix TTS voice-over nếu có
                if voice_paths and idx in voice_paths:
                    voice_p = voice_paths[idx]
                    if voice_p.exists():
                        try:
                            voice_clip = AudioFileClip(str(voice_p))
                            # Trim voice nếu dài hơn clip; pad video nếu voice dài hơn
                            if voice_clip.duration > clip.duration:
                                voice_clip = voice_clip.subclipped(0, clip.duration)
                            if clip.audio:
                                clip = clip.with_audio(
                                    CompositeAudioClip([clip.audio, voice_clip])
                                )
                            else:
                                clip = clip.with_audio(voice_clip)
                            self._log("info", f"  Mix voice canh {idx}: {voice_p.name}")
                        except Exception as e:
                            self._log("warning", f"  Không mix được voice canh {idx}: {e}")

                clip = clip.with_effects([
                    vfx.FadeIn(fade_duration),
                    vfx.FadeOut(fade_duration),
                ])
                clips.append(clip)
                self._log("info", f"  Load {p.name} ({clip.duration:.1f}s)")
            except Exception as e:
                self._log("warning", f"  Bỏ qua {p.name}: {e}")

        if not clips:
            self._log("error", "Không load được clip nào")
            return None

        final = concatenate_videoclips(clips, method="compose")

        # Nhạc nền
        if music_path and music_path.exists():
            try:
                bg = AudioFileClip(str(music_path)).with_multiply_volume(music_volume)
                if bg.duration < final.duration:
                    bg = bg.with_effects([afx.AudioLoop(duration=final.duration)])
                else:
                    bg = bg.subclipped(0, final.duration)
                if final.audio:
                    final = final.with_audio(CompositeAudioClip([final.audio, bg]))
                else:
                    final = final.with_audio(bg)
                self._log("info", "  Đã thêm nhạc nền")
            except Exception as e:
                self._log("warning", f"  Không thêm được nhạc: {e}")

        # Subtitle burn-in (SRT text)
        if subtitle_srt:
            try:
                final = self._burn_subtitles(final, subtitle_srt)
            except Exception as e:
                self._log("warning", f"  Subtitle lỗi (bỏ qua): {e}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._log("step", f"Xuất video: {output_path.name}...")

        try:
            final.write_videofile(
                str(output_path),
                fps=30,
                codec="libx264",
                audio_codec="aac",
                threads=4,
                logger=None,
            )
        except Exception as e:
            self._log("error", f"write_videofile lỗi: {e}")
            import traceback
            logger.debug(traceback.format_exc())
            return None
        finally:
            for c in clips:
                try:
                    c.close()
                except Exception:
                    pass
            try:
                final.close()
            except Exception:
                pass

        if output_path.exists():
            size_mb = output_path.stat().st_size / 1024 / 1024
            self._log("success", f"Video: {output_path.name} ({size_mb:.1f} MB)")
            return output_path
        return None

    # ── Images (slideshow fallback) ───────────────────────────────────────

    def _assemble_images(
        self,
        image_paths: list[Path],
        output_path: Path,
        music_path: Optional[Path],
        music_volume: float,
        duration_per_image: float = 10.0,
    ) -> Optional[Path]:
        try:
            from moviepy import ImageClip, concatenate_videoclips, AudioFileClip
            from moviepy import vfx, afx
        except ImportError:
            self._log("error", "MoviePy chưa cài")
            return None

        target_size = self._resolution()
        clips = []

        for p in image_paths:
            try:
                clip = (
                    ImageClip(str(p), duration=duration_per_image)
                    .resized(target_size)
                    .with_effects([vfx.FadeIn(0.5), vfx.FadeOut(0.5)])
                )
                clips.append(clip)
                self._log("info", f"  Load ảnh {p.name}")
            except Exception as e:
                self._log("warning", f"  Bỏ qua ảnh {p.name}: {e}")

        if not clips:
            self._log("error", "Không load được ảnh nào")
            return None

        final = concatenate_videoclips(clips, method="compose")

        if music_path and music_path.exists():
            try:
                bg = AudioFileClip(str(music_path)).with_multiply_volume(music_volume)
                if bg.duration < final.duration:
                    bg = bg.with_effects([afx.AudioLoop(duration=final.duration)])
                else:
                    bg = bg.subclipped(0, final.duration)
                final = final.with_audio(bg)
            except Exception as e:
                self._log("warning", f"  Nhạc lỗi: {e}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._log("step", f"Xuất slideshow: {output_path.name}...")
        final.write_videofile(
            str(output_path), fps=24, codec="libx264",
            audio_codec="aac" if final.audio else None, logger=None,
        )
        for c in clips:
            try:
                c.close()
            except Exception:
                pass
        self._log("success", f"Slideshow: {output_path.name}")
        return output_path

    # ── Subtitle burn-in ──────────────────────────────────────────────────

    def _burn_subtitles(self, video, srt_text: str):
        """
        Burn SRT subtitles vào video dùng MoviePy TextClip.
        Yêu cầu: imagemagick hoặc pillow đã cài.
        """
        try:
            from moviepy import TextClip, CompositeVideoClip
        except ImportError:
            return video

        entries = _parse_srt(srt_text)
        text_clips = []

        for start, end, text in entries:
            tc = (
                TextClip(
                    text=text,
                    font_size=40,
                    color="white",
                    stroke_color="black",
                    stroke_width=2,
                    method="caption",
                    size=(video.w - 80, None),
                )
                .with_start(start)
                .with_end(end)
                .with_position(("center", "bottom"))
            )
            text_clips.append(tc)

        if text_clips:
            return CompositeVideoClip([video, *text_clips])
        return video

    # ── Helpers ───────────────────────────────────────────────────────────

    def pick_random_music(self) -> Optional[Path]:
        import config
        files = (
            list(config.MUSIC_DIR.glob("*.mp3"))
            + list(config.MUSIC_DIR.glob("*.m4a"))
            + list(config.MUSIC_DIR.glob("*.wav"))
        )
        if files:
            chosen = random.choice(files)
            self._log("info", f"  Nhạc ngẫu nhiên: {chosen.name}")
            return chosen
        return None

    @staticmethod
    def _resolution() -> tuple[int, int]:
        import config
        return config.VIDEO_RESOLUTION

    def _log(self, level: str, msg: str):
        """Ghi log qua GUILogger (nếu có) hoặc standard logging."""
        if self._queue is not None:
            # Tương thích GUILogger
            from utils.logger import GUILogger
            if isinstance(self._queue, GUILogger):
                getattr(self._queue, level, self._queue.info)(msg)
                return
        getattr(logger, level if level != "step" else "info",
                logger.info)(msg)


# ── SRT helpers ───────────────────────────────────────────────────────────────

def _ts_to_sec(ts: str) -> float:
    """'00:01:23,456' → 83.456"""
    ts = ts.strip().replace(",", ".")
    h, m, rest = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def _parse_srt(srt: str) -> list[tuple[float, float, str]]:
    """Parse SRT text → list of (start_sec, end_sec, text)."""
    entries = []
    blocks = srt.strip().split("\n\n")
    for block in blocks:
        lines = [l.strip() for l in block.strip().splitlines() if l.strip()]
        if len(lines) < 3:
            continue
        try:
            # lines[0] = index, lines[1] = timing, lines[2:] = text
            start_s, end_s = lines[1].split(" --> ")
            text = " ".join(lines[2:])
            entries.append((_ts_to_sec(start_s), _ts_to_sec(end_s), text))
        except Exception:
            continue
    return entries


def build_srt(scenes: list) -> str:
    """
    Tạo SRT từ list scenes (Pydantic SceneModel hoặc dict).
    Dùng voice_text làm nội dung subtitle.
    """
    lines = []
    cursor = 0.0

    for i, scene in enumerate(scenes, 1):
        if hasattr(scene, "voice_text"):
            text     = scene.voice_text
            duration = scene.duration
        else:
            text     = scene.get("voice_text") or scene.get("script_vi", "")
            duration = scene.get("duration", 10)

        if not text:
            cursor += duration
            continue

        start = cursor
        end   = cursor + duration
        cursor = end

        def _fmt(sec: float) -> str:
            h = int(sec // 3600)
            m = int((sec % 3600) // 60)
            s = sec % 60
            return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")

        lines.append(f"{i}\n{_fmt(start)} --> {_fmt(end)}\n{text}\n")

    return "\n".join(lines)
