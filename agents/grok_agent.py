"""
GrokAgent – Điều khiển grok.com/imagine để tạo video từng cảnh phim.

Flow mỗi cảnh:
  1. Mở grok.com/imagine
  2. Chọn tab Video
  3. Chọn resolution (720p) + duration (6s/10s)
  4. Upload ảnh nhân vật (nếu có)
  5. Gõ prompt → Submit
  6. Chờ video sinh xong (polling video element / Save button)
  7. Tải video về
"""
import asyncio
import base64
import time
import urllib.request
from pathlib import Path
from typing import Optional, Callable

import config
from agents.base_agent import BaseAgent
from services.sales_prompt import build_grok_sales_prompt
from utils.logger import GUILogger

_SEL = config.GROK_IMAGINE_SELECTORS

_CLIP_EXTS = [".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png"]


def _find_existing_clip(output_dir: Path, idx: int) -> Optional[Path]:
    """Tìm clip đã tải về cho cảnh idx (dùng cho resume)."""
    for ext in _CLIP_EXTS:
        p = output_dir / f"clip_{idx:03d}{ext}"
        if p.exists() and p.stat().st_size > 5_000:
            return p
    return None


class GrokAgent(BaseAgent):
    def __init__(
        self,
        logger: GUILogger,
        profile_name: str = "grok",
        on_progress: Optional[Callable] = None,
        chrome_profile: str = None,
        connect_existing: bool = False,
    ):
        super().__init__(logger, profile_name, chrome_profile=chrome_profile,
                         connect_existing=connect_existing)
        self.on_progress = on_progress
        # Trạng thái radio buttons — tránh re-select nếu SPA nav không reload
        self._ui_video_tab_set    = False
        self._ui_resolution_set   = False
        self._ui_last_duration: Optional[int] = None
        self._ui_last_aspect_ratio: Optional[str] = None

    async def new_tab_worker(self) -> "GrokAgent":
        """Tạo worker dùng chung context đăng nhập nhưng có tab và state UI riêng."""
        worker = GrokAgent(
            self.logger,
            profile_name="grok_worker",
            on_progress=self.on_progress,
            chrome_profile=self._chrome_profile,
            connect_existing=self._connect_existing,
        )
        worker._pw = self._pw
        worker._context = self._context
        worker._exe = self._exe
        worker._page = await self._context.new_page()
        return worker

    async def close_page_only(self):
        try:
            if self._page:
                await self._page.close()
        except Exception:
            pass
        self._page = None

    # ─── Login / ensure ready ────────────────────────────────────────────

    async def ensure_logged_in(self) -> bool:
        self.logger.step("Mo Grok Imagine...")

        # Inject cookies đã lưu (cf_clearance + sso bypass Cloudflare)
        saved = config.load_saved_cookies()
        if saved:
            self.logger.info(f"Tim thay {len(saved)} cookies da luu – inject...")
            n = await self.inject_cookies(saved)
            if n:
                self.logger.success(f"  Inject {n} cookies OK")
        else:
            self.logger.info("  Chua co cookies luu")

        await self.do_warmup("grok.com")

        try:
            await self.page.goto(
                config.GROK_IMAGINE_URL, wait_until="domcontentloaded", timeout=30000
            )
        except Exception as e:
            self.logger.warning(f"Grok load cham: {e}")

        await asyncio.sleep(3)
        # Viewport đã được set cố định khi khởi động (GROK_BROWSER_VIEWPORT trong config)
        # Không đổi kích thước mid-session để giữ UI nhất quán
        await self.human_mouse_warmup()

        if await self.is_cloudflare_blocking():
            passed = await self.wait_cloudflare_pass(timeout=180)
            if not passed:
                self.logger.error("Khong vuot duoc Cloudflare.")
                return False
            await asyncio.sleep(3)

        # Kiểm tra đã đăng nhập chưa
        url = self.page.url
        if any(k in url for k in ["login", "signin", "auth", "twitter.com", "x.com/i/flow"]):
            self.logger.warning("Chua dang nhap – vui long dang nhap X/Grok trong trinh duyet")
            self.logger.info(">>> Tool cho toi 5 phut sau khi ban dang nhap")
            # Chờ trang imagine load
            ok = await self._wait_for_imagine_ready(timeout=300_000)
        else:
            ok = await self._wait_for_imagine_ready(timeout=20_000)

        if ok:
            self.logger.success("Da ket noi Grok Imagine!")
            return True

        self.logger.error(f"Khong vao duoc Grok Imagine. URL: {self.page.url}")
        return False

    async def _wait_for_imagine_ready(self, timeout: int = 20_000) -> bool:
        """Chờ textarea ProseMirror xuất hiện = trang imagine đã sẵn sàng."""
        deadline = time.time() + timeout / 1000
        attempt = 0
        while time.time() < deadline:
            attempt += 1
            el = await self.page.query_selector(_SEL["textarea"])
            if el and await el.is_visible():
                return True
            if attempt % 10 == 0:
                remaining = int(deadline - time.time())
                self.logger.info(f"  Doi Grok Imagine... con {remaining}s")
            await asyncio.sleep(1)
        return False

    # ─── Main: generate all clips ────────────────────────────────────────

    async def generate_clips(
        self,
        scenes: list[dict],
        character_image_path: Optional[str],
        output_dir: Path,
        character_desc: str = "",
        film_style: str = "TikTok/Reels",
        product_image_path: Optional[str] = None,
        character_images_map: Optional[dict] = None,
        aspect_ratio: str = "9:16",
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> list[Path]:
        """
        character_images_map: {scene_id: image_path} – ảnh riêng mỗi cảnh.
        Nếu None hoặc không có key cho cảnh đó → dùng character_image_path chung.
        Tự động skip clip đã tải về (resume support).
        """
        downloaded = []
        total = len(scenes)
        self.logger.info(f"Bat dau tao {total} canh phim (grok.com/imagine)...")

        if character_images_map:
            unique = len(set(character_images_map.values()))
            self.logger.info(f"  Per-scene images: {len(character_images_map)} canh / {unique} anh khac nhau")

        # Track ảnh đã dùng gần nhất để carry-forward khi cảnh thiếu ảnh
        last_used_image: Optional[str] = character_image_path

        for i, scene in enumerate(scenes, 1):
            if self._stop_requested(should_stop):
                self.logger.warning("Da nhan lenh dung, ngung tao clip moi")
                break

            if self.on_progress:
                self.on_progress(i - 1, total)

            # ── Resume: skip clip đã tải về ──────────────────────────────
            existing = _find_existing_clip(output_dir, i)
            if existing:
                self.logger.info(f"  [SKIP] Clip {i}/{total} da co: {existing.name}")
                downloaded.append(existing)
                if self.on_progress:
                    self.on_progress(i, total)
                continue

            # ── Chọn ảnh nhân vật cho cảnh này (carry-forward nếu thiếu) ─
            scene_id = scene.get("id", i)
            scene_char_image = (
                (character_images_map or {}).get(scene_id)
                or (character_images_map or {}).get(i)
                or last_used_image
            )
            if scene_char_image:
                last_used_image = scene_char_image  # cập nhật cho cảnh tiếp theo

            self.logger.step(
                f"Canh {i}/{total} [anh: {Path(scene_char_image).name if scene_char_image else 'khong co'}]: "
                f"{scene['description'][:50]}..."
            )

            try:
                clip_path = await self._generate_single_clip(
                    scene=scene,
                    scene_index=i,
                    character_image_path=scene_char_image,
                    product_image_path=product_image_path,
                    character_desc=character_desc,
                    output_dir=output_dir,
                    aspect_ratio=aspect_ratio,
                    total_scenes=total,
                    should_stop=should_stop,
                )
            except Exception as e:
                err_str = str(e)
                if "TargetClosedError" in err_str or "Target page" in err_str or "closed" in err_str.lower():
                    self.logger.warning(f"  Tab bi dong, tao lai tab moi...")
                    if self._stop_requested(should_stop):
                        break
                    try:
                        self._page = await self._context.new_page()
                        self.logger.info("  Tab moi da tao, thu lai canh nay...")
                        clip_path = await self._generate_single_clip(
                            scene=scene, scene_index=i,
                            character_image_path=scene_char_image,
                            product_image_path=product_image_path,
                            character_desc=character_desc,
                            output_dir=output_dir,
                            aspect_ratio=aspect_ratio,
                            total_scenes=total,
                            should_stop=should_stop,
                        )
                    except Exception as e2:
                        self.logger.error(f"  Loi sau khi tao lai tab: {e2}")
                        clip_path = None
                else:
                    self.logger.error(f"  Loi: {e}")
                    clip_path = None

            if clip_path:
                downloaded.append(clip_path)
                self.logger.success(f"Clip {i}/{total} xong: {clip_path.name}")
            else:
                self.logger.error(f"Khong tao duoc clip {i}/{total} – bo qua")

            if self.on_progress:
                self.on_progress(i, total)

            if i < total:
                if self._stop_requested(should_stop):
                    self.logger.warning("Da dung, bo qua delay/chay canh tiep")
                    break
                await self.random_delay(5, 10)

        return downloaded

    # ─── Smart navigation helpers ─────────────────────────────────────────

    async def _navigate_to_imagine_clean(self) -> bool:
        """
        Quay lại trang /imagine input thông minh:
          1. Nếu đang ở post page → thử SPA-navigate qua link/button (không reload)
          2. Fallback: page.goto() (full reload, nhưng reset state tracking)
        Trả về True nếu SPA nav thành công (không cần re-select radio buttons).
        """
        url = self.page.url

        # Đã ở /imagine (không phải post) → không cần làm gì
        if "grok.com/imagine" in url and "/post/" not in url:
            return True  # already fresh, keep radio state

        # Thử SPA navigation (không reload trang, nhanh hơn)
        spa_ok = False
        for sel in _SEL.get("new_creation", "").split(","):
            sel = sel.strip()
            if not sel:
                continue
            try:
                el = await self.page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click()
                    await asyncio.sleep(1.5)
                    if "/post/" not in self.page.url and "imagine" in self.page.url:
                        spa_ok = True
                        break
            except Exception:
                pass

        if spa_ok:
            self.logger.info("  [Nav] SPA navigate → imagine (không reload)")
            return True  # radio buttons vẫn còn → không cần re-select

        # Fallback: full page.goto
        try:
            await self.page.goto(
                config.GROK_IMAGINE_URL, wait_until="domcontentloaded", timeout=20_000
            )
            await asyncio.sleep(2)
        except Exception as e:
            self.logger.warning(f"  [Nav] goto imagine: {e}")

        # Sau reload, radio state đã reset
        self._ui_video_tab_set    = False
        self._ui_resolution_set   = False
        self._ui_last_duration    = None
        self._ui_last_aspect_ratio = None
        return False  # cần re-select radio buttons

    async def _remove_all_uploaded_images(self) -> int:
        """
        Xóa tất cả ảnh đã upload trong input area.
        Dùng 3 chiến lược:
          1. Playwright query trực tiếp từ selector config
          2. JS click các nút aria-label Remove/Delete trong viewport
          3. JS scan containers image-preview → click nút X bên trong
        Trả về số ảnh đã xóa.
        """
        removed = 0

        # Strategy 1: Playwright direct (nhanh, chính xác)
        for sel in _SEL.get("remove_image", "").split(","):
            sel = sel.strip()
            if not sel:
                continue
            try:
                els = await self.page.query_selector_all(sel)
                for el in els:
                    if await el.is_visible():
                        await self.bezier_click_element(el)
                        await asyncio.sleep(0.3)
                        removed += 1
            except Exception:
                pass

        if removed:
            self.logger.info(f"  Xoa {removed} anh cu (Playwright selector)")
            return removed

        # Strategy 2+3: JS scan toàn DOM
        try:
            n = await self.page.evaluate("""() => {
                let count = 0;

                // Aria-label based
                const labels = ['Remove', 'Remove image', 'Remove uploaded image',
                                 'Remove attachment', 'Delete image', 'Delete'];
                for (const lbl of labels) {
                    document.querySelectorAll(`button[aria-label="${lbl}"]`).forEach(btn => {
                        if (btn.offsetParent !== null) { btn.click(); count++; }
                    });
                }

                // data-testid based
                ['remove-image','delete-image','remove-attachment','close-image'].forEach(tid => {
                    document.querySelectorAll(`[data-testid="${tid}"]`).forEach(el => {
                        if (el.offsetParent !== null) { el.click(); count++; }
                    });
                });

                // Nút trong container preview/attachment chứa ảnh upload thực sự
                const imgContainers = document.querySelectorAll(
                    '[class*="preview"], [class*="attachment"], [class*="thumbnail"],' +
                    '[class*="uploaded"], [class*="file-chip"], [class*="image-chip"]'
                );
                imgContainers.forEach(c => {
                    const hasImg = c.querySelector('img');
                    if (!hasImg) return;
                    const btn = c.querySelector('button');
                    if (btn && btn.offsetParent !== null) { btn.click(); count++; }
                });

                return count;
            }""")
            if n:
                removed += n
                self.logger.info(f"  Xoa {n} anh cu (JS DOM scan)")
        except Exception:
            pass

        return removed

    # ─── Single clip via Imagine interface ───────────────────────────────

    async def _generate_single_clip(
        self,
        scene: dict,
        scene_index: int,
        character_image_path: Optional[str],
        product_image_path: Optional[str],
        character_desc: str,
        output_dir: Path,
        aspect_ratio: str = "9:16",
        total_scenes: int = 1,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> Optional[Path]:
        if self._stop_requested(should_stop):
            self.logger.warning("  Da nhan lenh dung, bo qua clip nay")
            return None

        # 1. Quay lại /imagine — SPA nav nếu được, fallback reload
        spa_ok = await self._navigate_to_imagine_clean()

        if self._stop_requested(should_stop):
            self.logger.warning("  Da nhan lenh dung sau khi mo Imagine")
            return None

        if await self.is_cloudflare_blocking():
            self.logger.warning(f"  Cloudflare o canh {scene_index}!")
            if not await self.wait_cloudflare_pass(timeout=180):
                return None
            await asyncio.sleep(2)

        await self.human_mouse_warmup()

        if self._stop_requested(should_stop):
            self.logger.warning("  Da nhan lenh dung truoc khi submit")
            return None

        # Đợi textarea sẵn sàng
        if not await self._wait_for_imagine_ready(timeout=15_000):
            # Fallback cứng: reload và thử lại
            self.logger.warning("  Textarea chua thay — fallback reload...")
            await self.page.goto(
                config.GROK_IMAGINE_URL, wait_until="domcontentloaded", timeout=20_000
            )
            await asyncio.sleep(3)
            self._ui_video_tab_set  = False
            self._ui_resolution_set = False
            self._ui_last_duration  = None
            self._ui_last_aspect_ratio = None
            if not await self._wait_for_imagine_ready(timeout=10_000):
                self.logger.error("  Khong tim thay textarea Grok Imagine")
                return None

        # 2. ✕ Xóa ảnh cũ TRƯỚC khi upload ảnh mới  ← KEY FIX
        n_removed = await self._remove_all_uploaded_images()
        if n_removed:
            await asyncio.sleep(0.5)

        # 3. Chọn tab Video (chỉ nếu chưa set hoặc sau reload)
        if not self._ui_video_tab_set:
            await self._click_radio_by_text(_SEL["video_tab"])
            await asyncio.sleep(0.8)
            self._ui_video_tab_set = True

        # 4. Chọn resolution 720p (chỉ nếu chưa set)
        if not self._ui_resolution_set:
            await self._click_radio_by_text(_SEL["resolution_720"])
            await asyncio.sleep(0.5)
            self._ui_resolution_set = True

        # 4.5 Chọn aspect ratio (chỉ nếu thay đổi)
        if aspect_ratio and self._ui_last_aspect_ratio != aspect_ratio:
            aspect_ok = await self._select_aspect_ratio(aspect_ratio)
            await asyncio.sleep(0.5)
            self._ui_last_aspect_ratio = aspect_ratio if aspect_ok else None

        # 5. Chọn duration (chỉ nếu thay đổi từ cảnh trước)
        duration = scene.get("duration", 10)
        if self._ui_last_duration != duration:
            dur_label = _SEL["dur_10s"] if duration >= 10 else _SEL["dur_6s"]
            await self._click_radio_by_text(dur_label)
            await asyncio.sleep(0.5)
            self._ui_last_duration = duration

        # 6. Upload ảnh nhân vật/sản phẩm
        images_to_upload = []
        if character_image_path and Path(character_image_path).exists():
            images_to_upload.append(character_image_path)
        if product_image_path and Path(product_image_path).exists():
            images_to_upload.append(product_image_path)

        if images_to_upload:
            uploaded = await self._upload_images_imagine(images_to_upload)
            if uploaded:
                self.logger.info(f"  Upload {len(images_to_upload)} anh OK")
            else:
                self.logger.warning("  Khong upload duoc anh")

        # 7. Build prompt + gõ vào textarea
        prompt_raw = self._build_film_prompt(
            scene, character_desc,
            has_char_image=bool(character_image_path and Path(character_image_path).exists()),
            scene_index=scene_index,
            total_scenes=total_scenes,
        )
        # ProseMirror treats Enter as Submit — strip newlines
        prompt = " ".join(line.strip() for line in prompt_raw.splitlines() if line.strip())

        textarea = await self.page.query_selector(_SEL["textarea"])
        if not textarea:
            self.logger.error("  Textarea bien mat truoc khi go prompt")
            await self.save_debug_screenshot(f"no_textarea_scene{scene_index}")
            return None

        await self.bezier_click_element(textarea)
        await asyncio.sleep(0.5)

        # Xóa nội dung cũ rồi paste prompt (clipboard paste nhanh hơn gõ từng ký tự)
        await self.page.keyboard.press("Control+a")
        await asyncio.sleep(0.2)
        await self.page.keyboard.press("Delete")
        await asyncio.sleep(0.3)

        # Paste via execCommand → nhanh + không trigger Enter như keyboard.type
        await self.page.evaluate(
            """(text) => {
                const el = document.querySelector('.tiptap.ProseMirror');
                if (el) {
                    el.focus();
                    document.execCommand('insertText', false, text);
                }
            }""",
            prompt,
        )
        await asyncio.sleep(1)

        # Xác nhận text đã được điền
        typed_text = await self.page.evaluate(
            "() => document.querySelector('.tiptap.ProseMirror')?.textContent || ''"
        )
        self.logger.info(f"  Prompt ({len(prompt)} chars): {typed_text[:60]}...")

        # 7. Click Submit
        submit = await self.page.query_selector(_SEL["submit"])
        if not submit:
            await asyncio.sleep(1)
            submit = await self.page.query_selector(_SEL["submit"])
        if not submit:
            self.logger.error("  Khong tim thay nut Submit")
            await self.save_debug_screenshot(f"no_submit_scene{scene_index}")
            return None

        # Bắt video URL qua network response trước khi submit
        intercepted_video_urls: list[str] = []

        # Lưu srcs video đang có trên trang → lọc false positive sau generate
        try:
            await self.page.evaluate("""() => {
                window.__grokKnownSrcs = Array.from(document.querySelectorAll('video'))
                    .map(v => v.src || (v.querySelector('source') || {}).src || '')
                    .filter(s => s && s.length > 5);
                window.__grokVideoSrc  = null;
                window.__grokVideoDone = false;
            }""")
        except Exception:
            pass

        async def _on_video_response(response):
            ct = response.headers.get("content-type", "")
            url = response.url
            if "video/" in ct and url.startswith("http") and url not in intercepted_video_urls:
                intercepted_video_urls.append(url)

        self.page.on("response", _on_video_response)

        self.logger.info("  Dang click Submit...")

        # Vô hiệu hóa child overlay có thể chặn click (group/current-files bên trong pointer-events-none)
        try:
            await self.page.evaluate("""() => {
                document.querySelectorAll('[class*="current-files"]').forEach(el => {
                    el.style.pointerEvents = 'none';
                });
            }""")
        except Exception:
            pass

        # Click lần 1: bezier (di chuột tự nhiên)
        await self.bezier_click_element(submit)
        await asyncio.sleep(0.8)

        # 8. Phát hiện navigation nhanh (8s) → nếu không có, submit bị chặn → JS fallback
        post_url = await self._wait_for_post_navigation(timeout=8)
        if post_url:
            self.logger.info(f"  Submit OK → {post_url[:60]}")
        else:
            # Click lần 2: JS .click() trực tiếp lên element (bỏ qua overlay)
            self.logger.warning("  Submit co the bi chan boi overlay – thu JS click...")
            try:
                await self.page.evaluate(
                    "([sel]) => { const btn = document.querySelector(sel); if (btn) btn.click(); }",
                    [_SEL["submit"]],
                )
                await asyncio.sleep(0.5)
                post_url = await self._wait_for_post_navigation(timeout=8)
                if post_url:
                    self.logger.info(f"  JS click OK → {post_url[:60]}")
            except Exception:
                pass

            if not post_url:
                # Click lần 3: dispatch Enter trên textarea (ProseMirror submit)
                self.logger.warning("  Thu Enter submit fallback...")
                try:
                    ta = await self.page.query_selector(_SEL["textarea"])
                    if ta:
                        await ta.press("Enter")
                        await asyncio.sleep(0.5)
                        post_url = await self._wait_for_post_navigation(timeout=8)
                        if post_url:
                            self.logger.info(f"  Enter submit OK → {post_url[:60]}")
                except Exception:
                    pass

            if not post_url:
                self.logger.warning("  Khong detect duoc post navigation, tiep tuc cho...")
                # Đợi thêm phòng trường hợp Grok chậm navigate
                post_url = await self._wait_for_post_navigation(timeout=14)

        # 9. Chờ video sinh xong và tải về
        try:
            result = await self._wait_and_download_on_post_page(
                scene_index=scene_index,
                output_dir=output_dir,
                intercepted_video_urls=intercepted_video_urls,
                should_stop=should_stop,
            )
        finally:
            self.page.remove_listener("response", _on_video_response)
        return result

    # ─── Prompt builder ──────────────────────────────────────────────────

    def _build_film_prompt(
        self,
        scene: dict,
        character_desc: str = "",
        has_char_image: bool = False,
        scene_index: int = 1,
        total_scenes: int = 1,
    ) -> str:
        scene_text = scene.get("video_prompt") or scene.get("description", "")

        # Build character + consistency anchor
        if has_char_image:
            if total_scenes > 1 and scene_index == 1:
                char_section = (
                    f"\n\n[CHARACTER ANCHOR — Scene 1/{total_scenes}: "
                    "The attached reference image defines the character for ALL scenes. "
                    "LOCK this character permanently: identical face, skin tone, hairstyle, "
                    "eye shape, body proportions, and outfit across every scene.]"
                )
            elif total_scenes > 1 and scene_index > 1:
                char_section = (
                    f"\n\n[CONSISTENCY REQUIRED — Scene {scene_index}/{total_scenes}: "
                    "Character MUST be IDENTICAL to Scene 1 and the reference image. "
                    "Same face, same skin, same hair, same body frame, same outfit. "
                    "Seamless visual continuation — zero deviation allowed.]"
                )
            else:
                char_section = (
                    "\n\n[CHARACTER: Use attached reference image exactly — "
                    "match face, skin tone, hairstyle, body, and outfit.]"
                )
        elif character_desc:
            char_section = f"\n\nCharacter: {character_desc}"
            if total_scenes > 1 and scene_index > 1:
                char_section += (
                    f"\n\n[Scene {scene_index}/{total_scenes} — "
                    "Same character as all previous scenes: identical face, hair, skin, outfit.]"
                )
        else:
            char_section = ""

        return config.get_prompt("film_prompt").format(
            scene_description=scene_text,
            char_section=char_section,
        )

    def _aspect_ratio_aliases(self, ratio: str) -> list[str]:
        ratio = (ratio or "").strip()
        aliases = [ratio]
        if ratio == "9:16":
            aliases += ["Portrait", "Vertical", "Doc", "Dọc"]
        elif ratio == "16:9":
            aliases += ["Landscape", "Horizontal", "Ngang"]
        elif ratio == "1:1":
            aliases += ["Square", "Vuong", "Vuông"]
        return list(dict.fromkeys(a for a in aliases if a))

    async def _select_aspect_ratio(self, ratio: str) -> bool:
        """
        Chọn tỷ lệ khung hình trên Grok Imagine.

        UI mới của Grok thường không hiện 9:16 như radio trực tiếp nữa mà giấu
        sau nút layout/aspect icon trong cụm control cạnh 720p/10s. Vì vậy flow
        là: thử click text trực tiếp, sau đó mở nút bố cục và chọn option trong
        menu.
        """
        ratio = (ratio or "").strip()
        if not ratio:
            return True

        # UI cũ: 9:16 là radio/button hiển thị trực tiếp.
        if await self._click_radio_by_text(ratio, debug_on_miss=False):
            return True

        # UI mới: mở nút layout/aspect rồi chọn 9:16 trong menu.
        opened = await self._open_aspect_ratio_menu()
        if opened:
            await asyncio.sleep(0.45)
            if await self._click_aspect_ratio_option(ratio, prefer_menu=True):
                self.logger.info(f"  Chon ty le: {ratio}")
                return True

        # Fallback cuối: scan toàn DOM sau khi menu có thể đã mở.
        if await self._click_aspect_ratio_option(ratio, prefer_menu=False):
            self.logger.info(f"  Chon ty le fallback: {ratio}")
            return True

        await self.save_debug_screenshot(f"aspect_not_found_{ratio}")
        self.logger.warning(f"  ⚠ Khong chon duoc ty le {ratio} (bo qua)")
        return False

    async def _open_aspect_ratio_menu(self) -> bool:
        """Mở nút bố cục/aspect ratio trong composer Grok."""
        trigger_selectors = [
            "button[aria-label*='aspect' i]",
            "button[aria-label*='ratio' i]",
            "button[aria-label*='layout' i]",
            "button[aria-label*='orientation' i]",
            "button[aria-label*='format' i]",
            "button[title*='aspect' i]",
            "button[title*='ratio' i]",
            "button[title*='layout' i]",
            "[data-testid*='aspect' i]",
            "[data-testid*='ratio' i]",
            "[data-testid*='layout' i]",
        ]
        for sel in trigger_selectors:
            try:
                loc = self.page.locator(sel)
                count = min(await loc.count(), 5)
                for i in range(count):
                    el = loc.nth(i)
                    if await el.is_visible():
                        label = (await el.get_attribute("aria-label")) or (await el.text_content()) or sel
                        await el.click(timeout=3000)
                        self.logger.info(f"  Mo menu ty le: {label.strip()[:40]}")
                        return True
            except Exception:
                pass

        try:
            result = await self.page.evaluate("""() => {
                const visible = (el) => {
                    if (!el) return false;
                    const r = el.getBoundingClientRect();
                    const s = window.getComputedStyle(el);
                    return r.width > 0 && r.height > 0 &&
                           s.visibility !== 'hidden' && s.display !== 'none';
                };
                const normalize = (s) => (s || '')
                    .normalize('NFKD').replace(/[\\u0300-\\u036f]/g, '')
                    .toLowerCase()
                    .replace(/(\\d)\\s*[：:∶/x×]\\s*(\\d)/g, '$1:$2')
                    .replace(/\\s+/g, ' ')
                    .trim();
                const meta = (el) => [
                    el.innerText || el.textContent || '',
                    el.getAttribute('aria-label') || '',
                    el.getAttribute('title') || '',
                    el.getAttribute('data-testid') || '',
                    el.className || ''
                ].join(' ');

                const input = document.querySelector('.tiptap.ProseMirror');
                let root = document.body;
                if (input) {
                    let cur = input;
                    for (let i = 0; i < 10 && cur; i++, cur = cur.parentElement) {
                        if (cur.querySelector("button[aria-label='Submit'], button[type='submit']")) {
                            root = cur;
                            break;
                        }
                    }
                }

                const selector = [
                    'button', '[role="button"]',
                    '[aria-haspopup="menu"]', '[aria-haspopup="listbox"]',
                    '[data-testid]'
                ].join(',');
                const controls = Array.from(root.querySelectorAll(selector))
                    .filter(visible)
                    .map((el, idx) => {
                        const r = el.getBoundingClientRect();
                        const m = meta(el);
                        return { el, idx, m, n: normalize(m), x: r.x, y: r.y, w: r.width, h: r.height };
                    })
                    .sort((a, b) => (a.y - b.y) || (a.x - b.x));

                const res = controls.find(c => /\\b(720p|480p)\\b/.test(c.n));
                const dur = controls.find(c => /\\b(10s|6s)\\b/.test(c.n));
                const ratioRe = /\\b(16:9|9:16|1:1|3:2|2:3|4:3|3:4)\\b/;
                const keywordRe = /aspect|ratio|layout|orientation|format|khung|bo cuc|ty le|ti le|portrait|landscape/;
                const exactIgnore = new Set([
                    'video', 'image', '720p', '480p', '10s', '6s',
                    'submit', 'upload', 'remove', 'delete', 'download',
                    'stop', 'cancel'
                ]);

                let best = null;
                for (const c of controls) {
                    if (exactIgnore.has(c.n)) continue;
                    let score = 0;
                    if (keywordRe.test(c.n)) score += 12;
                    if (ratioRe.test(c.n)) score += 10;
                    if ((c.el.getAttribute('aria-haspopup') || '').length) score += 3;
                    if (!((c.el.innerText || c.el.textContent || '').trim()) && c.el.querySelector('svg')) score += 2;

                    if (res && Math.abs(c.y - res.y) < 60) {
                        if (dur && c.x > res.x + res.w - 8 && c.x + c.w < dur.x + dur.w + 8) score += 10;
                        else if (c.x > res.x + res.w - 8 && c.x < res.x + res.w + 170) score += 6;
                    }
                    if (dur && Math.abs(c.y - dur.y) < 60 && c.x < dur.x && c.x > dur.x - 180) score += 4;

                    if (score >= 8 && (!best || score > best.score)) best = { ...c, score };
                }

                if (best) {
                    best.el.click();
                    return {
                        ok: true,
                        label: (best.m || '').replace(/\\s+/g, ' ').trim().slice(0, 80),
                        score: best.score
                    };
                }

                return {
                    ok: false,
                    controls: controls.slice(0, 20).map(c =>
                        (c.m || '').replace(/\\s+/g, ' ').trim().slice(0, 40)
                    ).filter(Boolean)
                };
            }""")
            if result and result.get("ok"):
                label = result.get("label") or "layout"
                self.logger.info(f"  Mo menu ty le qua nut bo cuc: {label}")
                return True
            controls = (result or {}).get("controls") or []
            if controls:
                self.logger.info("  [Aspect debug] Controls: " + " | ".join(controls[:12]))
        except Exception as e:
            self.logger.warning(f"  Loi mo menu ty le: {e}")

        return False

    async def _click_aspect_ratio_option(self, ratio: str, prefer_menu: bool) -> bool:
        """Click option tỷ lệ trong menu/listbox đang mở."""
        payload = {
            "ratio": ratio,
            "aliases": self._aspect_ratio_aliases(ratio),
            "preferMenu": prefer_menu,
        }
        try:
            result = await self.page.evaluate("""(payload) => {
                const visible = (el) => {
                    if (!el) return false;
                    const r = el.getBoundingClientRect();
                    const s = window.getComputedStyle(el);
                    return r.width > 0 && r.height > 0 &&
                           s.visibility !== 'hidden' && s.display !== 'none';
                };
                const normalize = (s) => (s || '')
                    .normalize('NFKD').replace(/[\\u0300-\\u036f]/g, '')
                    .toLowerCase()
                    .replace(/(\\d)\\s*[：:∶/x×]\\s*(\\d)/g, '$1:$2')
                    .replace(/\\s+/g, ' ')
                    .trim();
                const clickableSelector = [
                    'button', 'label',
                    '[role="radio"]', '[role="option"]', '[role="menuitem"]',
                    '[role="button"]', '[data-radix-collection-item]',
                    '[tabindex]:not([tabindex="-1"])'
                ].join(',');
                const menuSelector = [
                    '[role="menu"]', '[role="listbox"]', '[role="dialog"]',
                    '[data-radix-popper-content-wrapper]', '[data-headlessui-state]'
                ].join(',');
                const menuRoots = Array.from(document.querySelectorAll(menuSelector)).filter(visible);
                const target = normalize(payload.ratio);
                const aliases = (payload.aliases || []).map(normalize).filter(Boolean);
                const allTargets = Array.from(new Set([target, ...aliases]));
                const candidates = Array.from(document.querySelectorAll(clickableSelector))
                    .filter(visible)
                    .filter(el => {
                        if (!payload.preferMenu || !menuRoots.length) return true;
                        return menuRoots.some(root => root.contains(el)) || !!el.closest(menuSelector);
                    });
                const textOf = (el) => [
                    el.innerText || el.textContent || '',
                    el.getAttribute('aria-label') || '',
                    el.getAttribute('title') || '',
                    el.getAttribute('data-testid') || '',
                    el.getAttribute('value') || ''
                ].join(' ');
                const matches = (raw, exact) => {
                    const hay = normalize(raw);
                    if (!hay) return false;
                    if (exact) return allTargets.some(t => hay === t);
                    return allTargets.some(t => {
                        if (!t) return false;
                        if (t.includes(':')) return hay.includes(t);
                        return new RegExp(`(^|\\\\s)${t.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')}(\\\\s|$)`).test(hay);
                    });
                };

                for (const exact of [true, false]) {
                    for (const el of candidates) {
                        if (!matches(textOf(el), exact)) continue;
                        const clickTarget = el.closest(clickableSelector) || el;
                        clickTarget.click();
                        return {
                            ok: true,
                            label: textOf(clickTarget).replace(/\\s+/g, ' ').trim().slice(0, 80)
                        };
                    }
                }
                return { ok: false };
            }""", payload)
            if result and result.get("ok"):
                label = result.get("label") or ratio
                self.logger.info(f"  Chon option ty le: {label}")
                return True
        except Exception as e:
            self.logger.warning(f"  Loi chon option ty le '{ratio}': {e}")
        return False

    # ─── Sales AI: 1 clip per product item ──────────────────────────────

    async def generate_sales_clips(
        self,
        images: list[str] | None = None,
        prompt: str = "",
        items: list[dict] | None = None,
        character_image_path: Optional[str] = None,
        output_dir: Optional[Path] = None,
        aspect_ratio: str = "9:16",
        start_index: int = 1,
        parallel_tabs: int = 1,
        on_progress: Optional[Callable] = None,
        on_clip_done: Optional[Callable] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> list[Path]:
        """
        Bán hàng AI:
        - items mới: 1 ảnh nhân vật chung + nhiều ảnh sản phẩm + prompt riêng.
        - backward-compatible: images + prompt cũ vẫn tạo 1 clip cho mỗi ảnh.
        """
        output_dir = Path(output_dir or config.OUTPUT_DIR)
        if items is None:
            items = [
                {"product_image": img, "prompt": prompt}
                for img in (images or [])
            ]

        normalized: list[dict] = []
        for item in items:
            if not isinstance(item, dict):
                item = {"product_image": str(item), "prompt": prompt}
            product_image = item.get("product_image") or item.get("image") or ""
            item_prompt = item.get("prompt") or item.get("video_prompt") or prompt
            normalized.append({
                "product_image": product_image,
                "prompt": item_prompt,
                "duration": item.get("duration", 10),
                "sales_preset": item.get("sales_preset") or item.get("preset") or "TikTok Shop",
                "sales_goal": item.get("sales_goal") or item.get("goal") or "Chốt đơn",
                "sales_audience": item.get("sales_audience") or item.get("audience") or "",
                "sales_offer": item.get("sales_offer") or item.get("offer") or "",
                "sales_cta": item.get("sales_cta") or item.get("cta") or "",
            })

        total = len(normalized)
        parallel_tabs = max(1, min(int(parallel_tabs or 1), total or 1))
        self.logger.info(
            f"Sales AI: {total} san pham → {total} clip "
            f"({parallel_tabs} tab, ty le {aspect_ratio})..."
        )

        if parallel_tabs <= 1 or total <= 1:
            downloaded = []
            for i, item in enumerate(normalized):
                if self._stop_requested(should_stop):
                    self.logger.warning("Sales AI da nhan lenh dung, ngung cap clip moi")
                    break
                idx = start_index + i
                if on_progress:
                    on_progress(i, total)
                clip_path = await self._generate_sales_item(
                    item=item,
                    idx=idx,
                    item_no=i + 1,
                    total=total,
                    output_dir=output_dir,
                    aspect_ratio=aspect_ratio,
                    character_image_path=character_image_path,
                    should_stop=should_stop,
                )
                if clip_path:
                    downloaded.append(clip_path)
                    if on_clip_done:
                        done_result = on_clip_done(i, clip_path)
                        if asyncio.iscoroutine(done_result):
                            await done_result
                if on_progress:
                    on_progress(i + 1, total)
                if i < total - 1:
                    if self._stop_requested(should_stop):
                        self.logger.warning("Sales AI da dung, bo qua delay/chay tiep")
                        break
                    await self.random_delay(5, 10)
            return sorted(downloaded, key=lambda p: p.name)

        workers = [self]
        extra_workers: list[GrokAgent] = []
        for _ in range(parallel_tabs - 1):
            try:
                worker = await self.new_tab_worker()
                workers.append(worker)
                extra_workers.append(worker)
            except Exception as e:
                self.logger.warning(f"Khong tao duoc tab song song: {e}")
                break

        queue: asyncio.Queue[tuple[int, dict]] = asyncio.Queue()
        for i, item in enumerate(normalized):
            queue.put_nowait((i, item))

        downloaded: list[Path] = []
        done_ref = [0]
        lock = asyncio.Lock()

        async def _worker_loop(worker: GrokAgent):
            while not queue.empty():
                if worker._stop_requested(should_stop):
                    worker.logger.warning("Sales AI da nhan lenh dung, worker ngung lay clip moi")
                    break
                try:
                    i, item = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if worker._stop_requested(should_stop):
                    queue.task_done()
                    break
                idx = start_index + i
                clip_path = await worker._generate_sales_item(
                    item=item,
                    idx=idx,
                    item_no=i + 1,
                    total=total,
                    output_dir=output_dir,
                    aspect_ratio=aspect_ratio,
                    character_image_path=character_image_path,
                    should_stop=should_stop,
                )
                async with lock:
                    done_ref[0] += 1
                    if clip_path:
                        downloaded.append(clip_path)
                        if on_clip_done:
                            done_result = on_clip_done(i, clip_path)
                            if asyncio.iscoroutine(done_result):
                                await done_result
                    if on_progress:
                        on_progress(done_ref[0], total)
                queue.task_done()
                if worker._stop_requested(should_stop):
                    break
                await worker.random_delay(2, 5)

        if on_progress:
            on_progress(0, total)
        try:
            await asyncio.gather(*[_worker_loop(worker) for worker in workers])
        finally:
            for worker in extra_workers:
                await worker.close_page_only()

        return sorted(downloaded, key=lambda p: p.name)

    async def _generate_sales_item(
        self,
        item: dict,
        idx: int,
        item_no: int,
        total: int,
        output_dir: Path,
        aspect_ratio: str,
        character_image_path: Optional[str],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> Optional[Path]:
        if self._stop_requested(should_stop):
            self.logger.warning(f"  [STOP] Bo qua clip {idx}")
            return None

        product_image_path = item.get("product_image") or ""
        item_prompt = (item.get("prompt") or "").strip()

        existing = _find_existing_clip(output_dir, idx)
        if existing:
            self.logger.info(f"  [SKIP] Clip {idx} da co: {existing.name}")
            return existing

        product_name = Path(product_image_path).name if product_image_path else "khong co anh"
        self.logger.step(
            f"  Sales clip {idx} ({item_no}/{total}): {product_name}"
        )

        has_character = bool(character_image_path and Path(character_image_path).exists())
        has_product = bool(product_image_path and Path(product_image_path).exists())
        duration = int(item.get("duration") or 10)
        prompt_for_grok = self._build_sales_prompt(
            item_prompt,
            has_character,
            has_product,
            product_image_path=product_image_path,
            duration=duration,
            aspect_ratio=aspect_ratio,
            sales_preset=item.get("sales_preset") or "TikTok Shop",
            sales_goal=item.get("sales_goal") or "Chốt đơn",
            sales_audience=item.get("sales_audience") or "",
            sales_offer=item.get("sales_offer") or "",
            sales_cta=item.get("sales_cta") or "",
        )

        scene = {
            "id": idx,
            "description": prompt_for_grok,
            "video_prompt": prompt_for_grok,
            "duration": duration,
        }

        if has_character:
            char_img = character_image_path
            product_img = product_image_path if has_product else None
        else:
            # Product-only sales clip: upload the product as a product reference,
            # not as a character reference. Otherwise _build_film_prompt adds
            # face/hair/skin consistency instructions to a product image.
            char_img = None
            product_img = product_image_path if has_product else None

        try:
            clip_path = await self._generate_single_clip(
                scene=scene,
                scene_index=idx,
                character_image_path=char_img,
                product_image_path=product_img,
                character_desc="",
                output_dir=output_dir,
                aspect_ratio=aspect_ratio,
                total_scenes=total,
                should_stop=should_stop,
            )
        except Exception as e:
            err = str(e)
            if "TargetClosedError" in err or "closed" in err.lower():
                self.logger.warning("  Tab bi dong, tao lai tab...")
                if self._stop_requested(should_stop):
                    return None
                try:
                    self._page = await self._context.new_page()
                    clip_path = await self._generate_single_clip(
                        scene=scene,
                        scene_index=idx,
                        character_image_path=char_img,
                        product_image_path=product_img,
                        character_desc="",
                        output_dir=output_dir,
                        aspect_ratio=aspect_ratio,
                        total_scenes=total,
                        should_stop=should_stop,
                    )
                except Exception as e2:
                    self.logger.error(f"  Loi: {e2}")
                    clip_path = None
            else:
                self.logger.error(f"  Loi clip {idx}: {e}")
                clip_path = None

        if clip_path:
            self.logger.success(f"Clip {idx} xong: {clip_path.name}")
            return clip_path

        if self._stop_requested(should_stop):
            self.logger.warning(f"Da dung clip {idx}")
            return None

        self.logger.error(f"Khong tao duoc clip {idx} – bo qua")
        return None

    def _build_sales_prompt(
        self,
        prompt: str,
        has_character: bool,
        has_product: bool,
        product_image_path: str = "",
        duration: int = 10,
        aspect_ratio: str = "9:16",
        sales_preset: str = "TikTok Shop",
        sales_goal: str = "Chốt đơn",
        sales_audience: str = "",
        sales_offer: str = "",
        sales_cta: str = "",
    ) -> str:
        return build_grok_sales_prompt(
            prompt,
            has_character=has_character,
            has_product=has_product,
            product_image_path=product_image_path,
            preset=sales_preset,
            goal=sales_goal,
            audience=sales_audience,
            offer=sales_offer,
            cta=sales_cta,
            duration=duration,
            aspect_ratio=aspect_ratio,
        )

    # ─── Wait & Download ─────────────────────────────────────────────────

    def _stop_requested(self, should_stop: Optional[Callable[[], bool]] = None) -> bool:
        if not should_stop:
            return False
        try:
            return bool(should_stop())
        except Exception:
            return False

    async def _cancel_current_generation(self) -> bool:
        """Click Cancel/Stop nếu Grok đang generate."""
        try:
            clicked = await self.page.evaluate("""() => {
                const selectors = [
                    "button[aria-label='Cancel']",
                    "button[aria-label='Stop']",
                    "button[aria-label*='cancel' i]",
                    "button[aria-label*='stop' i]"
                ];
                for (const sel of selectors) {
                    for (const btn of document.querySelectorAll(sel)) {
                        const r = btn.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0 && !btn.disabled) {
                            btn.click();
                            return true;
                        }
                    }
                }
                const textNeedles = ['cancel', 'stop', 'dừng', 'hủy', 'huỷ'];
                for (const btn of document.querySelectorAll('button')) {
                    const txt = (btn.innerText || btn.textContent || '').trim().toLowerCase();
                    const r = btn.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0 && textNeedles.some(t => txt.includes(t))) {
                        btn.click();
                        return true;
                    }
                }
                return false;
            }""")
            if clicked:
                self.logger.warning("  Da click Cancel/Stop tren Grok")
                await asyncio.sleep(0.8)
                return True
        except Exception as e:
            self.logger.warning(f"  Khong cancel duoc generation: {e}")
        return False

    async def _wait_for_post_navigation(self, timeout: int = 30) -> str:
        """Chờ trang navigate sang /imagine/post/{uuid} sau khi Submit."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            url = self.page.url
            if "/imagine/post/" in url:
                return url
            await asyncio.sleep(0.5)
        return ""

    async def _wait_and_download_on_post_page(
        self,
        scene_index: int,
        output_dir: Path,
        intercepted_video_urls: list | None = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> Optional[Path]:
        """
        Event-driven wait + download.

        Flow:
          1. Inject JS MutationObserver để bắt video src ngay khi xuất hiện
          2. Đợi Cancel/Stop button xuất hiện (xác nhận đang generate)
          3. Đợi Cancel/Stop biến mất VÀ video/Download xuất hiện (event-driven)
          4. Download: network intercept → JS observer blob → DOM scan → button click
        """
        timeout = config.GENERATION_TIMEOUT
        deadline = time.time() + timeout
        timeout_ms = timeout * 1000
        self.logger.info(f"  Cho Grok tao video (toi da {timeout}s)...")
        start = time.time()

        if self._stop_requested(should_stop):
            await self._cancel_current_generation()
            return None

        # Track API progress % từ Grok API responses
        api_progress: list[str] = []

        async def _on_api_response(response):
            try:
                ct = response.headers.get("content-type", "")
                url = response.url
                if "grok.com" in url and "json" in ct:
                    try:
                        data = await response.json()
                        for getter in [
                            lambda d: d.get("progress"),
                            lambda d: d.get("percentage"),
                            lambda d: (d.get("result") or {}).get("progress"),
                            lambda d: (d.get("data") or {}).get("progress"),
                        ]:
                            pct = getter(data)
                            if pct is not None:
                                v = float(pct)
                                api_progress.append(
                                    f"{int(v * 100) if v <= 1 else int(v)}%"
                                )
                                break
                        else:
                            for getter in [
                                lambda d: d.get("status"),
                                lambda d: (d.get("result") or {}).get("status"),
                            ]:
                                st = getter(data)
                                if st:
                                    api_progress.append(str(st)[:20])
                                    break
                    except Exception:
                        pass
            except Exception:
                pass

        self.page.on("response", _on_api_response)

        try:
            # Inject JS observer: bắt video src + đánh dấu khi video thực sự loaded
            try:
                await self.page.evaluate("""() => {
                    const knownSrcs = window.__grokKnownSrcs || [];
                    const snap = () => {
                        for (const v of document.querySelectorAll('video')) {
                            const s = v.src || ((v.querySelector('source') || {}).src) || '';
                            if (s && s.length > 5 && !knownSrcs.includes(s)) {
                                window.__grokVideoSrc = s;
                                if (v.readyState >= 3 && isFinite(v.duration) && v.duration > 2) {
                                    window.__grokVideoDone = true;
                                }
                                return;
                            }
                        }
                    };
                    snap();
                    if (window.__grokVideoObs) window.__grokVideoObs.disconnect();
                    const obs = new MutationObserver(snap);
                    obs.observe(document.body, { subtree: true, childList: true, attributes: true });
                    window.__grokVideoObs = obs;
                }""")
            except Exception:
                pass

            # PHASE 1: Xác nhận generation đã bắt đầu (Cancel button xuất hiện)
            cancel_sel = "button[aria-label='Cancel'], button[aria-label='Stop']"
            try:
                await self.page.wait_for_selector(cancel_sel, state="visible", timeout=5_000)
                self.logger.info("  Dang generate...")
            except Exception:
                pass  # Có thể đã xong rất nhanh hoặc UI khác

            if self._stop_requested(should_stop):
                self.logger.warning("  Nhan lenh dung khi Grok dang generate")
                await self._cancel_current_generation()
                return None

            # PHASE 2: Đợi generation xong (event-driven, dynamic timeout còn lại)
            remaining_ms = max(5_000, int((deadline - time.time()) * 1000))
            done = await self._wait_generation_complete(
                remaining_ms,
                start_time=start,
                api_progress=api_progress,
                should_stop=should_stop,
            )
            elapsed = int(time.time() - start)

            if self._stop_requested(should_stop):
                self.logger.warning("  Da dung, khong download clip dang generate")
                return None

            if done:
                self.logger.info(f"  Video xong sau ~{elapsed}s!")
            else:
                self.logger.warning(f"  Timeout sau {elapsed}s, thu download anyway...")

            # Cho React render xong sau khi state đổi
            await asyncio.sleep(1.5)

            # Dừng JS observer
            try:
                await self.page.evaluate(
                    "() => { if (window.__grokVideoObs) window.__grokVideoObs.disconnect(); }"
                )
            except Exception:
                pass

            # PHASE 3: Download theo thứ tự ưu tiên

            # 1. Network-intercepted HTTP URL (độ tin cậy cao nhất)
            if intercepted_video_urls:
                for url in intercepted_video_urls:
                    path = await self._download_url(url, output_dir, scene_index, "mp4")
                    if path:
                        self.logger.info("  [OK] Network intercept")
                        return path

            # 2. JS observer đã bắt được src
            try:
                captured = await self.page.evaluate("() => window.__grokVideoSrc || null")
                if captured:
                    if captured.startswith("blob:"):
                        video_el = await self.page.query_selector("video")
                        if video_el:
                            path = await self._save_blob_video(video_el, output_dir, scene_index)
                            if path:
                                self.logger.info("  [OK] Blob video (JS observer)")
                                return path
                    elif captured.startswith("http"):
                        path = await self._download_url(captured, output_dir, scene_index, "mp4")
                        if path:
                            self.logger.info("  [OK] HTTP src (JS observer)")
                            return path
            except Exception:
                pass

            # 3. Quét DOM video elements hiện tại
            path = await self._download_video_from_current_page(scene_index, output_dir)
            if path:
                return path

            # 4. Download button – đợi enabled rồi mới click (dùng deadline động)
            self.logger.info("  Doi Download button enabled...")
            fresh_dl = None
            while time.time() < deadline:
                btn_candidate = await self.page.query_selector("button[aria-label='Download']")
                if btn_candidate:
                    try:
                        if await btn_candidate.is_visible() and await btn_candidate.is_enabled():
                            fresh_dl = btn_candidate
                            break
                    except Exception:
                        pass
                await asyncio.sleep(1)

            if fresh_dl:
                path = await self._click_download_button(fresh_dl, output_dir, scene_index)
                if path:
                    return path

            # 5. Save button fallback
            path = await self._click_save_newest_card(scene_index, output_dir)
            if path:
                return path

            # 6. Image fallback (Grok đôi khi tạo ảnh thay vì video)
            path = await self._download_newest_image(scene_index, output_dir)
            if path:
                self.logger.warning(f"  Grok tao anh thay vi video (canh {scene_index})")
                return path

            self.logger.error(f"  Khong lay duoc file canh {scene_index}")
            return None

        finally:
            self.page.remove_listener("response", _on_api_response)

    async def _wait_generation_complete(
        self,
        timeout_ms: int,
        start_time: float = 0.0,
        api_progress: list | None = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """
        Event-driven: trả về True khi Grok generate xong.

        Cơ chế:
          - Chạy background task log trạng thái DOM thực tế mỗi 20s (không đoán mò)
          - wait_for_function poll DOM mỗi 1s → return ngay khi điều kiện thỏa
          - Điều kiện xong: Cancel/Stop biến mất VÀ video thực sự loaded (readyState>=3, duration>2) HOẶC Download button enabled
          - Điều kiện lỗi: trang hiện error → thoát sớm
        """
        _t0 = start_time if start_time else time.time()

        async def _status_reporter():
            """Log trạng thái DOM + API progress thực tế mỗi 20s."""
            while True:
                await asyncio.sleep(20)
                if self._stop_requested(should_stop):
                    break
                elapsed = int(time.time() - _t0)
                try:
                    state = await self.page.evaluate("""() => {
                        const cancelBtns = Array.from(document.querySelectorAll(
                            "button[aria-label='Cancel'], button[aria-label='Stop']"
                        ));
                        const hasCancel = cancelBtns.some(b => b.offsetParent !== null);
                        const dlBtnCheck = document.querySelector("button[aria-label='Download']");
                        const hasDownload = !!(dlBtnCheck && !dlBtnCheck.disabled);
                        const knownSrcs = window.__grokKnownSrcs || [];
                        const videos = Array.from(document.querySelectorAll('video'));
                        const hasRealVideo = videos.some(v => {
                            const s = v.src || '';
                            return s && !knownSrcs.includes(s) &&
                                   v.readyState >= 3 && isFinite(v.duration) && v.duration > 2;
                        });
                        const bodyText = (document.body?.innerText || '').substring(0, 500);
                        return { hasCancel, hasDownload, hasRealVideo, bodyText };
                    }""")
                    api_str = f" | API: {api_progress[-1]}" if api_progress else ""
                    if state.get('hasCancel'):
                        status = f"dang generate...{api_str}"
                    elif state.get('hasDownload') or state.get('hasRealVideo'):
                        status = "video san sang, cho download..."
                    else:
                        body = state.get('bodyText', '').lower()
                        if any(k in body for k in ['error', 'failed', 'went wrong', 'loi']):
                            status = f"co the bi loi!{api_str}"
                        else:
                            status = f"doi phan hoi tu trang...{api_str}"
                    self.logger.info(f"  [{elapsed:3d}s] Browser: {status}")
                except asyncio.CancelledError:
                    break
                except Exception:
                    break

        reporter = asyncio.create_task(_status_reporter())

        try:
            # Strategy 1: event-driven, poll DOM mỗi 1s
            wait_task = asyncio.create_task(self.page.wait_for_function(
                """() => {
                    const body = (document.body?.innerText || '').toLowerCase();
                    const hasError = ['something went wrong', 'generation failed',
                                      'try again', 'failed to generate'].some(e => body.includes(e));
                    if (hasError) return 'error';

                    const cancelBtns = document.querySelectorAll(
                        "button[aria-label='Cancel'], button[aria-label='Stop']"
                    );
                    const hasCancel = Array.from(cancelBtns).some(
                        b => b.offsetParent !== null
                    );
                    if (hasCancel) return false;

                    const knownSrcs = window.__grokKnownSrcs || [];
                    const hasRealVideo = window.__grokVideoDone === true ||
                        Array.from(document.querySelectorAll('video')).some(v => {
                            const s = v.src || '';
                            return s && !knownSrcs.includes(s) &&
                                   v.readyState >= 3 && isFinite(v.duration) && v.duration > 2;
                        });
                    const dlBtn = document.querySelector("button[aria-label='Download']");
                    const hasDownload = !!(dlBtn && !dlBtn.disabled && !dlBtn.hasAttribute('disabled'));
                    return hasRealVideo || hasDownload;
                }""",
                timeout=timeout_ms,
                polling=1000,
            ))
            tasks = {wait_task}
            stop_task = None
            if should_stop:
                async def _stop_watcher():
                    while not self._stop_requested(should_stop):
                        await asyncio.sleep(0.5)
                    return "stop"

                stop_task = asyncio.create_task(_stop_watcher())
                tasks.add(stop_task)

            done_tasks, pending_tasks = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            if stop_task and stop_task in done_tasks:
                wait_task.cancel()
                self.logger.warning("  Nhan lenh dung trong luc doi Grok")
                await self._cancel_current_generation()
                return False

            if stop_task:
                stop_task.cancel()
            for task in pending_tasks:
                task.cancel()
            result = await wait_task
            if str(result).lower() == "error":
                self.logger.warning("  Grok bao loi generation!")
                return False
            return True

        except asyncio.CancelledError:
            raise
        except Exception:
            pass

        finally:
            reporter.cancel()
            try:
                await reporter
            except asyncio.CancelledError:
                pass

        # Strategy 2: fallback – chỉ cần Download button visible
        try:
            dl_deadline = time.time() + min(timeout_ms / 1000, 30)
            dl_seen = False
            while time.time() < dl_deadline:
                if self._stop_requested(should_stop):
                    await self._cancel_current_generation()
                    return False
                dl_btn = await self.page.query_selector("button[aria-label='Download']")
                if dl_btn and await dl_btn.is_visible():
                    dl_seen = True
                    break
                await asyncio.sleep(1)
            if not dl_seen:
                return False
            await asyncio.sleep(0.5)
            if self._stop_requested(should_stop):
                await self._cancel_current_generation()
                return False
            cancel_els = await self.page.query_selector_all(
                "button[aria-label='Cancel'], button[aria-label='Stop']"
            )
            still_gen = False
            for el in cancel_els:
                try:
                    if await el.is_visible():
                        still_gen = True
                        break
                except Exception:
                    pass
            if not still_gen:
                return True
            remaining = max(5_000, timeout_ms - 30_000)
            hidden_deadline = time.time() + remaining / 1000
            hidden_ok = False
            while time.time() < hidden_deadline:
                if self._stop_requested(should_stop):
                    await self._cancel_current_generation()
                    return False
                cancel_els = await self.page.query_selector_all(
                    "button[aria-label='Cancel'], button[aria-label='Stop']"
                )
                visible_cancel = False
                for el in cancel_els:
                    try:
                        if await el.is_visible():
                            visible_cancel = True
                            break
                    except Exception:
                        pass
                if not visible_cancel:
                    hidden_ok = True
                    break
                await asyncio.sleep(1)
            return hidden_ok
        except Exception:
            pass

        return False

    async def _click_download_button(
        self, btn, output_dir: Path, idx: int
    ) -> Optional[Path]:
        """Click nút Download và capture file về.

        Xử lý 2 trường hợp:
          1. Click → download thẳng
          2. Click → dropdown → click option Download Video/mp4
        """
        try:
            # Re-query để tránh stale element sau khi Grok re-render
            fresh_btn = await self.page.query_selector("button[aria-label='Download']")
            if not fresh_btn or not await fresh_btn.is_visible():
                fresh_btn = btn
            async with self.page.expect_download(timeout=60_000) as dl_info:
                await fresh_btn.click(timeout=10_000)  # button đã enabled (caller đã check)
                # Chờ xem có dropdown không (0.8s)
                await asyncio.sleep(0.8)
                # Nếu xuất hiện menu → tìm option tải video
                menu_items = await self.page.query_selector_all(
                    "[role='menuitem'], [role='option'], [role='menu'] button, "
                    "[data-testid*='download'] button, ul[role='menu'] li"
                )
                for item in menu_items:
                    try:
                        if not await item.is_visible():
                            continue
                        text = (await item.text_content() or "").lower()
                        if any(k in text for k in ["video", "mp4", "download", "save"]):
                            self.logger.info(f"  Dropdown: click '{text.strip()[:30]}'")
                            await item.click()
                            break
                    except Exception:
                        pass
            dl = await dl_info.value
            ext = Path(dl.suggested_filename).suffix or ".mp4"
            save = output_dir / f"clip_{idx:03d}{ext}"
            await dl.save_as(str(save))
            if save.exists() and save.stat().st_size > 5000:
                return save
        except Exception as e:
            self.logger.warning(f"  Click download loi: {e}")
        return None

    async def _download_video_from_current_page(
        self, scene_index: int, output_dir: Path
    ) -> Optional[Path]:
        """
        Lấy video element có src hợp lệ từ trang hiện tại.
        Không filter theo width vì post page có thể có kích thước khác.
        """
        try:
            js = """() => {
                const vids = document.querySelectorAll('video');
                return Array.from(vids).map(v => {
                    const src = v.src || (v.querySelector('source') || {}).src || '';
                    return { src, ready: v.readyState >= 1, duration: v.duration || 0 };
                }).filter(v => v.src && v.src.length > 10);
            }"""
            videos = await self.page.evaluate(js)
            if not videos:
                return None

            # Ưu tiên video có duration (đã load metadata)
            videos.sort(key=lambda v: v.get("duration", 0), reverse=True)

            for vinfo in videos:
                src = vinfo["src"]
                if src.startswith("blob:"):
                    # Tìm đúng element theo src
                    js2 = f"""() => {{
                        for (const v of document.querySelectorAll('video')) {{
                            if (v.src === '{src}') return true;
                        }}
                        return false;
                    }}"""
                    found = await self.page.evaluate(js2)
                    video_el = await self.page.query_selector("video") if found else None
                    if video_el:
                        path = await self._save_blob_video(video_el, output_dir, scene_index)
                        if path:
                            return path
                elif src.startswith("http") and any(
                    ext in src.lower() for ext in [".mp4", ".webm", ".mov", "video", "media"]
                ):
                    path = await self._download_url(src, output_dir, scene_index, "mp4")
                    if path:
                        return path
        except Exception as e:
            self.logger.warning(f"  _download_video: {e}")
        return None

    # ─── Helpers: click radio / upload ───────────────────────────────────

    async def _click_radio_by_text(self, text: str, debug_on_miss: bool = True):
        """Tìm và click radio/button theo text hiển thị (exact → partial → text fallback)."""
        try:
            radios = await self.page.query_selector_all(
                "button[role='radio'], button[role='tab'], label[role='radio']"
            )
            text_lower = text.lower()
            # Exact match first, then partial
            for strict in (True, False):
                for r in radios:
                    t = (await r.text_content() or "").strip()
                    match = (t == text) if strict else (text_lower in t.lower())
                    if match and await r.is_visible():
                        await self.bezier_click_element(r)
                        self.logger.info(f"  Chon: {t}")
                        return True

            # Fallback: text-content scan toàn DOM + screenshot debug
            if debug_on_miss:
                self.logger.warning(f"  Radio '{text}' khong tim thay bang selector – thu fallback...")
            else:
                self.logger.info(f"  Radio '{text}' khong hien truc tiep – thu fallback...")
            ok = await self.find_and_click_by_text(
                text, timeout=3.0, screenshot_on_fail=debug_on_miss
            )
            if ok:
                self.logger.info(f"  Chon (fallback): '{text}'")
            return ok
        except Exception as e:
            self.logger.warning(f"  Loi click radio '{text}': {e}")
            return False

    async def _upload_images_imagine(self, paths: list[str]) -> bool:
        """Upload ảnh vào Grok Imagine qua nút Upload hoặc file input ẩn."""
        valid = [p for p in paths if p and Path(p).exists()]
        if not valid:
            return False

        # Cách 1: Dùng file input ẩn (thử tất cả file_inputs tìm được)
        file_inputs = await self.page.query_selector_all(_SEL["file_input"])
        for fi in file_inputs:
            try:
                await fi.set_input_files(valid)
                await asyncio.sleep(1.5)
                return True
            except Exception:
                pass

        # Cách 2: Click nút Upload → file chooser
        upload_btn = await self.page.query_selector(_SEL["upload_btn"])
        if upload_btn:
            try:
                async with self.page.expect_file_chooser(timeout=8000) as fc_info:
                    await upload_btn.click(force=True)
                fc = await fc_info.value
                await fc.set_files(valid)
                await asyncio.sleep(2)
                return True
            except Exception as e:
                self.logger.warning(f"  Upload click loi: {e} - Thu JS click...")
                try:
                    async with self.page.expect_file_chooser(timeout=6000) as fc_info:
                        await upload_btn.evaluate("el => el.click()")
                    fc = await fc_info.value
                    await fc.set_files(valid)
                    await asyncio.sleep(2)
                    return True
                except Exception as e2:
                    self.logger.warning(f"  Upload JS click loi: {e2}")

        return False

    # ─── Helpers: detect state ───────────────────────────────────────────

    async def _is_generating_imagine(self) -> bool:
        """Kiểm tra Grok Imagine đang generate (spinner / stop button)."""
        sels = [
            "button[aria-label='Stop']",
            ".animate-spin",
            "[data-generating]",
            "[aria-label='Cancel']",
            "button[aria-label*='top']",
        ]
        for sel in sels:
            try:
                el = await self.page.query_selector(sel)
                if el and await el.is_visible():
                    return True
            except Exception:
                pass
        return False

    # ─── Helpers: download ───────────────────────────────────────────────

    async def _download_newest_video(
        self, scene_index: int, output_dir: Path
    ) -> Optional[Path]:
        """Lấy video element mới nhất (cuối danh sách) và tải về."""
        try:
            # Lấy tất cả video elements
            videos = await self.page.query_selector_all("video")
            if not videos:
                return None

            # Lấy video đầu tiên (mới nhất, thường ở đầu trang)
            for video_el in videos:
                if not await video_el.is_visible():
                    continue
                src = await video_el.get_attribute("src") or ""
                if not src:
                    # Thử lấy từ source child
                    source = await video_el.query_selector("source")
                    if source:
                        src = await source.get_attribute("src") or ""

                if src.startswith("blob:"):
                    path = await self._save_blob_video(video_el, output_dir, scene_index)
                    if path:
                        return path
                elif src.startswith("http"):
                    path = await self._download_url(src, output_dir, scene_index, "mp4")
                    if path:
                        return path
        except Exception as e:
            self.logger.warning(f"  Download newest video loi: {e}")
        return None

    async def _click_save_newest_card(
        self, scene_index: int, output_dir: Path
    ) -> Optional[Path]:
        """Click Save button của card mới nhất để download."""
        try:
            save_btns = await self.page.query_selector_all(_SEL["save_btn"])
            if not save_btns:
                return None

            # Click Save button đầu tiên (card mới nhất ở đầu trang)
            for btn in save_btns:
                if not await btn.is_visible():
                    continue
                try:
                    async with self.page.expect_download(timeout=30_000) as dl_info:
                        await btn.click()
                    dl = await dl_info.value
                    ext = Path(dl.suggested_filename).suffix or ".mp4"
                    save = output_dir / f"clip_{scene_index:03d}{ext}"
                    await dl.save_as(str(save))
                    if save.exists() and save.stat().st_size > 1000:
                        return save
                except Exception:
                    # Nếu Save không trigger download, thử hover để thấy menu
                    try:
                        await btn.hover()
                        await asyncio.sleep(0.5)
                        # Tìm "Download" option trong dropdown
                        dl_option = await self.page.query_selector(
                            "a[download], [aria-label*='Download'], [aria-label*='ownload']"
                        )
                        if dl_option:
                            async with self.page.expect_download(timeout=30_000) as dl_info:
                                await dl_option.click()
                            dl = await dl_info.value
                            ext = Path(dl.suggested_filename).suffix or ".mp4"
                            save = output_dir / f"clip_{scene_index:03d}{ext}"
                            await dl.save_as(str(save))
                            if save.exists() and save.stat().st_size > 1000:
                                return save
                    except Exception:
                        pass
        except Exception as e:
            self.logger.warning(f"  Click save loi: {e}")
        return None

    async def _download_newest_image(
        self, scene_index: int, output_dir: Path
    ) -> Optional[Path]:
        """Fallback: tải ảnh thay vì video."""
        try:
            # Tìm ảnh được generate (không phải ảnh UI)
            img_sels = [
                "img[src*='blob']",
                "[data-testid*='generated'] img",
                "figure img",
                "main img[src]",
            ]
            for sel in img_sels:
                imgs = await self.page.query_selector_all(sel)
                for img in imgs:
                    if not await img.is_visible():
                        continue
                    src = await img.get_attribute("src") or ""
                    if not src:
                        continue
                    save = output_dir / f"clip_{scene_index:03d}.jpg"
                    if src.startswith("blob:"):
                        data_url = await self.page.evaluate("""
                        async (img) => {
                            const r = await fetch(img.src);
                            const b = await r.blob();
                            return new Promise(res => {
                                const rd = new FileReader();
                                rd.onload = () => res(rd.result);
                                rd.readAsDataURL(b);
                            });
                        }""", img)
                        if data_url and "," in data_url:
                            _, enc = data_url.split(",", 1)
                            save.write_bytes(base64.b64decode(enc))
                            return save
                    elif src.startswith("http"):
                        try:
                            urllib.request.urlretrieve(src, str(save))
                            return save
                        except Exception:
                            pass
        except Exception as e:
            self.logger.warning(f"  Download image loi: {e}")
        return None

    async def _save_blob_video(self, el, output_dir: Path, idx: int) -> Optional[Path]:
        save = output_dir / f"clip_{idx:03d}.mp4"
        try:
            data_url = await self.page.evaluate("""
            async (el) => {
                const src = el.src || (el.querySelector('source') || {}).src;
                if (!src) return null;
                const r = await fetch(src);
                const b = await r.blob();
                return new Promise(res => {
                    const rd = new FileReader();
                    rd.onload = () => res(rd.result);
                    rd.readAsDataURL(b);
                });
            }""", el)
            if data_url and "," in data_url:
                _, enc = data_url.split(",", 1)
                save.write_bytes(base64.b64decode(enc))
                if save.stat().st_size > 1000:
                    return save
        except Exception as e:
            self.logger.warning(f"  Blob video loi: {e}")
        return None

    async def _download_url(
        self, url: str, output_dir: Path, idx: int, ext: str
    ) -> Optional[Path]:
        save = output_dir / f"clip_{idx:03d}.{ext}"
        # Dùng browser context request (mang session cookies) → tránh 403
        try:
            resp = await self.page.context.request.get(url, timeout=60_000)
            if resp.ok:
                data = await resp.body()
                if len(data) > 1000:
                    save.write_bytes(data)
                    return save
        except Exception:
            pass
        # Fallback: urllib (không có cookies, sẽ 403 với URL cần auth)
        try:
            urllib.request.urlretrieve(url, str(save))
            if save.stat().st_size > 1000:
                return save
        except Exception as e:
            self.logger.warning(f"  Download URL loi: {e}")
        return None
