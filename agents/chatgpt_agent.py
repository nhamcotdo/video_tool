import asyncio
import json
import re
import time
from typing import Optional

import config
from agents.base_agent import BaseAgent
from utils.logger import GUILogger

# Tất cả selector có thể có của textarea ChatGPT
TEXTAREA_SELECTORS = [
    "#prompt-textarea",
    "div#prompt-textarea[contenteditable='true']",
    "div[contenteditable='true'][id='prompt-textarea']",
    "textarea[placeholder]",
    "div[contenteditable='true'][aria-label]",
    "div.ProseMirror[contenteditable='true']",
    "div[contenteditable='true'][data-lexical-editor]",
    "div[contenteditable='true']",
    "form textarea",
]

# Dấu hiệu CHƯA đăng nhập (landing page)
LOGGED_OUT_INDICATORS = [
    "a[href*='/auth/login']",
    "button[data-testid='login-button']",
    "a[data-testid*='login']",
    "button[aria-label*='Log in']",
    "[href*='accounts.google.com']",
    "text=Log in",
    "text=Sign up",
]

STOP_BTN_SELECTORS = [
    '[data-testid="stop-button"]',
    'button[aria-label*="Stop"]',
    'button[aria-label*="stop"]',
    'button[title*="Stop"]',
]

RESPONSE_SELECTORS = [
    '[data-message-author-role="assistant"]',
    '[data-testid*="assistant"]',
    'article[data-scroll-anchor]',
]


class ChatGPTAgent(BaseAgent):

    def __init__(self, logger: GUILogger, profile_name: str = "chatgpt"):
        super().__init__(logger, profile_name)

    async def ensure_logged_in(self) -> bool:
        self.logger.step("Mo ChatGPT...")

        try:
            await self.page.goto(
                config.CHATGPT_URL, wait_until="domcontentloaded", timeout=30000
            )
        except Exception as e:
            self.logger.warning(f"Trang ChatGPT load cham: {e}")

        await asyncio.sleep(4)

        # --- Kiem tra co dang nhap chua ---
        textarea = await self._find_textarea(timeout=5000)
        if textarea:
            self.logger.success("Da ket noi ChatGPT (dang nhap san)")
            return True

        # Chua dang nhap - hien thi huong dan va cho doi
        url = self.page.url
        title = await self.page.title()
        self.logger.warning(f"Chua dang nhap ChatGPT (URL: {url})")
        self.logger.info("=" * 48)
        self.logger.info(">>> HANH DONG: Dang nhap ChatGPT trong cua so")
        self.logger.info("    trinh duyet vua mo, roi quay lai day.")
        self.logger.info(">>> Tool se tu dong tiep tuc sau khi ban")
        self.logger.info("    dang nhap thanh cong (cho toi da 5 phut).")
        self.logger.info("=" * 48)

        # Cho doi textarea xuat hien (toi da 5 phut)
        textarea = await self._find_textarea(timeout=300000)
        if textarea:
            self.logger.success("Da dang nhap ChatGPT thanh cong!")
            return True

        self.logger.error("Het thoi gian cho dang nhap ChatGPT (5 phut).")
        self.logger.warning(f"URL cuoi: {self.page.url}")
        self.logger.warning(f"Title: {title}")
        return False

    async def generate_script(
        self,
        product_desc: str,
        character_desc: str,
        character_visual: str = "",
        scene_count: int = 4,
        scene_duration: int = 10,
    ) -> Optional[dict]:

        if not character_visual:
            character_visual = f"a young Vietnamese woman, {character_desc}"

        prompt = config.get_prompt("chatgpt_script_prompt").format(
            product_desc=product_desc,
            character_desc=character_desc,
            character_visual=character_visual,
            character_outfit="casual modern Vietnamese fashion",
            scene_count=scene_count,
            scene_duration=scene_duration,
            total_duration=scene_count * scene_duration,
        )

        self.logger.step("Dang gui yeu cau kich ban toi ChatGPT...")

        # Mo conversation moi (click New Chat thay vi navigate)
        opened_new = await self._open_new_chat()
        if not opened_new:
            # Fallback: navigate ve trang chu
            try:
                await self.page.goto(
                    config.CHATGPT_URL, wait_until="domcontentloaded", timeout=30000
                )
                await asyncio.sleep(3)
            except Exception as e:
                self.logger.warning(f"Khong navigate duoc: {e}")

        # Tim textarea
        textarea = await self._find_textarea(timeout=20000)
        if not textarea:
            self.logger.error("Khong tim thay o nhap ChatGPT de gui prompt")
            return None

        # Xoa noi dung cu va go prompt
        await textarea.click()
        await asyncio.sleep(0.3)
        await self.page.keyboard.press("Control+a")
        await asyncio.sleep(0.1)
        await self.page.keyboard.press("Delete")
        await asyncio.sleep(0.3)

        await self.human_type_element(textarea, prompt)
        await asyncio.sleep(1)

        # Gui tin nhan
        sent = await self._send_message()
        if not sent:
            self.logger.error("Khong gui duoc tin nhan den ChatGPT")
            return None

        self.logger.info("Da gui prompt, dang cho ChatGPT viet kich ban...")

        raw_response = await self._wait_for_complete_response()
        if not raw_response:
            self.logger.error("ChatGPT khong tra loi dung thoi han")
            return None

        self.logger.info(f"Nhan duoc {len(raw_response)} ky tu tu ChatGPT")

        script_data = self._parse_script_json(raw_response)
        if script_data:
            self.logger.success(
                f"Kich ban '{script_data.get('title', '?')}' san sang "
                f"({len(script_data.get('scenes', []))} canh)"
            )
        else:
            self.logger.error("Khong parse duoc JSON tu ChatGPT")
            self.logger.info(f"Noi dung nhan: {raw_response[:400]}...")

        return script_data

    # ─── Private helpers ──────────────────────────────────────────────────

    async def _find_textarea(self, timeout: int = 10000):
        """Quet selectors tung giay den khi tim thay textarea."""
        deadline = time.time() + timeout / 1000
        attempt = 0
        while time.time() < deadline:
            attempt += 1
            for sel in TEXTAREA_SELECTORS:
                try:
                    el = await self.page.query_selector(sel)
                    if el:
                        visible = await el.is_visible()
                        enabled = await el.is_enabled()
                        if visible and enabled:
                            self.logger.info(f"  Tim thay textarea: {sel}")
                            return el
                except Exception:
                    continue
            # Log moi 10 giay mot lan
            if attempt % 10 == 0:
                remaining = int(deadline - time.time())
                self.logger.info(f"  Van chua thay textarea... con {remaining}s")
            await asyncio.sleep(1)
        return None

    async def _open_new_chat(self) -> bool:
        """Click New Chat thay vi navigate full page."""
        new_chat_sels = [
            'a[href="/"]',
            'button[aria-label*="New chat"]',
            'a[data-testid*="new-chat"]',
            'nav a[href="/"]',
        ]
        for sel in new_chat_sels:
            try:
                el = await self.page.query_selector(sel)
                if el and await el.is_visible():
                    await el.click()
                    await asyncio.sleep(2)
                    return True
            except Exception:
                continue
        return False

    async def _send_message(self) -> bool:
        # Thu Enter truoc
        try:
            await self.page.keyboard.press("Enter")
            await asyncio.sleep(2)
            # Kiem tra stop button xuat hien = dang generate
            for sel in STOP_BTN_SELECTORS:
                if await self.page.query_selector(sel):
                    return True
        except Exception:
            pass

        # Thu click nut Send
        send_sels = [
            '[data-testid="send-button"]',
            'button[aria-label*="Send"]',
            'button[aria-label*="send"]',
            'button[type="submit"]',
        ]
        for sel in send_sels:
            try:
                btn = await self.page.query_selector(sel)
                if btn and await btn.is_enabled():
                    await btn.click()
                    await asyncio.sleep(2)
                    return True
            except Exception:
                continue

        # Neu khong co stop btn, van coi nhu da gui
        return True

    async def _wait_for_complete_response(self) -> Optional[str]:
        deadline = time.time() + config.CHATGPT_TIMEOUT

        # Cho stop button xuat hien
        for _ in range(15):
            await asyncio.sleep(1)
            for sel in STOP_BTN_SELECTORS:
                if await self.page.query_selector(sel):
                    break
            else:
                continue
            break

        # Cho stop button mat di (xong)
        while time.time() < deadline:
            any_stop = any(
                [await self.page.query_selector(sel) for sel in STOP_BTN_SELECTORS]
            )
            if not any_stop:
                break
            await asyncio.sleep(1.5)

        await asyncio.sleep(2)

        # Lay text response cuoi
        for sel in RESPONSE_SELECTORS:
            try:
                blocks = await self.page.query_selector_all(sel)
                if blocks:
                    text = await blocks[-1].inner_text()
                    if text and len(text) > 10:
                        return text.strip()
            except Exception:
                continue

        # Fallback: quet body tim JSON
        try:
            body = await self.page.inner_text("body")
            m = re.search(r'(\{[\s\S]*?"scenes"[\s\S]*?\})', body)
            if m:
                return m.group(1)
        except Exception:
            pass

        return None

    def _parse_script_json(self, raw_text: str) -> Optional[dict]:
        patterns = [
            r"```json\s*([\s\S]*?)\s*```",
            r"```\s*([\s\S]*?)\s*```",
            r'(\{[\s\S]*?"scenes"[\s\S]*?\})',
        ]
        for pattern in patterns:
            m = re.search(pattern, raw_text)
            if m:
                try:
                    data = json.loads(m.group(1).strip())
                    if "scenes" in data and isinstance(data["scenes"], list) and data["scenes"]:
                        return data
                except json.JSONDecodeError:
                    continue
        try:
            data = json.loads(raw_text.strip())
            if "scenes" in data:
                return data
        except Exception:
            pass
        return None
