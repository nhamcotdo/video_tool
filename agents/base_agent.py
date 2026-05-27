"""
BaseAgent – Anti-detection stack:

  Chế độ A – CDP (khi chọn Chrome Profile):
    Chrome khởi động độc lập (subprocess) KHÔNG có automation flags.
    navigator.webdriver = undefined tự nhiên (Chrome không set nó trừ khi có --enable-automation).
    Playwright kết nối ngược qua CDP; rebrowser patch Runtime.Enable để Cloudflare không biết.
    → Fingerprint 100% giống Chrome thật của người dùng.

  Chế độ B – Playwright launch (không chọn Chrome Profile):
    Layer 1: rebrowser-playwright (patch Runtime.Enable CDP)
    Layer 2: patchright (fallback)
    Layer 3: playwright thuần (last resort)
    Layer 4: Stealth JS (fingerprint consistency)
    Layer 5: Bezier mouse movement
    Layer 6: Human timing với normal distribution
    Layer 7: Warmup navigation
"""
import asyncio
import math
import random
import socket
import subprocess
import time
from pathlib import Path
from typing import Optional, Tuple

import config
from utils.logger import GUILogger

# ── Layer 1 & 2: Chọn driver tốt nhất available ──────────────────────────────
try:
    from rebrowser_playwright.async_api import async_playwright as _make_pw
    _DRIVER = "rebrowser"          # Patch Runtime.Enable – tốt nhất vs Cloudflare
except ImportError:
    try:
        from patchright.async_api import async_playwright as _make_pw
        _DRIVER = "patchright"     # CDP-level patches
    except ImportError:
        from playwright.async_api import async_playwright as _make_pw
        _DRIVER = "playwright"     # Fallback

# ── Layer 4: Stealth JS đầy đủ ───────────────────────────────────────────────
_STEALTH_JS = r"""
(function() {
  'use strict';

  /* --- 1. navigator.webdriver ------------------------------------------- */
  try {
    Object.defineProperty(navigator, 'webdriver',
      { get: () => undefined, configurable: true });
    delete navigator.__proto__.webdriver;
  } catch(e) {}

  /* --- 2. Plugins giống Chrome thật ------------------------------------- */
  try {
    const _plugins = [
      { name:'Chrome PDF Plugin',  filename:'internal-pdf-viewer',         description:'Portable Document Format', length:1 },
      { name:'Chrome PDF Viewer',  filename:'mhjfbmdgcfjbbpaeojofohoefgiehjai', description:'', length:1 },
      { name:'Native Client',      filename:'internal-nacl-plugin',         description:'', length:2 },
    ];
    Object.defineProperty(navigator, 'plugins', {
      get: () => { const a = [..._plugins]; Object.setPrototypeOf(a, PluginArray.prototype); return a; }
    });
    Object.defineProperty(navigator, 'mimeTypes', {
      get: () => { const a = []; Object.setPrototypeOf(a, MimeTypeArray.prototype); return a; }
    });
  } catch(e) {}

  /* --- 3. Languages ----------------------------------------------------- */
  try {
    Object.defineProperty(navigator, 'languages',
      { get: () => Object.freeze(['vi-VN', 'vi', 'en-US', 'en']) });
  } catch(e) {}

  /* --- 4. chrome.runtime đầy đủ (Cloudflare Turnstile kiểm tra kỹ) ------ */
  try {
    const _runtime = {
      id: undefined,
      connect:        () => ({ postMessage: ()=>{}, onMessage: { addListener:()=>{} }, disconnect:()=>{} }),
      sendMessage:    () => {},
      onMessage:      { addListener:()=>{}, removeListener:()=>{}, hasListeners:()=>false },
      onConnect:      { addListener:()=>{}, removeListener:()=>{}  },
      getPlatformInfo:() => Promise.resolve({ os:'win', arch:'x86-64', nacl_arch:'x86-64' }),
      getManifest:    () => ({ version:'1.0.0' }),
      PlatformOs:     { MAC:'mac', WIN:'win', LINUX:'linux', ANDROID:'android', CROS:'cros', OPENBSD:'openbsd' },
    };
    window.chrome = Object.assign(window.chrome || {}, {
      runtime:    _runtime,
      app:        { isInstalled:false, InstallState:{ DISABLED:'disabled', INSTALLED:'installed', NOT_INSTALLED:'not_installed' } },
      loadTimes: () => ({ commitLoadTime: Date.now()/1000 - 0.3, connectionInfo:'h2', finishDocumentLoadTime: Date.now()/1000, finishLoadTime: Date.now()/1000, firstPaintAfterLoadTime:0, firstPaintTime: Date.now()/1000 - 0.1, navigationType:'Other', npnNegotiatedProtocol:'h3', requestTime: Date.now()/1000 - 0.5, startLoadTime: Date.now()/1000 - 0.5, wasAlternateProtocolAvailable:false, wasFetchedViaSpdy:true, wasNpnNegotiated:true }),
      csi:       () => ({ onloadT: Date.now(), pageT: 1200 + Math.random()*400, startE: Date.now()-2000, tran: 15 }),
    });
  } catch(e) {}

  /* --- 5. userAgentData (Cloudflare Turnstile quan trọng) --------------- */
  try {
    const _uad = {
      brands: [
        { brand: 'Not/A)Brand',   version: '8'   },
        { brand: 'Chromium',       version: '147' },
        { brand: 'Google Chrome',  version: '147' },
      ],
      mobile: false,
      platform: 'Windows',
      toJSON: function() { return { brands:[...this.brands], mobile:false, platform:'Windows' }; },
      getHighEntropyValues: async (hints) => ({
        architecture:    'x86',
        bitness:         '64',
        brands:          [{ brand:'Chromium', version:'147' }, { brand:'Google Chrome', version:'147' }],
        fullVersionList: [{ brand:'Not/A)Brand', version:'8.0.0.0' }, { brand:'Chromium', version:'147.0.7727.139' }, { brand:'Google Chrome', version:'147.0.7727.139' }],
        mobile:          false,
        model:           '',
        platform:        'Windows',
        platformVersion: '15.0.0',
        uaFullVersion:   '147.0.7727.139',
        wow64:           false,
      }),
    };
    Object.defineProperty(navigator, 'userAgentData', { get: () => _uad, configurable: true });
  } catch(e) {}

  /* --- 6. Permissions API ----------------------------------------------- */
  try {
    const _q = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = (p) =>
      p.name === 'notifications'
        ? Promise.resolve({ state: (typeof Notification !== 'undefined' ? Notification.permission : 'default'), onchange: null })
        : _q(p);
  } catch(e) {}

  /* --- 7. WebGL vendor/renderer nhất quán ------------------------------ */
  try {
    const _patchWebGL = (ctx) => {
      const _gp = ctx.getParameter.bind(ctx);
      ctx.getParameter = (p) => {
        if (p === 37445) return 'Google Inc. (Intel)';
        if (p === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)';
        return _gp(p);
      };
    };
    const _origGetCtx = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(type, ...args) {
      const ctx = _origGetCtx.call(this, type, ...args);
      if (ctx && (type === 'webgl' || type === 'webgl2' || type === 'experimental-webgl')) {
        _patchWebGL(ctx);
      }
      return ctx;
    };
  } catch(e) {}

  /* --- 8. AudioContext fingerprint nhất quán ---------------------------- */
  try {
    const _OrigAudio = window.AudioContext || window.webkitAudioContext;
    if (_OrigAudio) {
      const _origCreateOsc = _OrigAudio.prototype.createOscillator;
      // AudioContext latency/sampleRate nhất quán
      Object.defineProperty(_OrigAudio.prototype, 'baseLatency', { get: () => 0.005333333333333333 });
    }
  } catch(e) {}

  /* --- 9. Hardware props nhất quán -------------------------------------- */
  try {
    Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
    Object.defineProperty(navigator, 'deviceMemory',        { get: () => 8 });
    Object.defineProperty(screen,    'colorDepth',          { get: () => 24 });
    Object.defineProperty(screen,    'pixelDepth',          { get: () => 24 });
  } catch(e) {}

  /* --- 10. Connection info ----------------------------------------------- */
  try {
    if (navigator.connection) {
      Object.defineProperty(navigator.connection, 'rtt',           { get: () => 50  });
      Object.defineProperty(navigator.connection, 'downlink',      { get: () => 10  });
      Object.defineProperty(navigator.connection, 'effectiveType', { get: () => '4g' });
      Object.defineProperty(navigator.connection, 'saveData',      { get: () => false });
    }
  } catch(e) {}

  /* --- 11. Xóa mọi automation fingerprint ------------------------------- */
  ['__playwright', '__pw_manual', '__webdriver_script_fn', '__driver_evaluate',
   '__webdriver_unwrapped', '__selenium_evaluate', '__fxdriver_evaluate',
   '_Selenium_IDE_Recorder', 'callSelenium', '__webdriverFunc', 'domAutomation',
   'domAutomationController', '__nightmare', '_phantom',
  ].forEach(k => { try { delete window[k]; } catch(e) {} });

  /* --- 12. iframe stealth (Turnstile chạy trong iframe) ----------------- */
  try {
    const _origCreateElem = document.createElement.bind(document);
    document.createElement = function(tag, opts) {
      const el = _origCreateElem(tag, opts);
      if (tag.toLowerCase() === 'iframe') {
        Object.defineProperty(el, 'contentWindow', {
          get() {
            const cw = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentWindow').get.call(this);
            return cw;
          }
        });
      }
      return el;
    };
  } catch(e) {}

})();
"""

# Warmup sites: visit trước khi vào Grok để build session trust
_WARMUP_SITES = [
    "https://www.google.com/search?q=grok+ai",
    "https://x.com",
]

REAL_BROWSER_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium"
]


def _find_real_browser() -> Optional[str]:
    import os
    u = os.environ.get("USERNAME", "")
    paths = REAL_BROWSER_PATHS + [
        rf"C:\Users\{u}\AppData\Local\Google\Chrome\Application\chrome.exe"
    ]
    for p in paths:
        if Path(p).exists():
            return p
    return None


# ── Layer 5 & 6: Bezier mouse + human timing ─────────────────────────────────

def _cubic_bezier(t: float, p0, p1, p2, p3) -> Tuple[float, float]:
    """Cubic Bezier interpolation."""
    mt = 1 - t
    x = mt**3*p0[0] + 3*mt**2*t*p1[0] + 3*mt*t**2*p2[0] + t**3*p3[0]
    y = mt**3*p0[1] + 3*mt**2*t*p1[1] + 3*mt*t**2*p2[1] + t**3*p3[1]
    return x, y


def _human_delay(mean: float, std_ratio: float = 0.25) -> float:
    """Normal distribution delay – trông tự nhiên hơn uniform random."""
    std = mean * std_ratio
    delay = random.gauss(mean, std)
    return max(0.05, min(delay, mean * 3))


_CDP_PORT = 9222   # Cổng Chrome remote debugging


def _is_port_open(port: int) -> bool:
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.8)
        s.close()
        return True
    except OSError:
        return False


class BaseAgent:
    def __init__(
        self,
        logger: GUILogger,
        profile_name: str = "default",
        chrome_profile: str = None,
        connect_existing: bool = False,   # Kết nối Chrome đang mở sẵn
    ):
        self.logger = logger
        self._chrome_profile  = chrome_profile
        self._connect_existing = connect_existing
        self._chrome_proc: Optional[subprocess.Popen] = None

        if chrome_profile or connect_existing:
            self.profile_dir = config.BROWSER_DATA_DIR / "chrome_sync"
        else:
            self.profile_dir = config.BROWSER_DATA_DIR / profile_name

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw      = None
        self._context = None
        self._page    = None
        self._exe     = None
        self._cur_pos = (683, 384)

    # ── Start / Stop ─────────────────────────────────────────────────────

    async def start(self):
        self._pw  = await _make_pw().start()
        self._exe = _find_real_browser()

        if self._connect_existing:
            await self._connect_to_existing_chrome()
        elif self._chrome_profile:
            await self._start_cdp_mode()
        else:
            await self._start_playwright_mode()

    async def _connect_to_existing_chrome(self):
        """
        CHẾ ĐỘ C – Kết nối vào Chrome đang mở sẵn:
          Người dùng đã mở Chrome bằng mo_chrome_debug.bat (--remote-debugging-port=9222).
          Tool gắn vào phiên đó, mở tab mới → Chrome trông y hệt người dùng đang dùng.
          Không cần sync cookies, không cần đóng Chrome, không cần cấu hình gì thêm.
        """
        if not _is_port_open(_CDP_PORT):
            raise RuntimeError(
                f"Chrome chua mo tren port {_CDP_PORT}.\n"
                f"Hay chay 'mo_chrome_debug.bat' truoc roi bam BAT DAU lai."
            )

        self.logger.info(f"Ket noi vao Chrome dang mo (port {_CDP_PORT})...")
        try:
            browser = await self._pw.chromium.connect_over_cdp(
                f"http://127.0.0.1:{_CDP_PORT}"
            )
        except Exception as e:
            raise RuntimeError(f"Ket noi CDP that bai: {e}")

        # Dung context mac dinh cua Chrome (co toan bo cookies, session)
        if browser.contexts:
            self._context = browser.contexts[0]
        else:
            self._context = await browser.new_context(
                locale="vi-VN", timezone_id="Asia/Ho_Chi_Minh"
            )

        # Inject stealth JS vao cac tab tuong lai
        await self._context.add_init_script(_STEALTH_JS)

        # Mo tab MOI cho automation (khong can dung tab hien tai cua user)
        self._page = await self._context.new_page()

        # Kiem tra ket noi
        ver = await self._page.evaluate("navigator.userAgent")
        self.logger.success(
            f"Da ket noi Chrome! UA: {ver[:60]}... | Driver: {_DRIVER}"
        )

    async def _start_cdp_mode(self):
        """
        CHẾ ĐỘ A – Chrome Profile thật qua CDP:
          1. Sync cookies từ Chrome profile thật
          2. Khởi Chrome.exe với --remote-debugging-port, KHÔNG có automation flags
          3. Playwright kết nối ngược qua CDP
          → Chrome trông y hệt Chrome thường, Cloudflare không phát hiện được
        """
        # 1. Sync cookies
        self.logger.info(f"Dong bo Chrome profile '{self._chrome_profile}'...")
        ok, msg = config.sync_chrome_profile(self._chrome_profile, self.profile_dir)
        if ok:
            self.logger.success(f"  {msg}")
        else:
            self.logger.warning(f"  {msg}")

        if not self._exe:
            raise RuntimeError("Khong tim thay Chrome.exe tren may")

        # 2. Tat Chrome cu tren cong nay neu co (tranh conflict)
        if _is_port_open(_CDP_PORT):
            self.logger.info(f"  Port {_CDP_PORT} da mo – ket noi vao Chrome hien co")
        else:
            # Khoi dong Chrome MOI voi debugging port – KHONG co automation flags
            chrome_args = [
                self._exe,
                f"--remote-debugging-port={_CDP_PORT}",
                f"--user-data-dir={self.profile_dir}",
                "--profile-directory=Default",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-infobars",
                "--start-maximized",
                "--disable-notifications",
                # QUAN TRONG: KHONG co --enable-automation, KHONG co --disable-blink-features
                # Chrome khoi dong nhu Chrome binh thuong, navigator.webdriver = undefined tu nhien
            ]
            self.logger.info(f"Khoi dong Chrome CDP (port {_CDP_PORT})...")
            self._chrome_proc = subprocess.Popen(
                chrome_args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Doi Chrome san sang (toi da 15 giay)
            for _ in range(30):
                await asyncio.sleep(0.5)
                if _is_port_open(_CDP_PORT):
                    break
            else:
                raise RuntimeError(f"Chrome khong khoi dong duoc tren port {_CDP_PORT}")
            await asyncio.sleep(1.5)  # Doi them cho Chrome on dinh

        # 3. Ket noi CDP
        self.logger.info(f"Ket noi CDP vao Chrome...")
        try:
            browser = await self._pw.chromium.connect_over_cdp(
                f"http://127.0.0.1:{_CDP_PORT}",
                slow_mo=0,
            )
        except Exception as e:
            raise RuntimeError(f"Khong ket noi duoc CDP: {e}")

        # 4. Lay context mac dinh (co cookies cua profile)
        if browser.contexts:
            self._context = browser.contexts[0]
        else:
            self._context = await browser.new_context(
                locale="vi-VN",
                timezone_id="Asia/Ho_Chi_Minh",
            )

        # Inject stealth vao cac trang tuong lai
        await self._context.add_init_script(_STEALTH_JS)

        # Tao tab moi (sach, stealth da duoc inject truoc khi navigate)
        self._page = await self._context.new_page()
        self.logger.success(
            f"Chrome CDP san sang | Driver: {_DRIVER} | Profile: {self._chrome_profile}"
        )

    async def _start_playwright_mode(self):
        """
        CHẾ ĐỘ B – Playwright launch thông thường (không có Chrome profile).
        Dùng rebrowser/patchright để giảm detection.
        """
        driver_name = Path(self._exe).name if self._exe else "Chromium"
        self.logger.info(f"Driver: {_DRIVER} | Browser: {driver_name} | Mode: Tool profile")

        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-features=AutomationControlled,ChromeWhatsNewUI",
            "--no-first-run", "--no-default-browser-check",
            "--disable-infobars",
            "--disable-notifications",
        ]

        vp = getattr(config, "GROK_BROWSER_VIEWPORT", {"width": 430, "height": 932})
        win_pos = getattr(config, "GROK_BROWSER_POSITION", {"left": 30, "top": 30})
        launch_args += [
            f"--window-size={vp['width']},{vp['height']}",
            f"--window-position={win_pos['left']},{win_pos['top']}",
        ]
        kwargs = dict(
            user_data_dir       = str(self.profile_dir),
            headless            = False,
            args                = launch_args,
            viewport            = vp,
            locale              = "vi-VN",
            timezone_id         = "Asia/Ho_Chi_Minh",
            user_agent          = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/147.0.0.0 Safari/537.36"
            ),
            ignore_https_errors = True,
        )
        if self._exe:
            kwargs["executable_path"] = self._exe
        if _DRIVER == "rebrowser":
            kwargs["chromium_sandbox"] = False

        self._context = await self._pw.chromium.launch_persistent_context(**kwargs)
        await self._context.add_init_script(_STEALTH_JS)

        self._page = (self._context.pages[0]
                      if self._context.pages
                      else await self._context.new_page())
        try:
            await self._page.evaluate(_STEALTH_JS)
        except Exception:
            pass

    async def stop(self):
        # Dong page va context
        for coro in [
            self._context.close() if self._context else None,
            self._pw.stop()       if self._pw       else None,
        ]:
            if coro:
                try:
                    await coro
                except Exception:
                    pass
        # Trong CDP mode: tat Chrome process da khoi dong
        if self._chrome_proc:
            try:
                self._chrome_proc.terminate()
                self._chrome_proc.wait(timeout=5)
            except Exception:
                pass
            self._chrome_proc = None

    @property
    def page(self):
        if not self._page:
            raise RuntimeError("Chua goi start()")
        return self._page

    # ── Screenshot debug ──────────────────────────────────────────────────

    async def save_debug_screenshot(self, label: str = "debug") -> Optional[Path]:
        """
        Chụp màn hình browser và lưu vào thư mục debug/.
        Gọi khi selector không tìm thấy để kiểm tra UI trực quan.
        Trả về đường dẫn file ảnh hoặc None nếu lỗi.
        """
        try:
            debug_dir = config.BASE_DIR / "debug_screenshots"
            debug_dir.mkdir(exist_ok=True)
            import time as _time
            ts = int(_time.time())
            import re
            safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label).strip("._")[:40] or "debug"
            out = debug_dir / f"{ts}_{safe_label}.png"
            await self._page.screenshot(path=str(out), full_page=False)
            self.logger.info(f"  [Screenshot] {out.name}")
            return out
        except Exception as e:
            self.logger.warning(f"  [Screenshot] Loi: {e}")
            return None

    async def find_and_click_by_text(
        self, text: str, timeout: float = 5.0, screenshot_on_fail: bool = True
    ) -> bool:
        """
        Tìm và click element bằng text content (fallback khi DOM selector không hoạt động).
        Chiến lược:
          1. Playwright getByText (nhanh, tin cậy nhất)
          2. JS querySelector all + text match + click
          3. Chụp screenshot và log để debug
        """
        deadline = time.time() + timeout

        # Strategy 1: Playwright locator
        try:
            loc = self._page.get_by_text(text, exact=False)
            if await loc.count() > 0:
                await loc.first.click(timeout=5000)
                return True
        except Exception:
            pass

        # Strategy 2: JS full-DOM scan
        try:
            clicked = await self._page.evaluate("""(searchText) => {
                const clickableSelector = [
                    'button', 'label', 'a',
                    '[role="button"]', '[role="radio"]', '[role="option"]',
                    '[role="menuitem"]', '[tabindex]:not([tabindex="-1"])'
                ].join(',');
                const isVisible = (el) => {
                    if (!el) return false;
                    const r = el.getBoundingClientRect();
                    const s = window.getComputedStyle(el);
                    return r.width > 0 && r.height > 0 &&
                           s.visibility !== 'hidden' && s.display !== 'none';
                };
                const walker = document.createTreeWalker(
                    document.body, NodeFilter.SHOW_TEXT, null, false
                );
                let node;
                while ((node = walker.nextNode())) {
                    if (node.textContent.toLowerCase().includes(searchText.toLowerCase())) {
                        const el = node.parentElement?.closest(clickableSelector) || node.parentElement;
                        if (isVisible(el)) {
                            el.click();
                            return true;
                        }
                    }
                }
                return false;
            }""", text)
            if clicked:
                return True
        except Exception:
            pass

        if screenshot_on_fail:
            await self.save_debug_screenshot(f"not_found_{text[:20]}")
        return False

    # ── Cookie injection ─────────────────────────────────────────────────

    async def inject_cookies(self, cookies: list[dict]) -> int:
        """
        Inject cookies vào context trước khi navigate.
        Đặc biệt quan trọng: cf_clearance (Cloudflare bypass) + sso (Grok login).
        Trả về số cookie inject thành công.
        """
        if not cookies or not self._context:
            return 0
        ok = 0
        for c in cookies:
            try:
                await self._context.add_cookies([c])
                ok += 1
            except Exception:
                pass
        if ok:
            self.logger.info(f"  Inject {ok}/{len(cookies)} cookies thanh cong")
        return ok

    # ── Layer 7: Warmup navigation ────────────────────────────────────────

    async def do_warmup(self, target_domain: str = "grok.com"):
        """
        Duyệt 1-2 trang thông thường trước khi vào target.
        Xây dựng session history, làm Cloudflare tin tưởng hơn.
        """
        warmup = [s for s in _WARMUP_SITES if target_domain not in s]
        if not warmup:
            return
        site = random.choice(warmup)
        try:
            self.logger.info(f"Warmup: {site[:40]}...")
            await self._page.goto(site, wait_until="domcontentloaded", timeout=15000)
            await self._human_idle(2, 4)   # scroll + di chuột
        except Exception:
            pass

    async def _human_idle(self, min_s: float = 1.5, max_s: float = 4.0):
        """Mô phỏng idle: di chuột nhẹ + scroll nhỏ."""
        end = time.time() + random.uniform(min_s, max_s)
        while time.time() < end:
            # Di chuột ngẫu nhiên theo Bezier
            tx = random.randint(200, 1100)
            ty = random.randint(100, 650)
            await self.bezier_move(tx, ty, duration_ms=random.randint(400, 900))
            # Scroll nhỏ đôi khi
            if random.random() < 0.4:
                await self._page.mouse.wheel(0, random.choice([-80, 80, 120, -120]))
            await asyncio.sleep(_human_delay(0.4))

    # ── Layer 5: Bezier mouse movement ────────────────────────────────────

    async def bezier_move(self, tx: int, ty: int, duration_ms: int = 600):
        """
        Di chuyển chuột theo đường cong Bezier bậc 3.
        Tốc độ chậm đầu-cuối, nhanh giữa (Fitts's Law).
        """
        sx, sy = self._cur_pos
        steps = max(20, duration_ms // 15)

        # Random control points (tạo đường cong tự nhiên)
        cp1 = (sx + (tx - sx) * 0.25 + random.randint(-60, 60),
               sy + (ty - sy) * 0.25 + random.randint(-40, 40))
        cp2 = (sx + (tx - sx) * 0.75 + random.randint(-60, 60),
               sy + (ty - sy) * 0.75 + random.randint(-40, 40))

        for i in range(steps + 1):
            t = i / steps
            # Ease-in-out: chậm đầu cuối, nhanh giữa
            t_eased = t * t * (3 - 2 * t)
            x, y = _cubic_bezier(t_eased, (sx, sy), cp1, cp2, (tx, ty))

            # Thêm jitter nhỏ (tay người không đi thẳng hoàn toàn)
            jx = random.gauss(0, 0.8)
            jy = random.gauss(0, 0.8)

            await self._page.mouse.move(x + jx, y + jy)

            # Tốc độ: nhanh ở giữa (sin curve), chậm 2 đầu
            speed_factor = 0.5 + 0.5 * math.sin(math.pi * t)
            base_delay = duration_ms / steps / 1000
            await asyncio.sleep(base_delay * (1.5 - speed_factor))

        self._cur_pos = (tx, ty)

    async def bezier_click(self, x: int, y: int):
        """Di chuột đến (x,y) theo Bezier rồi click."""
        await self.bezier_move(x, y, duration_ms=random.randint(300, 700))
        await asyncio.sleep(_human_delay(0.12))
        await self._page.mouse.down()
        await asyncio.sleep(_human_delay(0.08))
        await self._page.mouse.up()

    async def bezier_click_element(self, element):
        """Click một element bằng Bezier move, với fallback khi overlay chặn."""
        try:
            box = await element.bounding_box()
            if box:
                cx = box["x"] + box["width"]  * random.uniform(0.3, 0.7)
                cy = box["y"] + box["height"] * random.uniform(0.3, 0.7)
                await self.bezier_click(int(cx), int(cy))
                return
        except Exception:
            pass
        # Fallback 1: standard click (Playwright với retry tự động)
        try:
            await element.click(timeout=4000)
            return
        except Exception as e:
            _err = str(e).lower()
            if "intercepts pointer" not in _err and "intercept" not in _err:
                # Lỗi khác (không phải overlay chặn) → re-raise
                pass
        # Fallback 2: force click – bypass pointer-event interception
        try:
            await element.click(force=True, timeout=3000)
            return
        except Exception:
            pass
        # Fallback 3: JS dispatchEvent – click trực tiếp trên element
        try:
            await element.dispatch_event("click")
        except Exception:
            pass

    # ── Layer 6: Human typing ─────────────────────────────────────────────

    async def human_type(self, selector: str, text: str):
        el = await self.page.wait_for_selector(selector, timeout=15000)
        await self.bezier_click_element(el)
        await asyncio.sleep(_human_delay(0.3))
        await self._type_text(text)

    async def human_type_element(self, element, text: str):
        await self.bezier_click_element(element)
        await asyncio.sleep(_human_delay(0.25))
        await self._type_text(text)

    async def _type_text(self, text: str):
        """Gõ text với tốc độ ngẫu nhiên theo normal distribution."""
        words = text.split(" ")
        for wi, word in enumerate(words):
            for ch in word:
                await self._page.keyboard.type(ch)
                # Tốc độ gõ: ~50-80 WPM, normal distribution
                await asyncio.sleep(_human_delay(0.07, 0.35))

                # Đôi khi dừng lại "nghĩ" (3% xác suất)
                if random.random() < 0.03:
                    await asyncio.sleep(_human_delay(0.5))

            if wi < len(words) - 1:
                await self._page.keyboard.type(" ")
                # Dừng lâu hơn giữa các từ (~5% xác suất)
                if random.random() < 0.05:
                    await asyncio.sleep(_human_delay(0.3))

    # ── Cloudflare detection ──────────────────────────────────────────────

    async def is_cloudflare_blocking(self) -> bool:
        try:
            title = (await self._page.title()).lower()
            text  = (await self._page.inner_text("body"))[:600].lower()
            
            # Use highly specific phrases to avoid false positives on common words like "checking" or "verifying"
            matched_title_kw = next((kw for kw in [
                "just a moment", 
                "checking your browser", 
                "verifying you are human",
                "attention required"
            ] if kw in title), None)
            
            # Use highly specific strings unique to Cloudflare challenge pages
            matched_text_kw = next((kw for kw in [
                "xác minh bạn là người",
                "verify you are human",
                "checking if the site connection is secure",
                "enable javascript and cookies to continue",
                "cloudflare ray id",
                "ray id:"
            ] if kw in text), None)
            
            if matched_title_kw or matched_text_kw:
                self.logger.info(f"[Debug CF] Triggered! Title matched: {matched_title_kw} (Title: '{title}'), Text matched: {matched_text_kw} (Text snippet: '{text[:200]}...')")
                return True
            return False
        except Exception as e:
            self.logger.warning(f"[Debug CF] Error in detection: {e}")
            return False

    async def wait_cloudflare_pass(self, timeout: int = 180) -> bool:
        deadline = time.time() + timeout
        notified = False
        while time.time() < deadline:
            await asyncio.sleep(2)
            if not await self.is_cloudflare_blocking():
                if notified:
                    self.logger.success("Da vuot qua Cloudflare!")
                return True
            if not notified:
                self.logger.warning("=" * 48)
                self.logger.warning("Cloudflare challenge xuat hien!")
                self.logger.warning(">>> Click 'Toi la nguoi' trong trinh duyet")
                self.logger.warning(">>> Tool tu dong tiep sau khi xac minh")
                self.logger.warning("=" * 48)
                notified = True
        return False

    # ── Generic helpers ───────────────────────────────────────────────────

    async def safe_click(self, selector: str, timeout: int = 10000):
        el = await self._page.wait_for_selector(selector, timeout=timeout)
        await self.bezier_click_element(el)

    async def random_delay(self, min_s: float = None, max_s: float = None):
        lo = min_s if min_s is not None else config.MIN_ACTION_DELAY
        hi = max_s if max_s is not None else config.MAX_ACTION_DELAY
        await asyncio.sleep(_human_delay((lo + hi) / 2))

    async def wait_for_any(self, selectors: list, timeout: int = 30000) -> Optional[str]:
        deadline = time.time() + timeout / 1000
        while time.time() < deadline:
            for sel in selectors:
                try:
                    if await self._page.query_selector(sel):
                        return sel
                except Exception:
                    pass
            await asyncio.sleep(1)
        return None

    # ── Deprecated alias ─────────────────────────────────────────────────

    async def human_mouse_warmup(self):
        await self._human_idle(1, 2.5)
