import asyncio
import json
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from playwright.async_api import Page

from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import extract_and_save_cookies, inject_account_cookies
from app.automation.human_actions import human_scroll
from app.core.config import DATA_DIR, settings
from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.niche import Niche
from app.db.models.proxy import Proxy
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.media.video_processor import video_processor
from app.services.health_check_service import AccountHealthCheckService
from app.services.proxy_guard import ProxyGuard
from app.services.session_service import ACTIVE_MANUAL_SESSIONS
from app.services.smart_video_selector import mark_files_as_posted
from app.services.spintax_service import spintax
from app.services.status_service import AccountStatusManager
from app.services.window_tiler import async_tile_account_window, get_screen_work_area

PRIVATE_LABELS = ("chỉ mình bạn", "chỉ mình tôi", "only you", "only me", "private")

# Signal điều khiển trực tiếp từ giao diện Đăng Bài
MANUAL_POST_CONFIRMED: set[int] = set()
SKIP_COOLDOWN_ACCOUNTS: set[int] = set()


class UploadFlow:

    @staticmethod
    async def _type_caption_with_real_hashtags(page: Page, caption_text: str, account_id: int) -> int:
        """
        Điền caption vào Draft.js editor của TikTok Studio sao cho mọi #hashtag
        đều kích hoạt dropdown gợi ý và được chọn thành Hashtag REAL (in đậm có entity),
        thay vì dán text thô thành hashtag fake.
        Trả về số hashtag đã được chọn từ gợi ý.
        """
        text = (caption_text or "")[:2000]
        parts = re.split(r"(#[^\s#]+)", text)
        converted_tags = 0

        for idx, part in enumerate(parts):
            if not part:
                continue
            if not part.startswith("#"):
                await page.keyboard.insert_text(part)
                await asyncio.sleep(0.1)
                continue

            # Nếu phần text ngay trước hashtag không kết thúc bằng khoảng trắng/xuống dòng -> chèn 1 dấu cách để Draft.js trigger '#'
            if idx > 0 and parts[idx - 1] and not parts[idx - 1][-1].isspace():
                await page.keyboard.insert_text(" ")
                await asyncio.sleep(0.05)

            tag_clean = part.lstrip("#").lower()
            # Gõ '#' trước rồi gõ từng ký tự tên tag để Draft.js/Lexical chắc chắn bật popover gợi ý
            await page.keyboard.type("#", delay=50)
            await asyncio.sleep(0.2)
            if tag_clean:
                await page.keyboard.type(part[1:], delay=55)
            await asyncio.sleep(1.1)

            # Tìm tọa độ item gợi ý trong popover hashtag đang mở (không phụ thuộc tên class CSS)
            # và click bằng chuột thật (page.mouse.click) để kích hoạt đúng onMouseDown của Draft.js
            selected = False
            for _poll in range(5):
                coords = await page.evaluate(
                    r'''(expectedTag) => {
                        const norm = (s) => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
                        const editor = document.querySelector('[contenteditable="true"]');
                        const allEls = Array.from(document.querySelectorAll('div, li, span, a, button'));

                        const matches = [];
                        for (const el of allEls) {
                            if (editor && editor.contains(el)) continue;
                            if (el.offsetParent === null) continue;
                            const rect = el.getBoundingClientRect();
                            if (rect.width < 60 || rect.height < 18 || rect.height > 90) continue;

                            const raw = norm(el.innerText);
                            if (!raw || raw.length > 140) continue;
                            // Bỏ qua nút toolbar "# Hashtag"
                            if (raw === '# hashtag' || raw === 'hashtag' || raw === '#hashtag') continue;

                            // Item gợi ý hashtag thường có dạng "#xuhuong 12.5M bài đăng" hoặc "#xuhuong"
                            const hasHashPrefix = raw.startsWith('#') || raw.includes(' #' + expectedTag);
                            const hasTagWord = raw.includes(expectedTag);
                            const isRoleOption = el.getAttribute('role') === 'option';
                            const inPopover = Boolean(
                                el.closest('[role="listbox"], [class*="popover"], [class*="Popover"], [class*="hashtag"], [class*="HashTag"], [class*="suggest"], [class*="Suggest"], [class*="mention"], [class*="Mention"], [class*="TUX"]')
                            );

                            if ((hasHashPrefix && hasTagWord) || (isRoleOption && hasTagWord) || (inPopover && hasTagWord && !raw.includes('nhắc đến'))) {
                                const firstTok = raw.replace(/^#/, '').split(/[\s\n]+/)[0];
                                const exact = firstTok === expectedTag ? 2 : (firstTok.startsWith(expectedTag) ? 1 : 0);
                                // Ưu tiên element lá nhỏ nhất (ít children) & khớp chính xác tên tag
                                matches.push({
                                    x: rect.left + Math.min(rect.width * 0.4, 80),
                                    y: rect.top + rect.height / 2,
                                    exact,
                                    area: rect.width * rect.height,
                                    top: rect.top,
                                });
                            }
                        }

                        if (matches.length === 0) return null;
                        matches.sort((a, b) => (b.exact - a.exact) || (a.area - b.area) || (a.top - b.top));
                        return { x: matches[0].x, y: matches[0].y };
                    }''',
                    tag_clean,
                )
                if coords and isinstance(coords, dict) and "x" in coords and "y" in coords:
                    await page.mouse.click(float(coords["x"]), float(coords["y"]))
                    converted_tags += 1
                    await asyncio.sleep(0.45)
                    selected = True
                    break
                await asyncio.sleep(0.45)

            if not selected:
                # Fallback: thử nhấn Enter nếu popover đang mở (chọn item đầu tiên), nếu không có popover thì không sao
                has_popover = await page.evaluate(
                    r'''() => {
                        const els = Array.from(document.querySelectorAll('[role="listbox"], [class*="hashtag"], [class*="HashTag"], [class*="suggest"]'));
                        return els.some(e => e.offsetParent !== null && (e.innerText || '').trim().length > 0);
                    }'''
                )
                if has_popover:
                    await page.keyboard.press("Enter")
                    converted_tags += 1
                    await asyncio.sleep(0.35)
                else:
                    await page.keyboard.press("Space")
                    await asyncio.sleep(0.2)

        if "#" in text:
            logger.info(f"Acc #{account_id}: Đã xử lý hashtag thật (chọn từ gợi ý TikTok Studio): {converted_tags} tag.")
        return converted_tags

    @staticmethod
    async def _dismiss_upload_popups(page: Page, account_id: int) -> None:
        """
        Tự động đóng các popup hướng dẫn / modal hỏi trên TikTok Studio Upload
        bằng JS DOM traversal theo đúng cặp nút của từng modal (lặp tối đa 3 lượt để đóng chuỗi popup liên tiếp),
        không phụ thuộc role/class và tuyệt đối KHÔNG bao giờ bấm nhầm nút 'Hủy' của thanh tiến trình upload.
        """
        for _ in range(3):
            try:
                dismissed = await page.evaluate(r'''() => {
                    const actions = [];
                    const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
                    const clickBtnInPairModal = (titleMarkers, targetBtnTexts, siblingBtnTexts) => {
                        const allEls = Array.from(document.querySelectorAll('div, section, p, span, h1, h2, h3'));
                        for (const el of allEls) {
                            const ownTxt = norm(el.innerText || el.textContent);
                            if (!ownTxt || ownTxt.length > 600) continue;
                            const matchedTitle = titleMarkers.some(m => ownTxt.includes(m));
                            if (!matchedTitle) continue;

                            let box = el;
                            for (let depth = 0; depth < 7 && box; depth++) {
                                const btns = Array.from(box.querySelectorAll('button'));
                                const targetBtn = btns.find(b => targetBtnTexts.includes(norm(b.innerText || b.textContent)));
                                const siblingBtn = siblingBtnTexts.length === 0
                                    ? true
                                    : btns.some(b => siblingBtnTexts.includes(norm(b.innerText || b.textContent)));
                                if (targetBtn && siblingBtn && targetBtn.offsetParent !== null) {
                                    targetBtn.click();
                                    return true;
                                }
                                box = box.parentElement;
                            }
                        }
                        return false;
                    };

                    // 1. Modal "Bạn có chắc bạn muốn thoát?" -> Luôn bấm "Hủy" (ở lại giữ tiến độ upload)
                    if (clickBtnInPairModal(
                        ['Bạn có chắc bạn muốn thoát', 'Tiến độ và nội dung bạn thay đổi sẽ không được lưu', 'Are you sure you want to exit', 'Are you sure you want to leave'],
                        ['Hủy', 'Cancel', 'Stay'],
                        ['Thoát', 'Exit', 'Leave']
                    )) {
                        actions.push('leave_modal_stay');
                    }

                    // 2. Modal "Bật kiểm tra nội dung tự động?" -> Luôn bấm "Hủy" (không bật)
                    if (clickBtnInPairModal(
                        ['Bật kiểm tra nội dung tự động', 'Turn on automatic content checks', 'automatic content check'],
                        ['Hủy', 'Cancel'],
                        ['Bật', 'Turn on', 'Enable']
                    )) {
                        actions.push('content_check_cancel');
                    }

                    // 3. Popup/Tooltip hướng dẫn ("Xem trước video của bạn trên điện thoại", "Bổ sung tính năng chỉnh sửa mới", ...)
                    if (clickBtnInPairModal(
                        [
                            'Xem trước video của bạn trên điện thoại',
                            'xem video theo bố cục',
                            'Preview your video',
                            'Bổ sung tính năng chỉnh sửa mới',
                            'chỉnh sửa mới',
                            'Got it'
                        ],
                        ['Đã hiểu', 'Got it', 'OK'],
                        []
                    )) {
                        actions.push('guide_popup_got_it');
                    }

                    // 4. Bắt mọi nút "Đã hiểu" / "Got it" độc lập đang hiển thị trên overlay/tooltip
                    if (actions.length === 0) {
                        const gotItBtn = Array.from(document.querySelectorAll('button')).find(
                            b => ['Đã hiểu', 'Got it'].includes(norm(b.innerText || b.textContent)) && b.offsetParent !== null
                        );
                        if (gotItBtn) {
                            gotItBtn.click();
                            actions.push('generic_got_it');
                        }
                    }

                    return actions;
                }''')
                if dismissed:
                    logger.info(f"Acc #{account_id}: Đã tự động xử lý popup TikTok Studio: {', '.join(dismissed)}")
                    await asyncio.sleep(0.6)
                    continue
            except Exception:
                pass
            break

        # Fallback Playwright locator cho nút Đã hiểu / Got it / Close của modal không chứa "muốn thoát"
        fallback_selectors = [
            "div[role='dialog']:has-text('kiểm tra nội dung') button:text-is('Hủy')",
            "div[role='dialog']:has-text('content checks') button:text-is('Cancel')",
            "button:text-is('Đã hiểu')",
            "button:text-is('Got it')",
            "div[role='dialog']:not(:has-text('muốn thoát')) button[aria-label='Close']",
            "div[role='dialog']:not(:has-text('muốn thoát')) button[aria-label='Đóng']",
        ]
        for sel in fallback_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=250):
                    await loc.click(force=True)
                    logger.info(f"Acc #{account_id}: Đã đóng popup phụ ({sel}).")
                    await asyncio.sleep(0.4)
            except Exception:
                pass

    @staticmethod
    async def _ensure_private_visibility(page: Page, account_id: int) -> bool:
        """
        Bắt buộc chuyển quyền riêng tư bài đăng trên TikTok Studio sang 'Chỉ mình tôi' (Private).
        Trả về True nếu đã xác nhận đúng Private, False nếu không chuyển được.
        """
        # 1. Kiểm tra nếu đã đang ở chế độ Chỉ mình bạn / Chỉ mình tôi / Private
        already_private_selectors = [
            "div.view-auth-container button[role='combobox']:has-text('Chỉ mình bạn')",
            "div.view-auth-container button[role='combobox']:has-text('Chỉ mình tôi')",
            "div.view-auth-container button[role='combobox']:has-text('Only you')",
            "[data-e2e='privacy-select']:has-text('Chỉ mình bạn')",
            "[data-e2e='privacy-select']:has-text('Chỉ mình tôi')",
            "[data-e2e='privacy-select']:has-text('Only you')",
            "[data-e2e='privacy-select']:has-text('Only me')",
            "[data-e2e='privacy-select']:has-text('Private')",
            "div[role='combobox']:has-text('Chỉ mình bạn')",
            "div[role='combobox']:has-text('Chỉ mình tôi')",
            "div[role='combobox']:has-text('Only you')",
            "button[role='combobox']:has-text('Chỉ mình bạn')",
            "button[role='combobox']:has-text('Chỉ mình tôi')",
            "button[role='combobox']:has-text('Only you')",
            "button:has-text('Chỉ mình bạn')",
            "button:has-text('Chỉ mình tôi')",
            "button:has-text('Only you')",
        ]
        for sel in already_private_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=500):
                    logger.info(f"Acc #{account_id}: Quyền riêng tư đã ở chế độ Private ({sel}).")
                    return True
            except Exception:
                pass

        # 2. Mở dropdown chọn quyền xem
        trigger_selectors = [
            "div.view-auth-container button[role='combobox']",
            "button.Select__trigger[role='combobox']:has-text('Mọi người')",
            "button.Select__trigger[role='combobox']:has-text('Everyone')",
            "[data-e2e='privacy-select']",
            "div[role='combobox']:has-text('Mọi người')",
            "div[role='combobox']:has-text('Everyone')",
            "div[role='combobox']:has-text('Công khai')",
            "div[role='combobox']:has-text('Public')",
            "button[role='combobox']:has-text('Mọi người')",
            "button[role='combobox']:has-text('Everyone')",
            "button:has-text('Mọi người')",
            "button:has-text('Everyone')",
            "button:has-text('Công khai')",
            "button:has-text('Public')",
            "div.TUXSelect:has-text('Mọi người')",
            "div.TUXSelect:has-text('Everyone')",
        ]

        opened = False
        for t_sel in trigger_selectors:
            try:
                trig = page.locator(t_sel).first
                if await trig.is_visible(timeout=800):
                    await trig.scroll_into_view_if_needed()
                    await asyncio.sleep(0.3)
                    await trig.click()
                    opened = True
                    await asyncio.sleep(1.0)
                    break
            except Exception:
                pass

        if not opened:
            # Fallback: tìm vùng chứa text "Ai có thể xem" / "Who can watch" rồi click select bên dưới
            try:
                section = page.locator(
                    "div:has(> span:has-text('Ai có thể xem')), "
                    "div:has(> div:has-text('Ai có thể xem')), "
                    "div:has(> span:has-text('Who can watch'))"
                ).last
                if await section.is_visible(timeout=800):
                    btn = section.locator("button, div[role='combobox'], [role='button']").first
                    if await btn.is_visible(timeout=800):
                        await btn.scroll_into_view_if_needed()
                        await btn.click(force=True)
                        opened = True
                        await asyncio.sleep(1.0)
            except Exception:
                pass

        if not opened:
            return False

        # 3. Chọn option 'Chỉ mình bạn' / 'Chỉ mình tôi' / 'Only you' / 'Private'
        option_selectors = [
            "[role='listbox'] [role='option']:has-text('Chỉ mình bạn')",
            "[role='listbox'] [role='option']:has-text('Chỉ mình tôi')",
            "[role='listbox'] [role='option']:has-text('Only you')",
            "[role='listbox'] [role='option']:has-text('Only me')",
            "[role='listbox'] [role='option']:has-text('Private')",
            "[role='option']:has-text('Chỉ mình bạn')",
            "[role='option']:has-text('Chỉ mình tôi')",
            "[role='option']:has-text('Only you')",
            "[role='option']:has-text('Only me')",
            "[role='option']:has-text('Private')",
            "div.Select__item:has-text('Chỉ mình bạn')",
            "div.Select__item:has-text('Chỉ mình tôi')",
            "div[class*='option']:has-text('Chỉ mình bạn')",
            "div[class*='option']:has-text('Chỉ mình tôi')",
            "div[class*='option']:has-text('Only you')",
            "li:has-text('Chỉ mình bạn')",
            "li:has-text('Chỉ mình tôi')",
            "li:has-text('Only you')",
        ]
        for o_sel in option_selectors:
            try:
                opt = page.locator(o_sel).last
                if await opt.is_visible(timeout=800):
                    await opt.scroll_into_view_if_needed()
                    await opt.click(force=True)
                    await asyncio.sleep(1.0)
                    break
            except Exception:
                pass

        # 4. Xác minh lại trên UI thực sự đã chuyển sang Private
        for sel in already_private_selectors:
            try:
                if await page.locator(sel).first.is_visible(timeout=800):
                    logger.info(f"Acc #{account_id}: Đã chuyển & xác minh quyền riêng tư Private ({sel})!")
                    return True
            except Exception:
                pass

        return False

    @staticmethod
    async def _disable_content_checks(page: Page, account_id: int) -> None:
        """
        Tắt hết các công tắc trong mục 'Kiểm tra' (Kiểm tra bản quyền nhạc, Kiểm tra nội dung nhanh)
        nếu chúng đang ở trạng thái Bật (checked=True) trước khi bấm Đăng.
        """
        try:
            toggled = await page.evaluate('''() => {
                const labels = ['Kiểm tra bản quyền nhạc', 'Kiểm tra nội dung nhanh', 'Music copyright check', 'Content check'];
                const disabledList = [];
                const switches = document.querySelectorAll("input[type='checkbox'][role='switch'], input.Switch__input");
                for (const sw of switches) {
                    if (!sw.checked) continue;
                    let p = sw.parentElement;
                    let matchedLabel = null;
                    for (let depth = 0; depth < 6 && p; depth++) {
                        const txt = (p.innerText || '');
                        for (const lb of labels) {
                            if (txt.includes(lb) && txt.length < 350) {
                                matchedLabel = lb;
                                break;
                            }
                        }
                        if (matchedLabel) break;
                        p = p.parentElement;
                    }
                    if (matchedLabel) {
                        sw.scrollIntoView({ behavior: 'instant', block: 'center' });
                        sw.click();
                        disabledList.push(matchedLabel);
                    }
                }
                return disabledList;
            }''')
            if toggled:
                logger.info(f"Acc #{account_id}: Đã tắt các mục kiểm tra đang bật: {', '.join(toggled)}")
                await asyncio.sleep(0.8)
        except Exception as e:
            logger.warning(f"Acc #{account_id}: Lỗi khi kiểm tra/tắt mục Kiểm tra: {e}")

    @classmethod
    async def publish_video(
        cls,
        account: Account,
        video: Video,
        niche: Optional[Niche] = None,
        proxy: Optional[Proxy] = None,
        privacy_mode: str = "PUBLIC",
        skip_cooldown: bool = False,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
        db_session: Optional[Any] = None,
        manual_post: bool = False,
        enable_cooldown: bool = True,
        cooldown_min_minutes: float = 3.0,
        cooldown_max_minutes: float = 5.0,
        close_browser_after: bool = True,
    ) -> Dict[str, Any]:
        """
        Thực thi luồng upload TikTok Studio:
        1. Re-render qua FFmpeg (NVENC/libx264) để làm sạch metadata và đổi MD5.
        2. Proxy Guard + Mở trình duyệt (tái sử dụng ACTIVE_MANUAL_SESSIONS nếu đang mở).
        3. Mở https://www.tiktok.com/tiktokstudio/upload, nạp video.
        4. Điền caption từ file .txt ghép cặp.
        5. Chỉnh quyền riêng tư về 'Chỉ mình tôi' (Private) khi privacy_mode='PRIVATE'.
        6. Chờ xử lý xong -> bấm Đăng -> xác nhận đăng thành công.
        7. Đánh dấu 2 lớp: DB (USED + PublishedPost) & đổi tên file thêm [POSTED]_.
        """
        privacy_mode = (privacy_mode or "PUBLIC").upper()
        logger.info(
            f"Bắt đầu upload video cho Acc #{account.id}: {video.original_path} "
            f"(privacy={privacy_mode}, skip_cooldown={skip_cooldown})"
        )
        AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang render FFmpeg biến đổi MD5 video...", 15)

        temp_dir = DATA_DIR / "temp_render"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_output_path = temp_dir / f"render_acc_{account.id}_{video.id}_{int(time.time())}.mp4"

        is_manual_session = account.id in ACTIVE_MANUAL_SESSIONS
        keep_browser_open = False
        provider = None

        try:
            proc_result = await asyncio.to_thread(
                video_processor.process_video_for_upload,
                input_path=Path(video.original_path),
                output_path=temp_output_path,
            )
            video.processed_md5 = proc_result["processed_md5"]

            # Chọn caption ưu tiên từ file .txt ghép cặp
            caption_text = (video.caption_text or "").strip() or (video.title_hint or "").strip()
            if not caption_text:
                caption_template = "{Khám phá|Review|Cùng xem} {video này|khoảnh khắc hay} {nha cả nhà|nhé mọi người}!"
                if niche and niche.caption_templates_json:
                    try:
                        tpls = json.loads(niche.caption_templates_json)
                        if tpls:
                            caption_template = random.choice(tpls)
                    except Exception:
                        pass
                caption_text = spintax.spin(caption_template) + " #tiktokvietnam #viral"

            if settings.DRY_RUN:
                logger.info(f"[DRY_RUN=true] Acc #{account.id}: Giả lập đăng ({privacy_mode}) thành công (không đổi tên file thật, không ghi PublishedPost thật): {caption_text[:60]}...")
                return {
                    "success": True,
                    "dry_run": True,
                    "account_id": account.id,
                    "video_id": video.id,
                    "visibility": privacy_mode,
                    "caption_used": caption_text,
                    "encoder": proc_result["encoder"],
                    "processed_md5": proc_result["processed_md5"],
                    "marked_files": {"mp4_path": video.original_path, "txt_path": video.paired_txt_path, "dry_run": True},
                }

            await ProxyGuard.preflight_proxy_guard(proxy)

            if is_manual_session:
                sess = ACTIVE_MANUAL_SESSIONS[account.id]
                context = sess.get("context")
                provider = sess.get("provider")
                page = context.pages[0] if (context and context.pages) else (await context.new_page())
                logger.info(f"Acc #{account.id}: Dùng cửa sổ thủ công đang mở để Upload video!")
            else:
                provider = get_browser_provider(account.browser_engine)
                if window_bounds is None and not headless:
                    left, top, screen_w, screen_h = get_screen_work_area()
                    window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}
                context = await provider.launch_context(
                    account=account,
                    proxy=proxy,
                    headless=headless,
                    window_bounds=window_bounds if not headless else None,
                )
                await inject_account_cookies(context, account.credentials_encrypted)
                page = context.pages[0] if context.pages else await context.new_page()
                if not headless and window_bounds:
                    from app.core.async_utils import spawn_background_task
                    spawn_background_task(async_tile_account_window(account.id, window_bounds, username=account.username), name=f"tile_upload_{account.id}")

            page.set_default_timeout(60000)
            upload_url = "https://www.tiktok.com/tiktokstudio/upload"
            AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang mở TikTok Studio Upload...", 30)
            logger.info(f"Acc #{account.id}: Mở trang TikTok Studio Upload: {upload_url}")
            await page.goto(upload_url, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(random.uniform(3.5, 5.5))

            if "/login" in page.url or "/signup" in page.url:
                raise RuntimeError(f"Tài khoản #{account.id} đã bị Logout (EXPIRED), không thể mở TikTok Studio.")

            # Kiểm tra file input upload
            AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang tải video lên TikTok Studio...", 45)
            file_input = page.locator("input[type='file'][accept*='video'], input[type='file']").first
            await file_input.wait_for(state="attached", timeout=20000)
            await file_input.set_input_files(str(temp_output_path.resolve()))
            logger.info(f"Acc #{account.id}: Đã nạp file video vào input upload.")
            await asyncio.sleep(random.uniform(4.5, 7.0))

            # Đóng mọi popup (như "Bật kiểm tra nội dung tự động?") trước khi thao tác form
            await cls._dismiss_upload_popups(page, account.id)

            # Điền caption từ file .txt (xóa sạch tên file render tạm mà TikTok tự điền)
            AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang điền tiêu đề từ file .txt...", 60)
            caption_selectors = [
                "[data-e2e='caption-editor']",
                "div.public-DraftEditor-content[contenteditable='true']",
                "div[contenteditable='true']",
            ]
            caption_filled = False
            for attempt in range(2):
                await cls._dismiss_upload_popups(page, account.id)
                for c_sel in caption_selectors:
                    loc = page.locator(c_sel).first
                    try:
                        if await loc.is_visible(timeout=5000):
                            await loc.scroll_into_view_if_needed()
                            await loc.click()
                            await asyncio.sleep(0.25)
                            # Chỉ gửi Backspace/Delete khi chắc chắn focus đang ở trong vùng contenteditable (tránh Backspace = Back trang)
                            is_editable_focused = await page.evaluate(
                                "() => !!(document.activeElement && document.activeElement.isContentEditable)"
                            )
                            if not is_editable_focused:
                                await loc.focus()
                                await asyncio.sleep(0.15)
                                is_editable_focused = await page.evaluate(
                                    "() => !!(document.activeElement && document.activeElement.isContentEditable)"
                                )
                            if is_editable_focused:
                                await page.keyboard.press("Control+A")
                                await page.keyboard.press("Backspace")
                                await asyncio.sleep(0.2)
                                await page.keyboard.press("Control+A")
                                await page.keyboard.press("Delete")
                                await asyncio.sleep(0.3)
                                await cls._type_caption_with_real_hashtags(page, caption_text, account.id)
                                await asyncio.sleep(0.5)
                            current_txt = (await loc.inner_text() or "").strip()
                            if "render_acc_" not in current_txt and len(current_txt) > 0:
                                caption_filled = True
                                logger.info(f"Acc #{account.id}: Đã điền caption (.txt): '{caption_text[:60]}...'")
                                break
                    except Exception:
                        pass
                if caption_filled:
                    break
                await asyncio.sleep(1.5)

            if not caption_filled:
                logger.warning(f"Acc #{account.id}: Không tìm thấy hoặc chưa thay thế được ô nhập caption, tiếp tục kiểm tra chế độ riêng tư.")

            await asyncio.sleep(random.uniform(1.5, 2.5))
            await cls._dismiss_upload_popups(page, account.id)

            # Chỉnh quyền riêng tư sang Chỉ mình tôi (PRIVATE) trước khi đăng
            if privacy_mode == "PRIVATE":
                AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang chuyển quyền riêng tư -> Chỉ mình tôi (Private)...", 70)
                privacy_ok = await cls._ensure_private_visibility(page, account.id)
                if not privacy_ok:
                    raise RuntimeError(
                        f"Acc #{account.id}: Không thể chỉnh quyền riêng tư về 'Chỉ mình tôi' (Private) — Dừng đăng để tránh đăng Công khai!"
                    )

            # Tắt hết phần Kiểm tra (bản quyền nhạc, nội dung nhanh) nếu đang bật trước khi Đăng
            await cls._disable_content_checks(page, account.id)

            # Đợi video xử lý xong cho tới khi nút Đăng thực sự sáng & khả dụng (nhận diện tiến độ upload + chẩn đoán ảnh khi timeout)
            MANUAL_POST_CONFIRMED.discard(account.id)
            SKIP_COOLDOWN_ACCOUNTS.discard(account.id)
            AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang chờ xử lý video để sẵn sàng nút Đăng...", 75)
            post_selectors = [
                "button[data-e2e='post_video_button']",
                "[data-e2e='post_video_button']",
                "button:text-is('Đăng'):not([disabled])",
                "button:text-is('Post'):not([disabled])",
                "button:has-text('Đăng'):not([disabled])",
                "button:has-text('Post'):not([disabled])",
            ]

            async def _capture_upload_diagnostic(reason_tag: str) -> Optional[str]:
                from app.core.config import SCREENSHOTS_DIR
                try:
                    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
                    shot_name = f"upload_err_acc_{account.id}_{int(time.time())}.png"
                    shot_path = SCREENSHOTS_DIR / shot_name
                    await page.screenshot(path=str(shot_path), full_page=True)
                    btn_diag = await page.evaluate(
                        """() => {
                            const btns = Array.from(document.querySelectorAll("button, [data-e2e='post_video_button']"))
                                .filter(el => /đăng|post/i.test(el.innerText || '') || el.getAttribute('data-e2e') === 'post_video_button')
                                .slice(0, 5)
                                .map(el => ({
                                    text: (el.innerText || '').trim().slice(0, 40),
                                    disabled: !!el.disabled,
                                    ariaDisabled: el.getAttribute('aria-disabled'),
                                    dataLoading: el.getAttribute('data-loading'),
                                    dataE2e: el.getAttribute('data-e2e')
                                }));
                            return { url: location.href, buttons: btns };
                        }"""
                    )
                    logger.warning(f"Acc #{account.id} [UPLOAD-DIAG:{reason_tag}] shot={shot_name} state={btn_diag}")
                    return shot_name
                except Exception as diag_err:
                    logger.debug(f"Acc #{account.id} không thể chụp ảnh chẩn đoán upload: {diag_err}")
                    return None

            post_ready = False
            ready_btn = None
            max_wait_sec = 135.0
            extended_for_upload = False
            wait_start = time.time()
            wait_tick = 0

            while time.time() - wait_start < max_wait_sec:
                if wait_tick % 2 == 0:
                    await cls._dismiss_upload_popups(page, account.id)

                for p_sel in post_selectors:
                    post_btn = page.locator(p_sel).first
                    try:
                        if await post_btn.is_visible(timeout=500) and await post_btn.is_enabled():
                            aria_dis = (await post_btn.get_attribute("aria-disabled") or "").lower()
                            data_load = (await post_btn.get_attribute("data-loading") or "").lower()
                            if aria_dis == "true" or data_load == "true":
                                continue
                            await post_btn.scroll_into_view_if_needed()
                            post_ready = True
                            ready_btn = post_btn
                            break
                    except Exception:
                        pass
                if post_ready:
                    break

                # Kiểm tra nếu TikTok Studio vẫn đang tải video lên (proxy chậm) -> gia hạn tới 240s và báo tiến độ
                if wait_tick % 4 == 0:
                    try:
                        prog_txt = await page.evaluate(
                            """() => {
                                const body = (document.body && document.body.innerText) || '';
                                const m = body.match(/(\\d{1,3})\\s*%/);
                                const uploading = /đang tải lên|uploading|checking|đang kiểm tra/i.test(body);
                                return { pct: m ? m[1] : null, uploading };
                            }"""
                        )
                        if prog_txt and (prog_txt.get("uploading") or prog_txt.get("pct")):
                            if not extended_for_upload:
                                max_wait_sec = 240.0
                                extended_for_upload = True
                            pct_label = f" ({prog_txt['pct']}%)" if prog_txt.get("pct") else ""
                            AccountStatusManager.set_status(
                                account.id,
                                "RUNNING_UPLOAD",
                                f"Video đang tải/xử lý trên TikTok Studio{pct_label}...",
                                77,
                            )
                    except Exception:
                        pass

                wait_tick += 1
                await asyncio.sleep(2.5)

            if not post_ready:
                shot_name = await _capture_upload_diagnostic("post_btn_timeout")
                shot_hint = f" [Ảnh chẩn đoán: {shot_name}]" if shot_name else ""
                raise RuntimeError(
                    f"Acc #{account.id}: Quá thời gian chờ nút Đăng khả dụng trên TikTok Studio ({int(time.time() - wait_start)}s).{shot_hint}"
                )

            success_markers = (
                "text='Video của bạn đang được tải lên'",
                "text='Đã tải video lên'",
                "text='Your video is being uploaded'",
                "text='Quản lý bài đăng'",
                "text='Manage your posts'",
            )

            async def _is_publish_confirmed() -> bool:
                if "/tiktokstudio/content" in (page.url or "") or "/manage" in (page.url or ""):
                    return True
                for s_sel in success_markers:
                    try:
                        if await page.locator(s_sel).first.is_visible(timeout=350):
                            return True
                    except Exception:
                        pass
                return False

            if manual_post:
                # OPTION 1: Thủ công can thiệp bấm Đăng — chờ người dùng bấm trên trình duyệt hoặc bấm nút xác nhận trên UI
                logger.info(f"Acc #{account.id}: Đã chuẩn bị xong! Đang chờ người dùng bấm nút Đăng thủ công...")
                AccountStatusManager.set_status(
                    account.id,
                    "AWAITING_MANUAL_POST",
                    f"Sẵn sàng đăng ({Path(video.original_path).name[:30]}) — Hãy bấm Đăng trên trình duyệt!",
                    82,
                    extra={"phase": "awaiting_manual_post"},
                )
                wait_manual_start = time.time()
                confirmed_manual = False
                while time.time() - wait_manual_start < 900:
                    if account.id in MANUAL_POST_CONFIRMED:
                        MANUAL_POST_CONFIRMED.discard(account.id)
                        confirmed_manual = True
                        logger.info(f"Acc #{account.id}: Người dùng đã xác nhận bấm Đăng từ UI.")
                        break
                    if await _is_publish_confirmed():
                        confirmed_manual = True
                        logger.info(f"Acc #{account.id}: Hệ thống tự nhận diện bài đăng đã được bấm Đăng thành công!")
                        break
                    await asyncio.sleep(1.2)
                if not confirmed_manual:
                    raise RuntimeError(f"Acc #{account.id}: Quá 15 phút chờ bấm nút Đăng thủ công.")
            else:
                # OPTION 2: Tự động bấm Đăng hoàn toàn không cần can thiệp
                AccountStatusManager.set_status(account.id, "RUNNING_UPLOAD", "Đang tự động bấm nút Đăng...", 82)
                if ready_btn is not None:
                    await ready_btn.click()
                logger.info(f"Acc #{account.id}: ĐÃ TỰ ĐỘNG BẤM NÚT ĐĂNG ({privacy_mode})!")

                await asyncio.sleep(2.0)
                for m_sel in (
                    "div[role='dialog'] button:has-text('Đăng ngay')",
                    "div[role='dialog'] button:has-text('Post now')",
                    "div[role='dialog'] button:has-text('Đăng')",
                    "div[role='dialog'] button:has-text('Post')",
                ):
                    try:
                        m_btn = page.locator(m_sel).last
                        if await m_btn.is_visible(timeout=1200):
                            await m_btn.click()
                            logger.info(f"Acc #{account.id}: Đã bấm xác nhận modal đăng phụ ({m_sel}).")
                            break
                    except Exception:
                        pass

                confirmed = False
                for _ in range(15):
                    if await _is_publish_confirmed():
                        confirmed = True
                        break
                    await asyncio.sleep(2.0)

                if not confirmed:
                    shot_name = await _capture_upload_diagnostic("post_confirm_timeout")
                    shot_hint = f" [Ảnh chẩn đoán: {shot_name}]" if shot_name else ""
                    raise RuntimeError(
                        f"Acc #{account.id}: Đã bấm Đăng nhưng không nhận được xác nhận thành công từ TikTok Studio sau 30s (không đánh dấu POSTED để tránh mất clip).{shot_hint}"
                    )

            # Đánh dấu 2 lớp: Đổi tên file [POSTED]_ và ghi DB + COMMIT NGAY trước khi hạ nhiệt FYP 3–5 phút!
            from app.core.async_utils import now_utc_naive
            marked = mark_files_as_posted(
                Path(video.original_path),
                Path(video.paired_txt_path) if video.paired_txt_path else None,
            )
            video.original_path = marked["mp4_path"] or video.original_path
            if marked.get("txt_path"):
                video.paired_txt_path = marked["txt_path"]
            video.status = "USED"
            video.used_at = now_utc_naive()
            account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
            account.total_videos = (account.total_videos or 0) + 1

            if db_session is not None:
                from app.services.smart_video_selector import normalize_mp4_name
                db_session.add(
                    PublishedPost(
                        account_id=account.id,
                        video_id=video.id,
                        caption_used=caption_text,
                        visibility=privacy_mode,
                        published_at=now_utc_naive(),
                        mp4_name=normalize_mp4_name(video.original_path),
                        original_path=video.original_path,
                        original_md5=video.original_md5,
                        file_size_bytes=video.file_size_bytes,
                        duration_sec=video.duration_sec,
                        source_channel=video.source_channel,
                        clip_date=video.clip_date,
                    )
                )
                await db_session.commit()

            # Hạ nhiệt FYP 3–5 phút sau khi đăng (bọc try/except riêng để lỗi lúc hạ nhiệt KHÔNG làm fail bài đã đăng!)
            run_cooldown = enable_cooldown and (not skip_cooldown)
            cooldown_actual_sec = 0
            if run_cooldown:
                try:
                    min_s = max(15.0, float(cooldown_min_minutes) * 60.0)
                    max_s = max(min_s, float(cooldown_max_minutes) * 60.0)
                    cooldown_total_sec = int(random.uniform(min_s, max_s))
                    logger.info(f"Acc #{account.id}: Bắt đầu hạ nhiệt lướt FYP {cooldown_total_sec}s sau khi đăng...")
                    try:
                        await page.goto("https://www.tiktok.com/foryou", wait_until="domcontentloaded", timeout=30000)
                    except Exception:
                        try:
                            await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=30000)
                        except Exception:
                            pass

                    start_cd = time.time()
                    next_scroll_at = start_cd + random.uniform(7.0, 14.0)
                    while True:
                        if account.id in SKIP_COOLDOWN_ACCOUNTS:
                            SKIP_COOLDOWN_ACCOUNTS.discard(account.id)
                            logger.info(f"Acc #{account.id}: Người dùng bỏ qua đếm ngược hạ nhiệt, đóng browser ngay.")
                            break
                        elapsed = time.time() - start_cd
                        rem = max(0, int(cooldown_total_sec - elapsed))
                        cooldown_actual_sec = int(elapsed)
                        if rem <= 0:
                            break
                        mm, ss = divmod(rem, 60)
                        pct = 85 + int((elapsed / max(1, cooldown_total_sec)) * 13)
                        AccountStatusManager.set_status(
                            account.id,
                            "COOLDOWN_FYP",
                            f"Hạ nhiệt FYP sau đăng: còn {mm:02d}:{ss:02d} (tự đóng browser khi hết)",
                            min(98, pct),
                            extra={
                                "phase": "cooldown_fyp",
                                "remaining_seconds": rem,
                                "total_cooldown_seconds": cooldown_total_sec,
                            },
                        )
                        if time.time() >= next_scroll_at:
                            try:
                                await human_scroll(page, "down", distance=random.randint(520, 760), steps=random.randint(7, 11))
                                if random.random() < 0.20:
                                    like_btn = page.locator("[data-e2e='like-icon']").first
                                    if await like_btn.is_visible(timeout=500):
                                        await like_btn.click()
                            except Exception:
                                pass
                            next_scroll_at = time.time() + random.uniform(9.0, 18.0)
                        await asyncio.sleep(1.0)

                    account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
                except Exception as cd_err:
                    logger.warning(f"Acc #{account.id}: Gián đoạn trong lúc hạ nhiệt FYP (bài đã đăng thành công & đã lưu DB): {cd_err}")

            if not close_browser_after and not headless and not is_manual_session and provider:
                ACTIVE_MANUAL_SESSIONS[account.id] = {
                    "provider": provider,
                    "context": context,
                    "started_at": datetime.utcnow().isoformat(),
                    "opened_by": "publish_keep_open",
                }
                keep_browser_open = True
                logger.info(f"Acc #{account.id}: Giữ nguyên cửa sổ trình duyệt sau khi đăng.")

            final_state = "MANUAL_TAKEOVER" if (is_manual_session or keep_browser_open) else "IDLE"
            AccountStatusManager.set_status(
                account.id,
                final_state,
                f"Đăng xong ({privacy_mode}): {Path(video.original_path).name[:36]}",
                100,
                extra={"phase": "done", "remaining_seconds": 0},
            )

            return {
                "success": True,
                "account_id": account.id,
                "video_id": video.id,
                "visibility": privacy_mode,
                "caption_used": caption_text,
                "manual_post": manual_post,
                "cooldown_seconds": cooldown_actual_sec,
                "source_channel": video.source_channel,
                "clip_date": video.clip_date,
                "encoder": proc_result["encoder"],
                "processed_md5": proc_result["processed_md5"],
                "marked_files": marked,
            }

        except Exception as e:
            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Upload: {str(e)[:80]}", 0)
            raise
        finally:
            if temp_output_path.exists():
                try:
                    os.remove(temp_output_path)
                    logger.info(f"Đã dọn dẹp file tạm: {temp_output_path.name}")
                except Exception:
                    pass
            if not is_manual_session and not keep_browser_open and provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
