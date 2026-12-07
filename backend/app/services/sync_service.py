from __future__ import annotations

import asyncio
import random
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

import psutil
import win32api
import win32con
import win32gui
import win32process
from pydantic import BaseModel, Field

from app.core.async_utils import spawn_background_task
from app.core.logging import logger
from app.core.security import validate_outbound_url


def _build_sync_master_js(session_token: str) -> str:
    """Build master sync listener JS carrying a per-session secret token closed inside an IIFE."""
    return f"""(() => {{
  const TOKEN = {session_token!r};
  if (window.__jtSyncMasterToken === TOKEN) return;
  window.__jtSyncMasterToken = TOKEN;
  if (window.__jtSyncMasterBound) return;
  window.__jtSyncMasterBound = true;

  const dispatch = (payload) => {{
    if (typeof window.__jtSyncDispatch === 'function') {{
      window.__jtSyncDispatch(Object.assign({{ token: window.__jtSyncMasterToken }}, payload));
    }}
  }};

  const buildSelector = (el) => {{
    if (!el || el.nodeType !== 1) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const tid = el.getAttribute('data-testid');
    if (tid) return `[data-testid="${{CSS.escape(tid)}}"]`;
    const name = el.getAttribute('name');
    if (name) return `${{el.tagName.toLowerCase()}}[name="${{CSS.escape(name)}}"]`;
    const aria = el.getAttribute('aria-label');
    if (aria) return `${{el.tagName.toLowerCase()}}[aria-label="${{CSS.escape(aria)}}"]`;
    return '';
  }};

  document.addEventListener('click', (e) => {{
    if (!e.isTrusted) return;
    const vw = Math.max(1, window.innerWidth);
    const vh = Math.max(1, window.innerHeight);
    dispatch({{
      kind: 'click',
      rx: e.clientX / vw,
      ry: e.clientY / vh,
      selector: buildSelector(e.target),
      button: e.button === 2 ? 'right' : 'left',
    }});
  }}, true);

  document.addEventListener('input', (e) => {{
    if (!e.isTrusted || !e.target) return;
    const el = e.target;
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable) {{
      const val = el.isContentEditable ? el.innerText : el.value;
      dispatch({{
        kind: 'input',
        selector: buildSelector(el),
        value: String(val || '').slice(0, 4000),
      }});
    }}
  }}, true);

  document.addEventListener('keydown', (e) => {{
    if (!e.isTrusted) return;
    if (['Enter', 'Tab', 'Escape'].includes(e.key)) {{
      dispatch({{
        kind: 'key',
        key: e.key,
      }});
    }}
  }}, true);

  let scrollTimer = null;
  window.addEventListener('wheel', (e) => {{
    if (!e.isTrusted) return;
    const dx = e.deltaX, dy = e.deltaY;
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(() => {{
      dispatch({{ kind: 'wheel', dx, dy }});
    }}, 45);
  }}, {{ passive: true, capture: true }});
}})();"""


class WindowSyncConfig(BaseModel):
    master_id: str
    slave_ids: List[str] = Field(default_factory=list)
    mode: Literal["cdp_dom", "win32_os"] = "cdp_dom"
    delay_min_ms: int = Field(default=15, ge=0, le=5000)
    delay_max_ms: int = Field(default=80, ge=0, le=5000)
    sync_click: bool = True
    sync_scroll: bool = True
    sync_keyboard: bool = True
    sync_navigation: bool = True


def resolve_spintax_text(text: str) -> str:
    """Resolve {a|b|c} spintax expressions randomly per slave window."""
    pattern = re.compile(r"\{([^{}]*\|[^{}]*)\}")
    out = text
    while True:
        m = pattern.search(out)
        if not m:
            break
        out = out[: m.start()] + random.choice(m.group(1).split("|")) + out[m.end() :]
    return out


def _find_hwnd_for_profile_dir(profile_dir_str: str) -> Optional[int]:
    if not profile_dir_str:
        return None
    norm_dir = profile_dir_str.lower().replace("\\", "/")
    pids: set[int] = set()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if any(k in name for k in ("chrome", "chromium", "firefox", "camoufox")):
                cmd = " ".join(proc.info.get("cmdline") or []).lower().replace("\\", "/")
                if norm_dir in cmd:
                    pids.add(proc.pid)
        except Exception:
            pass
    if not pids:
        return None
    found: List[int] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetParent(hwnd) != 0:
                return True
            if not win32gui.GetWindowText(hwnd):
                return True
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid in pids:
                found.append(hwnd)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(_cb, None)
    return found[0] if found else None


class _Win32SyncWorker:
    def __init__(self, master_hwnd: int, slave_hwnds: List[int], config: WindowSyncConfig) -> None:
        self.master_hwnd = master_hwnd
        self.slave_hwnds = slave_hwnds
        self.config = config
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _sleep_jitter(self) -> None:
        if self.config.delay_max_ms > 0:
            lo = min(self.config.delay_min_ms, self.config.delay_max_ms)
            hi = max(self.config.delay_min_ms, self.config.delay_max_ms)
            time.sleep(random.uniform(lo, hi) / 1000.0)

    def _loop(self) -> None:
        prev_lbutton = False
        prev_keys: Dict[int, bool] = {}
        watch_vks = [
            win32con.VK_RETURN,
            win32con.VK_BACK,
            win32con.VK_TAB,
            win32con.VK_ESCAPE,
            *range(0x30, 0x3A),
            *range(0x41, 0x5B),
        ]
        while not self._stop_evt.is_set():
            try:
                if not win32gui.IsWindow(self.master_hwnd):
                    break
                if win32gui.GetForegroundWindow() == self.master_hwnd:
                    if self.config.sync_click:
                        l_down = bool(win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
                        if l_down and not prev_lbutton:
                            pt = win32gui.GetCursorPos()
                            cx, cy = win32gui.ScreenToClient(self.master_hwnd, pt)
                            l, t, r, b = win32gui.GetClientRect(self.master_hwnd)
                            mw, mh = max(1, r - l), max(1, b - t)
                            if 0 <= cx <= mw and 0 <= cy <= mh:
                                rx, ry = cx / mw, cy / mh
                                for shwnd in list(self.slave_hwnds):
                                    if not win32gui.IsWindow(shwnd):
                                        continue
                                    self._sleep_jitter()
                                    sl, st, sr, sb = win32gui.GetClientRect(shwnd)
                                    sx = int(rx * max(1, sr - sl))
                                    sy = int(ry * max(1, sb - st))
                                    lp = win32api.MAKELONG(sx, sy)
                                    win32api.PostMessage(shwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
                                    win32api.PostMessage(shwnd, win32con.WM_LBUTTONUP, 0, lp)
                        prev_lbutton = l_down
                    if self.config.sync_keyboard:
                        for vk in watch_vks:
                            down = bool(win32api.GetAsyncKeyState(vk) & 0x8000)
                            if down and not prev_keys.get(vk, False):
                                for shwnd in list(self.slave_hwnds):
                                    if not win32gui.IsWindow(shwnd):
                                        continue
                                    self._sleep_jitter()
                                    win32api.PostMessage(shwnd, win32con.WM_KEYDOWN, vk, 0)
                                    win32api.PostMessage(shwnd, win32con.WM_KEYUP, vk, 0)
                            prev_keys[vk] = down
                else:
                    prev_lbutton = False
                    prev_keys.clear()
            except Exception:
                pass
            self._stop_evt.wait(0.016)


def _lookup_session(target_id: str) -> Optional[Dict[str, Any]]:
    from app.services.antidetect_service import ACTIVE_ANTIDETECT_SESSIONS
    from app.services.session_service import ACTIVE_MANUAL_SESSIONS

    if target_id in ACTIVE_ANTIDETECT_SESSIONS:
        return ACTIVE_ANTIDETECT_SESSIONS[target_id]
    if target_id.startswith("acc_") and target_id[4:].isdigit():
        acc_id = int(target_id[4:])
        return ACTIVE_MANUAL_SESSIONS.get(acc_id)
    if target_id.isdigit():
        return ACTIVE_MANUAL_SESSIONS.get(int(target_id))
    return None


class WindowSyncService:
    """Multi-window synchronization across Antidetect sessions & manual account windows."""

    def __init__(self) -> None:
        self._active: Optional[WindowSyncConfig] = None
        self._session_token: str = ""
        self._win32_worker: Optional[_Win32SyncWorker] = None
        self._attached_pages: set[int] = set()
        self._ctx_listeners: List[Tuple[Any, str, Callable[..., Any]]] = []
        self._page_listeners: List[Tuple[Any, str, Callable[..., Any]]] = []

    def status(self) -> Dict[str, Any]:
        return {
            "active": self._active is not None,
            "config": self._active.model_dump() if self._active else None,
        }

    def _matches_master(self, target_id: str) -> bool:
        if not self._active:
            return False
        m = self._active.master_id
        return m == target_id or m == f"acc_{target_id}" or f"acc_{m}" == target_id

    async def on_session_closed(self, target_id: str) -> None:
        """Auto-stop sync if the Master window closes; remove from slaves if a Slave closes."""
        if not self._active:
            return
        if self._matches_master(target_id):
            logger.info(f"Cửa sổ Master ({target_id}) đã đóng -> tự động dừng Window Sync.")
            await self.stop()
        else:
            candidates = {target_id, f"acc_{target_id}", target_id.replace("acc_", "")}
            self._active.slave_ids = [s for s in self._active.slave_ids if s not in candidates]

    async def start(self, config: WindowSyncConfig) -> Dict[str, Any]:
        await self.stop()
        master = _lookup_session(config.master_id)
        if not master or not master.get("context"):
            raise ValueError(f"Cửa sổ Master '{config.master_id}' chưa mở")

        # Sanitize slave_ids (never include master)
        clean_slaves = [s for s in config.slave_ids if s != config.master_id]
        config = config.model_copy(update={"slave_ids": clean_slaves})

        if config.mode == "win32_os":
            m_dir = str(master.get("profile_dir") or "")
            m_hwnd = await asyncio.to_thread(_find_hwnd_for_profile_dir, m_dir)
            if not m_hwnd:
                raise ValueError("Không tìm thấy cửa sổ hiển thị Win32 của Master (hãy đảm bảo cửa sổ không ở chế độ headless)")
            s_hwnds: List[int] = []
            for sid in config.slave_ids:
                ss = _lookup_session(sid)
                if ss and ss.get("profile_dir"):
                    hw = await asyncio.to_thread(_find_hwnd_for_profile_dir, str(ss["profile_dir"]))
                    if hw:
                        s_hwnds.append(hw)
            self._active = config
            self._session_token = secrets.token_urlsafe(24)
            self._win32_worker = _Win32SyncWorker(m_hwnd, s_hwnds, config)
            self._win32_worker.start()
        else:
            self._active = config
            self._session_token = secrets.token_urlsafe(24)
            ctx = master["context"]
            for pg in ctx.pages:
                await self._attach_page(pg)

            def _on_new_page(p: Any) -> None:
                spawn_background_task(self._attach_page(p), name="sync_attach_page")

            ctx.on("page", _on_new_page)
            self._ctx_listeners.append((ctx, "page", _on_new_page))

        logger.info(f"Đã bật Multi-Window Sync ({config.mode}): Master={config.master_id} -> {len(config.slave_ids)} Slaves")
        return self.status()

    async def stop(self) -> Dict[str, Any]:
        if self._win32_worker is not None:
            self._win32_worker.stop()
            self._win32_worker = None
        for obj, ev, fn in self._ctx_listeners:
            try:
                obj.remove_listener(ev, fn)
            except Exception:
                pass
        self._ctx_listeners.clear()
        for obj, ev, fn in self._page_listeners:
            try:
                obj.remove_listener(ev, fn)
            except Exception:
                pass
        self._page_listeners.clear()
        self._active = None
        self._session_token = ""
        self._attached_pages.clear()
        return self.status()

    async def _attach_page(self, page: Any) -> None:
        if not self._active or id(page) in self._attached_pages:
            return
        self._attached_pages.add(id(page))
        try:
            await page.expose_function("__jtSyncDispatch", self._on_cdp_event)
        except Exception:
            pass
        master_js = _build_sync_master_js(self._session_token)
        try:
            await page.add_init_script(master_js)
            await page.evaluate(master_js)
        except Exception:
            pass

        def _on_nav(frame: Any) -> None:
            spawn_background_task(self._on_navigated(page, frame), name="sync_nav")

        page.on("framenavigated", _on_nav)
        self._page_listeners.append((page, "framenavigated", _on_nav))

    async def _on_navigated(self, page: Any, frame: Any) -> None:
        if not self._active or not self._active.sync_navigation:
            return
        try:
            if frame == page.main_frame and frame.url and not frame.url.startswith("about:"):
                validate_outbound_url(frame.url, allow_private=False)
                await self.broadcast_url(frame.url)
        except Exception:
            pass

    async def _on_cdp_event(self, ev: Dict[str, Any]) -> None:
        cfg = self._active
        if not cfg or not isinstance(ev, dict):
            return
        # Xác thực per-session token (chặn script trang web tùy ý gọi thẳng __jtSyncDispatch)
        tok = str(ev.get("token") or "")
        if not self._session_token or not secrets.compare_digest(tok, self._session_token):
            return

        kind = ev.get("kind")
        if kind not in ("click", "wheel", "input", "key"):
            return
        if kind == "click" and not cfg.sync_click:
            return
        if kind == "wheel" and not cfg.sync_scroll:
            return
        if kind in ("input", "key") and not cfg.sync_keyboard:
            return

        async def _replay(sid: str) -> None:
            if cfg.delay_max_ms > 0:
                await asyncio.sleep(random.uniform(cfg.delay_min_ms, max(cfg.delay_min_ms, cfg.delay_max_ms)) / 1000.0)
            sess = _lookup_session(sid)
            if not sess or not sess.get("context"):
                return
            pages = sess["context"].pages
            if not pages:
                return
            page = pages[-1]
            try:
                if kind == "click":
                    sel = str(ev.get("selector") or "")[:256]
                    btn = str(ev.get("button") or "left")
                    if btn not in ("left", "middle", "right"):
                        btn = "left"
                    clicked = False
                    if sel:
                        try:
                            await page.locator(sel).first.click(button=btn, timeout=300)
                            clicked = True
                        except Exception:
                            clicked = False
                    if not clicked:
                        vp = page.viewport_size or {"width": 1280, "height": 720}
                        rx = min(1.0, max(0.0, float(ev.get("rx", 0.5))))
                        ry = min(1.0, max(0.0, float(ev.get("ry", 0.5))))
                        await page.mouse.click(max(1, rx * vp["width"]), max(1, ry * vp["height"]), button=btn)
                elif kind == "input":
                    sel = str(ev.get("selector") or "")[:256]
                    raw_val = str(ev.get("value") or "")[:4000]
                    val = resolve_spintax_text(raw_val) if ("{" in raw_val and "|" in raw_val) else raw_val
                    if sel:
                        await page.locator(sel).first.fill(val, timeout=300)
                elif kind == "key":
                    key = str(ev.get("key") or "Enter")
                    if key in ("Enter", "Tab", "Escape"):
                        await page.keyboard.press(key)
                elif kind == "wheel":
                    dx = max(-2000.0, min(2000.0, float(ev.get("dx", 0))))
                    dy = max(-2000.0, min(2000.0, float(ev.get("dy", 0))))
                    await page.mouse.wheel(dx, dy)
            except Exception:
                pass

        await asyncio.gather(*[_replay(sid) for sid in cfg.slave_ids if sid != cfg.master_id], return_exceptions=True)

    async def broadcast_url(self, url: str) -> int:
        if not self._active:
            return 0
        safe_url = validate_outbound_url(url, allow_private=False)
        count = 0
        for sid in self._active.slave_ids:
            if sid == self._active.master_id:
                continue
            sess = _lookup_session(sid)
            if sess and sess.get("context") and sess["context"].pages:
                pg = sess["context"].pages[-1]
                try:
                    if pg.url != safe_url:
                        await pg.goto(safe_url, wait_until="domcontentloaded", timeout=15000)
                        count += 1
                except Exception:
                    pass
        return count

    async def broadcast_reload(self) -> int:
        if not self._active:
            return 0
        count = 0
        for sid in self._active.slave_ids:
            if sid == self._active.master_id:
                continue
            sess = _lookup_session(sid)
            if sess and sess.get("context") and sess["context"].pages:
                pg = sess["context"].pages[-1]
                try:
                    await pg.reload(wait_until="domcontentloaded", timeout=15000)
                    count += 1
                except Exception:
                    pass
        return count


window_sync_service = WindowSyncService()
