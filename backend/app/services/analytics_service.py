import asyncio
import json
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies
from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.proxy import Proxy
from app.services.proxy_guard import ProxyGuard
from app.services.status_service import AccountStatusManager
from app.services.window_tiler import get_screen_work_area

ANALYTICS_CACHE_KEY = "last_analytics_report_json"

VISIBILITY_MARKERS = {
    "mọi người", "chỉ mình tôi", "chỉ mình bạn", "bạn bè", "công khai",
    "everyone", "only you", "only me", "friends", "private", "public"
}

UNORIGINAL_KEYWORDS = (
    "không phải là nguyên tác",
    "không phải nguyên tác",
    "unoriginal",
    "not original",
    "low quality",
    "chất lượng thấp",
)

RESTRICTION_KEYWORDS = (
    "đã hạn chế khả năng hiển thị",
    "hạn chế khả năng hiển thị",
    "không đủ điều kiện",
    "bảng tin cho bạn",
    "nguyên tắc cộng đồng",
    "vi phạm bản quyền",
    "bị tắt tiếng",
    "not eligible",
    "restricted",
    "ineligible",
    "for you feed",
    "community guidelines",
    "copyright",
    "muted",
)


def detect_video_restriction_flags(row_text: str) -> Dict[str, Any]:
    """Phát hiện dấu hiệu hạn chế hiển thị / không phải nguyên tác / bản quyền từ text dòng TikTok Studio."""
    low = (row_text or "").lower()
    matched_unoriginal = [k for k in UNORIGINAL_KEYWORDS if k in low]
    matched_restrict = [k for k in RESTRICTION_KEYWORDS if k in low]
    is_unoriginal = len(matched_unoriginal) > 0
    is_restricted = is_unoriginal or len(matched_restrict) > 0
    reason = None
    if is_unoriginal:
        reason = "Dính Nguyên tác / Chất lượng thấp"
    elif matched_restrict:
        if any(k in low for k in ("bản quyền", "copyright", "tắt tiếng", "muted")):
            reason = "Cảnh báo Bản quyền / Âm thanh"
        elif any(k in low for k in ("nguyên tắc cộng đồng", "community guidelines")):
            reason = "Vi phạm Nguyên tắc Cộng đồng"
        else:
            reason = "Đã hạn chế khả năng hiển thị"
    return {
        "is_unoriginal": is_unoriginal,
        "is_restricted": is_restricted,
        "restriction_reason": reason,
    }


def parse_studio_created_at(raw: Optional[str], now: Optional[datetime] = None) -> Optional[datetime]:
    """
    Chuyển chuỗi thời gian đăng từ TikTok Studio Content sang datetime (local)
    để tính tuổi bài đăng (giờ). Hỗ trợ dạng:
    - '1 tháng 12, 3:11 CH' / '30 tháng 11, 7:30 CH' / '19 tháng 4 2025, 9:27 SA'
    - '5 phút trước', '2 giờ trước', '1 ngày trước', 'Hôm qua', 'Vừa xong'
    """
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    ref = now or datetime.now()
    low = s.lower()

    if any(k in low for k in ("vừa xong", "just now", "giây trước", "second")):
        return ref
    m_min = re.search(r"(\d+)\s*(?:phút|min|minute)", low)
    if m_min:
        return ref - timedelta(minutes=int(m_min.group(1)))
    m_hr = re.search(r"(\d+)\s*(?:giờ|hour|hr)", low)
    if m_hr:
        return ref - timedelta(hours=int(m_hr.group(1)))
    m_day = re.search(r"(\d+)\s*(?:ngày|day)", low)
    if m_day:
        return ref - timedelta(days=int(m_day.group(1)))
    if "hôm qua" in low or "yesterday" in low:
        return ref - timedelta(days=1)

    # Dạng tiếng Việt: '1 tháng 12, 3:11 CH' hoặc '19 tháng 4 2025, 9:27 SA'
    m_vi = re.match(
        r"^(\d{1,2})\s+tháng\s+(\d{1,2})(?:\s+(\d{4}))?(?:\s*,\s*(\d{1,2}):(\d{2})(?:\s*(SA|CH|AM|PM))?)?$",
        s,
        re.I,
    )
    if m_vi:
        day = int(m_vi.group(1))
        month = int(m_vi.group(2))
        year = int(m_vi.group(3)) if m_vi.group(3) else ref.year
        hour = int(m_vi.group(4)) if m_vi.group(4) else 0
        minute = int(m_vi.group(5)) if m_vi.group(5) else 0
        ampm = (m_vi.group(6) or "").upper()
        if ampm in ("CH", "PM") and hour < 12:
            hour += 12
        elif ampm in ("SA", "AM") and hour == 12:
            hour = 0
        try:
            dt = datetime(year, month, day, hour, minute)
            # Nếu không ghi năm và dt rơi vào tương lai (vd đầu tháng 1 đọc bài tháng 12 năm ngoái) -> lùi 1 năm
            if not m_vi.group(3) and dt > ref + timedelta(days=2):
                dt = datetime(year - 1, month, day, hour, minute)
            return dt
        except ValueError:
            return None

    # Dạng tiếng Anh: 'Dec 1, 7:30 PM', 'Dec 1, 2026, 7:30 PM', '1 Dec, 19:30'
    month_map = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    m_en = re.match(
        r"^(?:(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2})|(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*)(?:[\s,]+(\d{4}))?(?:\s*,\s*(\d{1,2}):(\d{2})(?:\s*(AM|PM))?)?$",
        s,
        re.I,
    )
    if m_en:
        mon_str = (m_en.group(1) or m_en.group(4) or "")[:3].lower()
        day = int(m_en.group(2) or m_en.group(3))
        month = month_map.get(mon_str, 0)
        year = int(m_en.group(5)) if m_en.group(5) else ref.year
        hour = int(m_en.group(6)) if m_en.group(6) else 0
        minute = int(m_en.group(7)) if m_en.group(7) else 0
        ampm = (m_en.group(8) or "").upper()
        if ampm == "PM" and hour < 12:
            hour += 12
        elif ampm == "AM" and hour == 12:
            hour = 0
        if month:
            try:
                dt = datetime(year, month, day, hour, minute)
                if not m_en.group(5) and dt > ref + timedelta(days=2):
                    dt = datetime(year - 1, month, day, hour, minute)
                return dt
            except ValueError:
                return None

    # Dạng ISO / số: '2026-12-01' hoặc '2026-12-01 19:30'
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?$", s)
    if m_iso:
        try:
            return datetime(
                int(m_iso.group(1)),
                int(m_iso.group(2)),
                int(m_iso.group(3)),
                int(m_iso.group(4) or 0),
                int(m_iso.group(5) or 0),
            )
        except ValueError:
            return None

    return None


def select_videos_to_hide(
    videos: List[Dict[str, Any]],
    mode: str = "filter",
    max_views: int = 10,
    min_age_hours: float = 24.0,
    include_low_views: bool = True,
    include_restricted: bool = True,
    selected_titles: Optional[List[str]] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Lọc danh sách video đang Công khai (is_public=True) cần chuyển về Riêng tư:
    - mode='manual': khớp chính xác tiêu đề trong selected_titles.
    - mode='filter': khớp (view <= max_views và tuổi >= min_age_hours) hoặc bị gắn cờ restricted/unoriginal.
    """
    ref = now or datetime.now()
    title_set = {t.strip() for t in (selected_titles or []) if t and t.strip()}
    matched: List[Dict[str, Any]] = []

    for v in videos or []:
        if not v.get("is_public"):
            continue
        title = (v.get("title") or "").strip()
        if mode == "manual":
            if title in title_set:
                matched.append(v)
            continue

        is_restr = bool(v.get("is_restricted") or v.get("is_unoriginal"))
        if include_restricted and is_restr:
            matched.append(v)
            continue

        if include_low_views and int(v.get("views") or 0) <= max_views:
            if min_age_hours <= 0:
                matched.append(v)
                continue
            dt = parse_studio_created_at(v.get("created_at"), now=ref)
            if dt is not None and (ref - dt).total_seconds() >= (min_age_hours * 3600.0):
                matched.append(v)

    return matched


def parse_tiktok_number(raw: Optional[str]) -> int:
    """Chuyển đổi chuỗi số TikTok ('2,240', '1.5K', '2.3M', '84') sang int."""
    if not raw:
        return 0
    s = str(raw).strip().upper().replace(" ", "")
    if not s or s == "-":
        return 0
    try:
        multiplier = 1
        if s.endswith("K"):
            multiplier = 1000
            s = s[:-1].replace(",", ".")
        elif s.endswith("M"):
            multiplier = 1000000
            s = s[:-1].replace(",", ".")
        elif s.endswith("B"):
            multiplier = 1000000000
            s = s[:-1].replace(",", ".")
        else:
            # Với số thường như '2,240' hoặc '2.240'
            s = s.replace(",", "").replace(".", "")
        return int(float(s) * multiplier)
    except Exception:
        return 0


def parse_studio_content_lines(body_text: str) -> List[Dict[str, Any]]:
    """
    Phân tích nội dung bảng bài đăng từ TikTok Studio Content.
    Dựa theo anchor cột Quyền riêng tư ('Mọi người', 'Chỉ mình tôi', 'Chỉ mình bạn', ...).
    """
    lines = [l.strip() for l in (body_text or "").splitlines() if l.strip()]
    start_idx = 0
    for i, l in enumerate(lines):
        if l in ("Hành động", "Actions"):
            start_idx = i + 1
    content_lines = lines[start_idx:]

    videos: List[Dict[str, Any]] = []
    i = 0
    n = len(content_lines)
    while i < n:
        low = content_lines[i].lower()
        if low in VISIBILITY_MARKERS and i >= 2 and i + 3 < n:
            created_at = content_lines[i - 1]
            title = content_lines[i - 2]
            duration = ""
            if i >= 3 and re.match(r"^\d{1,2}:\d{2}$", content_lines[i - 3]):
                duration = content_lines[i - 3]

            views = parse_tiktok_number(content_lines[i + 1])
            likes = parse_tiktok_number(content_lines[i + 2])
            comments = parse_tiktok_number(content_lines[i + 3])

            is_public = low in ("mọi người", "everyone", "public", "bạn bè", "friends", "công khai")
            context_window = " ".join(content_lines[max(0, i - 3) : min(n, i + 6)])
            flags = detect_video_restriction_flags(context_window)
            videos.append({
                "duration": duration,
                "title": title,
                "created_at": created_at,
                "visibility": content_lines[i],
                "is_public": is_public,
                "views": views,
                "likes": likes,
                "comments": comments,
                "is_unoriginal": flags["is_unoriginal"],
                "is_restricted": flags["is_restricted"],
                "restriction_reason": flags["restriction_reason"],
            })
            i += 4
        else:
            i += 1
    return videos


def evaluate_channel_health(videos: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Đánh giá hiệu suất hiển thị dựa trên các video công khai."""
    public_videos = [v for v in videos if v.get("is_public")]
    if not public_videos:
        return {
            "status_code": "NO_PUBLIC_POST",
            "status_label": "Chưa có bài công khai",
            "max_views": 0,
            "total_views": 0,
            "avg_views": 0.0,
        }

    total_views = sum(v["views"] for v in public_videos)
    max_views = max(v["views"] for v in public_videos)
    avg_views = round(total_views / len(public_videos), 1)

    if max_views >= 500:
        code, label = "VIRAL", "Cắn đề xuất mạnh"
    elif max_views >= 50:
        code, label = "GOOD", "Phân phối tốt"
    elif max_views > 0:
        code, label = "LOW", "Có view nhẹ"
    else:
        code, label = "ZERO_VIEW", "0 view"

    return {
        "status_code": code,
        "status_label": label,
        "max_views": max_views,
        "total_views": total_views,
        "avg_views": avg_views,
    }


def build_diagnostics(channels: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Phân tích tự động nguyên nhân 0 view trên toàn dàn kênh (Proxy trùng, Proxy Low Trust, Kênh cắn đề xuất).
    """
    alerts: List[Dict[str, str]] = []
    if not channels:
        return alerts

    # 1. Phân tích theo Proxy
    by_proxy: Dict[str, List[Dict[str, Any]]] = {}
    for ch in channels:
        p_key = ch.get("proxy") or "Direct (Không Proxy)"
        by_proxy.setdefault(p_key, []).append(ch)

    for p_key, ch_list in by_proxy.items():
        if p_key == "Direct (Không Proxy)":
            alerts.append({
                "level": "warning",
                "title": f"{len(ch_list)} kênh chưa gắn Proxy VN",
                "detail": f"Các kênh #{', #'.join(str(c['id']) for c in ch_list)} đang chạy Direct IP, dễ bị shadowban nếu chạy nhiều kênh.",
            })
            continue

        if len(ch_list) >= 2:
            acc_ids = ", ".join(f"#{c['id']}" for c in ch_list)
            alerts.append({
                "level": "warning",
                "title": f"Proxy {p_key} đang dùng chung cho {len(ch_list)} kênh ({acc_ids})",
                "detail": "Nên tách tỷ lệ 1 Kênh = 1 Proxy riêng biệt để tránh bị TikTok đánh dấu spam chéo khi đăng cùng lúc.",
            })

        scanned = [c for c in ch_list if c.get("scanned_at") and not c.get("error")]
        if scanned and all((c.get("total_views") or 0) == 0 for c in scanned):
            acc_ids = ", ".join(f"#{c['id']}" for c in scanned)
            alerts.append({
                "level": "danger",
                "title": f"Proxy {p_key} có dấu hiệu 0 view 100% ({acc_ids})",
                "detail": "Toàn bộ kênh chạy qua IP này đều không có lượt xem. Nên kiểm tra thay thế IP mới sạch hơn.",
            })

    # 2. Cảnh báo kênh có video dính Nguyên tác / Hạn chế hiển thị
    restricted_channels = [
        c for c in channels
        if (c.get("unoriginal_count") or 0) > 0 or (c.get("restricted_count") or 0) > 0
    ]
    if restricted_channels:
        desc_parts = [
            f"#{c['id']} (@{c.get('username')}: {c.get('unoriginal_count') or c.get('restricted_count')} clip)"
            for c in restricted_channels
        ]
        alerts.append({
            "level": "danger",
            "title": f"Phát hiện {len(restricted_channels)} kênh có video dính Nguyên tác / Hạn chế hiển thị!",
            "detail": f"Các kênh bị gắn cờ trên TikTok Studio: {', '.join(desc_parts)}. Nên xóa/ẩn clip vi phạm và đổi nguồn/tăng biến đổi FFmpeg.",
        })

    # 3. Tổng kết kênh nổi bật
    top_channels = sorted([c for c in channels if (c.get("max_views") or 0) >= 100], key=lambda x: x.get("max_views", 0), reverse=True)
    if top_channels:
        names = ", ".join(f"#{c['id']} ({c.get('max_views', 0):,} view)" for c in top_channels[:3])
        alerts.append({
            "level": "success",
            "title": "Các kênh đang ăn đề xuất tốt",
            "detail": f"Top kênh có lượt xem cao: {names}. Nên ưu tiên giữ nguyên IP và nhân bản mô hình nội dung của các kênh này.",
        })

    return alerts


class AnalyticsService:

    @staticmethod
    async def scan_single_channel(
        account_id: int,
        db: AsyncSession,
        headless: bool = True,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        """
        Quét trực tiếp TikTok Studio Content & Profile của 1 tài khoản,
        trích xuất lượt xem từng video, cập nhật DB và cache báo cáo.
        """
        acc = await db.get(Account, account_id)
        if not acc:
            raise ValueError(f"Không tìm thấy tài khoản #{account_id}")

        proxy = await db.get(Proxy, acc.proxy_id) if acc.proxy_id else None
        proxy_str = f"{proxy.host}:{proxy.port}" if proxy else None

        adapter = get_browser_provider(acc.browser_engine)
        window_bounds = None
        if not headless:
            left, top, screen_w, screen_h = get_screen_work_area(monitor=monitor)
            window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

        try:
            await ProxyGuard.preflight_proxy_guard(proxy)
            ctx = await adapter.launch_context(acc, proxy=proxy, headless=headless, window_bounds=window_bounds)
            await inject_account_cookies(ctx, acc.credentials_encrypted)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            page.set_default_timeout(25000)

            await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(5.0)

            if "/login" in page.url or "/signup" in page.url:
                acc.cookie_status = "EXPIRED"
                await db.commit()
                return {
                    "id": acc.id,
                    "username": acc.username,
                    "display_name": acc.display_name or acc.username,
                    "proxy_id": acc.proxy_id,
                    "proxy": proxy_str,
                    "error": "Cookie hết hạn (EXPIRED - Bị logout)",
                    "videos": [],
                    "scanned_at": datetime.now().isoformat(),
                }

            body_text = await page.evaluate("() => document.body.innerText || ''")
            row_texts = await page.evaluate(r'''() => {
                const rows = Array.from(document.querySelectorAll('[role="row"], tr, div[class*="table-row"], div[data-tt*="Post"]'));
                return rows.map(r => (r.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
            }''')
            videos = parse_studio_content_lines(body_text)

            # Bổ sung đối chiếu text từng hàng DOM để bắt chính xác badge Nguyên tác / Hạn chế nếu nằm ngoài anchor
            for v in videos:
                title_snippet = (v.get("title") or "")[:24].lower()
                if title_snippet:
                    matched_row = next((rt for rt in row_texts if title_snippet in rt.lower()), "")
                    if matched_row:
                        r_flags = detect_video_restriction_flags(matched_row)
                        if r_flags["is_restricted"]:
                            v["is_unoriginal"] = v.get("is_unoriginal") or r_flags["is_unoriginal"]
                            v["is_restricted"] = True
                            v["restriction_reason"] = r_flags["restriction_reason"] or v.get("restriction_reason")

            # Quét Profile lấy Followers và Likes tổng
            await page.goto(f"https://www.tiktok.com/@{acc.username}", wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(3.0)
            prof = await page.evaluate('''() => {
                const getTxt = (sel) => document.querySelector(sel)?.innerText?.trim() || '0';
                return {
                    followers: getTxt('[data-e2e="followers-count"]'),
                    likes: getTxt('[data-e2e="likes-count"]')
                };
            }''')

            followers_num = parse_tiktok_number(prof.get("followers"))
            likes_num = parse_tiktok_number(prof.get("likes"))
            health = evaluate_channel_health(videos)

            # Cập nhật DB Account
            acc.followers_count = followers_num
            if likes_num > 0 or (acc.total_likes or 0) == 0:
                acc.total_likes = likes_num
            acc.avg_recent_views = health["avg_views"]
            acc.cookie_status = "LIVE"
            acc.last_active_at = datetime.utcnow()

            unoriginal_count = sum(1 for v in videos if v.get("is_unoriginal"))
            restricted_count = sum(1 for v in videos if v.get("is_restricted"))
            # Nếu body_text toàn trang chứa cảnh báo nguyên tác nhưng chưa gắn được vào row cụ thể, vẫn cảnh báo ở cấp kênh
            page_flags = detect_video_restriction_flags(body_text)
            if restricted_count == 0 and page_flags["is_restricted"]:
                restricted_count = 1
                if page_flags["is_unoriginal"]:
                    unoriginal_count = 1

            channel_entry = {
                "id": acc.id,
                "username": acc.username,
                "display_name": acc.display_name or acc.username,
                "proxy_id": acc.proxy_id,
                "proxy": proxy_str,
                "followers": followers_num,
                "likes": likes_num,
                "total_videos": len(videos),
                "public_videos_count": len([v for v in videos if v.get("is_public")]),
                "unoriginal_count": unoriginal_count,
                "restricted_count": restricted_count,
                "restriction_reason": page_flags.get("restriction_reason") if restricted_count > 0 else None,
                "latest_video": videos[0] if len(videos) >= 1 else None,
                "prev_video": videos[1] if len(videos) >= 2 else None,
                "videos": videos[:15],
                "status_code": health["status_code"],
                "status_label": health["status_label"],
                "max_views": health["max_views"],
                "total_views": health["total_views"],
                "avg_views": health["avg_views"],
                "scanned_at": datetime.now().isoformat(),
                "error": None,
            }

            # Cập nhật cache báo cáo trong AppSetting
            await AnalyticsService._upsert_cached_channel(db, channel_entry)
            await db.commit()
            return channel_entry

        except Exception as e:
            logger.error(f"[ANALYTICS] Lỗi quét kênh #{account_id}: {e}")
            err_entry = {
                "id": acc.id,
                "username": acc.username,
                "display_name": acc.display_name or acc.username,
                "proxy_id": acc.proxy_id,
                "proxy": proxy_str,
                "followers": acc.followers_count or 0,
                "likes": acc.total_likes or 0,
                "videos": [],
                "status_code": "ERROR",
                "status_label": "Lỗi quét",
                "max_views": 0,
                "total_views": 0,
                "avg_views": 0.0,
                "scanned_at": datetime.now().isoformat(),
                "error": str(e),
            }
            await AnalyticsService._upsert_cached_channel(db, err_entry)
            await db.commit()
            return err_entry
        finally:
            try:
                await adapter.close_context()
            except Exception:
                pass

    _cache_lock: Optional[asyncio.Lock] = None

    @classmethod
    def _get_cache_lock(cls) -> asyncio.Lock:
        if cls._cache_lock is None:
            cls._cache_lock = asyncio.Lock()
        return cls._cache_lock

    @staticmethod
    async def _upsert_cached_channel(db: AsyncSession, channel_entry: Dict[str, Any]) -> None:
        async with AnalyticsService._get_cache_lock():
            setting = await db.get(AppSetting, ANALYTICS_CACHE_KEY)
            cached: Dict[str, Any] = {}
            if setting and setting.value:
                try:
                    cached = json.loads(setting.value)
                except Exception:
                    cached = {}

            cached[str(channel_entry["id"])] = channel_entry
            serialized = json.dumps(cached, ensure_ascii=False)
            if setting:
                setting.value = serialized
            else:
                db.add(AppSetting(key=ANALYTICS_CACHE_KEY, value=serialized))

    @staticmethod
    async def _wait_for_studio_content_ready(page, account_id: int, timeout_sec: float = 22.0) -> str:
        """
        Chủ động chờ trang TikTok Studio Content render xong danh sách bài đăng (React SPA + proxy).
        Trả về: 'READY', 'EXPIRED', 'EMPTY', hoặc 'TIMEOUT'.
        """
        deadline = asyncio.get_running_loop().time() + timeout_sec
        empty_markers = (
            "chưa có bài đăng",
            "không có bài đăng",
            "tải video đầu tiên",
            "no posts yet",
            "no videos yet",
            "upload your first video",
        )
        while asyncio.get_running_loop().time() < deadline:
            cur_url = (page.url or "").lower()
            if "/login" in cur_url or "/signup" in cur_url:
                return "EXPIRED"
            try:
                body_low = (await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")) or ""
                if any(m in body_low for m in VISIBILITY_MARKERS):
                    # Đã xuất hiện ít nhất 1 cột Quyền riêng tư -> chờ thêm 1.5s cho UI ổn định
                    await asyncio.sleep(1.5)
                    return "READY"
                if any(em in body_low for em in empty_markers):
                    return "EMPTY"
            except Exception:
                pass
            await asyncio.sleep(0.5)

        try:
            preview = (await page.evaluate("() => (document.body?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 180)")) or ""
        except Exception:
            preview = ""
        logger.warning(
            f"Acc #{account_id}: Hết {timeout_sec:.0f}s chờ TikTok Studio Content tải danh sách video "
            f"(URL: {page.url}, preview: '{preview}')"
        )
        return "TIMEOUT"

    @staticmethod
    async def _locate_video_row_in_studio(page, video_title: str) -> Tuple[Any, str]:
        """
        Định vị chính xác phần tử hàng nhỏ nhất (innermost row) chứa cả tiêu đề video và cột Quyền riêng tư.
        Hỗ trợ cuộn lazy-load tối đa 3 lần để tìm các video nằm phía dưới bảng.
        """
        normalized_title = " ".join((video_title or "").split()).strip()
        if not normalized_title:
            return None, ""

        # Tạo các đoạn tìm kiếm từ dài -> ngắn (tránh vỡ match do TikTok cắt bớt chữ hoặc emoji cuối)
        no_hash = normalized_title.split("#")[0].strip()
        raw_candidates = [
            normalized_title[:40],
            normalized_title[:28],
            normalized_title[:18],
            no_hash[:32] if len(no_hash) >= 8 else "",
            no_hash[:18] if len(no_hash) >= 8 else "",
        ]
        snippets: List[str] = []
        for s in raw_candidates:
            s_clean = s.strip().lower()
            if len(s_clean) >= 6 and s_clean not in snippets:
                snippets.append(s_clean)
        if not snippets:
            snippets = [normalized_title.lower()]

        markers = list(VISIBILITY_MARKERS)

        # Đưa scroll về đầu trang trước khi quét tìm hàng để không bỏ sót hàng ở phía trên
        await AnalyticsService._scroll_studio_container(page, action="top")
        await asyncio.sleep(0.25)

        stable_bottom = 0
        for scroll_try in range(25):
            try:
                found_text = await page.evaluate(
                    """({ snippets, markers }) => {
                        document.querySelectorAll('[data-agy-hide-row]').forEach(el => el.removeAttribute('data-agy-hide-row'));
                        const norm = (t) => (t || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                        const candidates = Array.from(document.querySelectorAll(
                            'tr, [role="row"], [data-tt*="Post"], div[class*="row" i], div[class*="post" i], div[class*="item" i], div'
                        ));

                        const publicMarkers = ['mọi người', 'everyone', 'public', 'bạn bè', 'friends', 'công khai'];

                        for (const snip of snippets) {
                            let bestPublicEl = null;
                            let bestPublicLen = Infinity;
                            let bestAnyEl = null;
                            let bestAnyLen = Infinity;
                            for (const el of candidates) {
                                const rect = el.getBoundingClientRect();
                                if (rect.width < 280 || rect.height < 36 || rect.height > 360) continue;
                                const txt = norm(el.innerText);
                                if (!txt || txt.length > 1500) continue;
                                if (!txt.includes(snip)) continue;
                                if (!markers.some(m => txt.includes(m))) continue;
                                const isPub = publicMarkers.some(pm => txt.includes(pm));
                                if (isPub && txt.length < bestPublicLen) {
                                    bestPublicLen = txt.length;
                                    bestPublicEl = el;
                                }
                                if (txt.length < bestAnyLen) {
                                    bestAnyLen = txt.length;
                                    bestAnyEl = el;
                                }
                            }
                            const chosen = bestPublicEl || bestAnyEl;
                            if (chosen) {
                                chosen.setAttribute('data-agy-hide-row', '1');
                                return chosen.innerText || '';
                            }
                        }
                        return '';
                    }""",
                    {"snippets": snippets, "markers": markers},
                )
                if found_text:
                    loc = page.locator("[data-agy-hide-row='1']").first
                    if await loc.count() > 0:
                        return loc, found_text
            except Exception:
                pass

            # Chưa thấy -> cuộn đúng khung danh sách video xuống thêm 1 bước
            if scroll_try < 24:
                info = await AnalyticsService._scroll_studio_container(page, action="step")
                await asyncio.sleep(1.0 if info.get("at_bottom") else 0.7)
                if info.get("at_bottom") and not info.get("moved"):
                    stable_bottom += 1
                    if stable_bottom >= 2:
                        break
                else:
                    stable_bottom = 0

        return None, ""

    @staticmethod
    async def _set_video_private_in_studio(page, video_title: str, account_id: int) -> Tuple[bool, str]:
        """Tìm đúng hàng video trên TikTok Studio Content và chuyển quyền riêng tư sang Chỉ mình tôi."""
        snippet = " ".join((video_title or "").split()).strip()[:36]
        if not snippet:
            return False, "Thiếu tiêu đề video để định vị"

        target_row, initial_row_text = await AnalyticsService._locate_video_row_in_studio(page, video_title)
        if target_row is None:
            logger.warning(f"Acc #{account_id}: Không tìm thấy hàng video '{snippet[:30]}' trên TikTok Studio Content.")
            return False, f"Không tìm thấy video '{snippet[:28]}...' trên TikTok Studio Content"

        return await AnalyticsService._set_row_private_in_studio(
            page=page,
            target_row=target_row,
            initial_row_text=initial_row_text,
            video_title=video_title,
            account_id=account_id,
        )

    @staticmethod
    async def _set_row_private_in_studio(
        page,
        target_row,
        initial_row_text: str,
        video_title: str,
        account_id: int,
    ) -> Tuple[bool, str]:
        """Chuyển quyền riêng tư của 1 hàng DOM đã định vị sẵn trên TikTok Studio Content sang Chỉ mình tôi."""
        snippet = " ".join((video_title or "").split()).strip()[:36] or "clip"
        private_markers = ("chỉ mình tôi", "chỉ mình bạn", "only you", "only me", "private")
        public_markers = ("mọi người", "everyone", "public", "bạn bè", "friends", "công khai")

        try:
            await target_row.scroll_into_view_if_needed()
            await target_row.hover(force=True)
            await asyncio.sleep(0.4)
        except Exception:
            pass

        def _is_row_private(txt: str) -> bool:
            low = (txt or "").lower()
            return any(p in low for p in private_markers) and not any(pub in low for pub in public_markers)

        # Nếu đã ở chế độ Riêng tư sẵn thì bỏ qua
        if _is_row_private(initial_row_text):
            return True, "Đã ở chế độ Riêng tư trước đó"

        async def _pick_private_option() -> bool:
            opt_selectors = (
                "[role='listbox'] [role='option']:has-text('Chỉ mình tôi')",
                "[role='listbox'] [role='option']:has-text('Chỉ mình bạn')",
                "[role='listbox'] [role='option']:has-text('Only you')",
                "[role='listbox'] [role='option']:has-text('Only me')",
                "[role='listbox'] [role='option']:has-text('Private')",
                "[role='option']:has-text('Chỉ mình tôi')",
                "[role='option']:has-text('Chỉ mình bạn')",
                "[role='option']:has-text('Only you')",
                "[role='option']:has-text('Only me')",
                "[role='menuitem']:has-text('Chỉ mình tôi')",
                "[role='menuitem']:has-text('Chỉ mình bạn')",
                "[role='menuitem']:has-text('Only you')",
                "div.Select__item:has-text('Chỉ mình tôi')",
                "div.Select__item:has-text('Chỉ mình bạn')",
                "div[class*='option' i]:has-text('Chỉ mình tôi')",
                "div[class*='option' i]:has-text('Chỉ mình bạn')",
                "div[class*='option' i]:has-text('Only you')",
                "div[class*='TUXSelect'] :text('Chỉ mình tôi')",
                "div[class*='TUXSelect'] :text('Chỉ mình bạn')",
                "div[class*='TUXSelect'] :text('Only you')",
                "li:has-text('Chỉ mình tôi')",
                "li:has-text('Chỉ mình bạn')",
                "li:has-text('Only you')",
                "label:has-text('Chỉ mình tôi')",
                "label:has-text('Chỉ mình bạn')",
                "label:has-text('Only you')",
            )
            for o_sel in opt_selectors:
                try:
                    opt = page.locator(o_sel).last
                    if await opt.count() > 0 and await opt.is_visible(timeout=500):
                        await opt.click(force=True)
                        await asyncio.sleep(0.8)
                        return True
                except Exception:
                    continue

            # Fallback cuối cho TUX Portal popover mới: tìm phần tử text khớp chính xác đang visible
            try:
                exact_pat = re.compile(r"^\s*(Chỉ mình tôi|Chỉ mình bạn|Only you|Only me|Private)\s*$", re.I)
                matches = page.get_by_text(exact_pat)
                cnt = await matches.count()
                for idx in range(cnt - 1, -1, -1):
                    cand = matches.nth(idx)
                    if await cand.is_visible(timeout=400):
                        await cand.click(force=True)
                        await asyncio.sleep(0.8)
                        return True
            except Exception:
                pass
            return False

        # Cách 1: Click trực tiếp dropdown Quyền riêng tư trong hàng
        clicked_option = False
        direct_triggers = [
            target_row.locator("button[role='combobox']").first,
            target_row.locator("div[role='combobox']").first,
            target_row.locator("[aria-haspopup='listbox']").first,
            target_row.locator("[data-e2e*='privacy']").first,
            target_row.locator("button.Select__trigger").first,
            target_row.locator("div.TUXSelect").first,
            target_row.locator("button:has-text('Mọi người')").first,
            target_row.locator("button:has-text('Everyone')").first,
            target_row.locator("button:has-text('Bạn bè')").first,
            target_row.locator("button:has-text('Friends')").first,
            target_row.locator("[class*='select' i]:has-text('Mọi người')").first,
            target_row.locator("[class*='select' i]:has-text('Everyone')").first,
            target_row.get_by_text(re.compile(r"^\s*(Mọi người|Everyone|Bạn bè|Friends|Công khai|Public)\s*$", re.I)).first,
        ]
        for trig in direct_triggers:
            try:
                if await trig.count() > 0 and await trig.is_visible(timeout=500):
                    await trig.click(force=True)
                    await asyncio.sleep(0.8)
                    if await _pick_private_option():
                        clicked_option = True
                        break
            except Exception:
                continue

        # Cách 2: Nếu không có dropdown trực tiếp, mở menu '...' -> Cài đặt quyền riêng tư
        if not clicked_option:
            try:
                await target_row.hover(force=True)
                await asyncio.sleep(0.3)
            except Exception:
                pass
            for more_sel in (
                "button[aria-label*='More' i]",
                "button[aria-label*='Thêm' i]",
                "[data-e2e*='more']",
                "button:has-text('...')",
                "[role='button'][aria-haspopup='menu']",
                "button:last-of-type",
            ):
                try:
                    more_btn = target_row.locator(more_sel).last
                    if await more_btn.count() > 0 and await more_btn.is_visible(timeout=400):
                        await more_btn.click(force=True)
                        await asyncio.sleep(0.7)
                        for priv_menu in (
                            ":text('Cài đặt quyền riêng tư')",
                            ":text('Quyền riêng tư')",
                            ":text('Privacy settings')",
                        ):
                            pm = page.locator(priv_menu).last
                            if await pm.count() > 0 and await pm.is_visible(timeout=600):
                                await pm.click(force=True)
                                await asyncio.sleep(0.8)
                                if await _pick_private_option():
                                    for save_sel in (
                                        "button:text-is('Xong')",
                                        "button:text-is('Lưu')",
                                        "button:text-is('Save')",
                                        "button:text-is('Done')",
                                    ):
                                        sb = page.locator(save_sel).last
                                        if await sb.count() > 0 and await sb.is_visible(timeout=500):
                                            await sb.click(force=True)
                                            await asyncio.sleep(0.7)
                                            break
                                    clicked_option = True
                                    break
                        if clicked_option:
                            break
                except Exception:
                    continue

        if not clicked_option:
            logger.warning(f"Acc #{account_id}: Không tìm thấy nút/dropdown chuyển quyền riêng tư cho '{snippet[:30]}'.")
            return False, f"Không tìm thấy nút chuyển quyền riêng tư cho '{snippet[:25]}...'"

        # Bấm nút xác nhận nếu TikTok hỏi lại trong dialog
        for confirm_sel in (
            "div[role='dialog'] button:text-is('Xác nhận')",
            "div[role='dialog'] button:text-is('Lưu')",
            "div[role='dialog'] button:text-is('Confirm')",
            "div[role='dialog'] button:text-is('Save')",
        ):
            try:
                cb = page.locator(confirm_sel).last
                if await cb.count() > 0 and await cb.is_visible(timeout=500):
                    await cb.click(force=True)
                    await asyncio.sleep(0.7)
            except Exception:
                pass

        # Xác minh thực tế trên DOM hàng đã đổi sang Riêng tư (tối đa 4s)
        verified = False
        for _ in range(8):
            try:
                cur_txt = await target_row.inner_text()
                if _is_row_private(cur_txt):
                    verified = True
                    break
            except Exception:
                pass
            await asyncio.sleep(0.5)

        if not verified:
            logger.warning(f"Acc #{account_id}: Đã bấm chọn Riêng tư cho '{snippet[:30]}' nhưng UI chưa xác nhận đổi trạng thái.")
            return False, f"Chưa xác nhận chuyển được sang Riêng tư cho '{snippet[:25]}...'"

        logger.info(f"Acc #{account_id}: Đã ẩn & xác minh clip '{snippet[:35]}' sang Riêng tư (Chỉ mình tôi).")
        return True, "Đã chuyển sang Chỉ mình tôi"

    @staticmethod
    async def _scroll_and_collect_studio_videos(page, account_id: int, max_scrolls: int = 8) -> List[Dict[str, Any]]:
        """
        Cuộn tải toàn bộ danh sách bài đăng trên TikTok Studio Content (hỗ trợ infinite scroll / lazy-load),
        trích xuất đầy đủ video kèm trạng thái Quyền riêng tư, lượt xem, thời gian đăng và cảnh báo hạn chế.
        """
        prev_metric = (0, 0)
        stable_rounds = 0
        for step in range(max_scrolls):
            try:
                metric = await page.evaluate(
                    """() => {
                        const scroller = document.scrollingElement || document.documentElement;
                        window.scrollTo(0, scroller.scrollHeight);
                        let innerSum = 0;
                        document.querySelectorAll('div').forEach(d => {
                            if (d.scrollHeight > d.clientHeight + 80 && d.clientHeight > 200) {
                                d.scrollTop = d.scrollHeight;
                                innerSum += d.scrollHeight;
                            }
                        });
                        const rowCount = document.querySelectorAll('[role="row"], tr, div[class*="table-row"], div[data-tt*="Post"]').length;
                        return [scroller.scrollHeight + innerSum, rowCount];
                    }"""
                )
                cur_metric = (int(metric[0]), int(metric[1]))
            except Exception:
                break
            await asyncio.sleep(1.2)
            if cur_metric == prev_metric:
                stable_rounds += 1
                if stable_rounds >= 2:
                    break
            else:
                stable_rounds = 0
                prev_metric = cur_metric

        body_text = await page.evaluate("() => document.body.innerText || ''")
        row_texts = await page.evaluate(
            r'''() => {
                const rows = Array.from(document.querySelectorAll('[role="row"], tr, div[class*="table-row"], div[data-tt*="Post"]'));
                return rows.map(r => (r.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean);
            }'''
        )
        videos = parse_studio_content_lines(body_text)

        for v in videos:
            title_snippet = (v.get("title") or "")[:24].lower()
            if title_snippet:
                matched_row = next((rt for rt in row_texts if title_snippet in rt.lower()), "")
                if matched_row:
                    r_flags = detect_video_restriction_flags(matched_row)
                    if r_flags["is_restricted"]:
                        v["is_unoriginal"] = v.get("is_unoriginal") or r_flags["is_unoriginal"]
                        v["is_restricted"] = True
                        v["restriction_reason"] = r_flags["restriction_reason"] or v.get("restriction_reason")

        # Cuộn trở về đầu trang để bắt đầu thao tác ẩn từ trên xuống
        try:
            await page.evaluate(
                """() => {
                    window.scrollTo(0, 0);
                    document.querySelectorAll('div').forEach(d => {
                        if (d.scrollTop > 0) d.scrollTop = 0;
                    });
                }"""
            )
            await asyncio.sleep(0.5)
        except Exception:
            pass

        logger.info(
            f"Acc #{account_id}: Quét live TikTok Studio Content thu được {len(videos)} clip "
            f"({sum(1 for v in videos if v.get('is_public'))} công khai)."
        )
        return videos

    @staticmethod
    async def _collect_dom_fallback_videos(page, existing_videos: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Quét trực tiếp từng hàng DOM trên TikTok Studio Content để bổ sung các clip Công khai
        mà parser theo dòng text (parse_studio_content_lines) có thể bỏ sót do lệch định dạng.
        """
        rows_data = await page.evaluate(
            """() => {
                const pub = ['mọi người', 'everyone', 'public', 'bạn bè', 'friends', 'công khai'];
                const priv = ['chỉ mình tôi', 'chỉ mình bạn', 'only you', 'only me', 'private'];
                const rows = Array.from(document.querySelectorAll('[role="row"], tr, [data-tt*="Post"], div[class*="table-row" i], div[class*="row" i]'));
                const out = [];
                for (const r of rows) {
                    const rect = r.getBoundingClientRect();
                    if (rect.width < 280 || rect.height < 36 || rect.height > 360) continue;
                    const raw = (r.innerText || '').trim();
                    if (!raw || raw.length > 1500) continue;
                    const low = raw.toLowerCase();
                    if (!pub.some(m => low.includes(m)) || priv.some(m => low.includes(m))) continue;
                    const lines = raw.split(/\\n+/).map(s => s.trim()).filter(Boolean);
                    const title = lines.find(l => l.length >= 4 && !/^\\d{1,2}:\\d{2}$/.test(l)) || '';
                    if (!title) continue;
                    let visLine = '';
                    let viewsLine = '0';
                    let dateLine = '';
                    for (let idx = 0; idx < lines.length; idx++) {
                        const ll = lines[idx].toLowerCase();
                        if (pub.some(m => ll === m || ll.includes(m))) {
                            visLine = lines[idx];
                            if (idx > 0 && lines[idx - 1] !== title) dateLine = lines[idx - 1];
                            if (idx + 1 < lines.length) viewsLine = lines[idx + 1];
                            break;
                        }
                    }
                    out.push({ title, visLine, viewsLine, dateLine, raw });
                }
                return out;
            }"""
        )
        merged = list(existing_videos or [])
        existing_snips = {(v.get("title") or "")[:24].strip().lower() for v in merged}
        for item in (rows_data or []):
            title = (item.get("title") or "").strip()
            snip = title[:24].strip().lower()
            if not snip or snip in existing_snips:
                continue
            r_flags = detect_video_restriction_flags(item.get("raw") or "")
            merged.append({
                "duration": "",
                "title": title,
                "created_at": item.get("dateLine") or "",
                "visibility": item.get("visLine") or "Mọi người",
                "is_public": True,
                "views": parse_tiktok_number(item.get("viewsLine")),
                "likes": 0,
                "comments": 0,
                "is_unoriginal": r_flags["is_unoriginal"],
                "is_restricted": r_flags["is_restricted"],
                "restriction_reason": r_flags["restriction_reason"],
            })
            existing_snips.add(snip)
        return merged

    @staticmethod
    async def _advance_studio_content_page(page, next_page_num: int) -> bool:
        """Tìm và bấm nút sang trang tiếp theo / Xem thêm trên TikTok Studio Content nếu còn."""
        next_selectors = (
            "button:has-text('Xem thêm')",
            "button:has-text('Tải thêm')",
            "button:has-text('Load more')",
            "button[aria-label*='Next' i]",
            "button[aria-label*='Trang tiếp' i]",
            "button[aria-label*='Sau' i]",
            "[class*='pagination' i] button:last-of-type",
            f"[class*='pagination' i] button:text-is('{next_page_num}')",
            f"nav button:text-is('{next_page_num}')",
        )
        for sel in next_selectors:
            try:
                btn = page.locator(sel).last
                if await btn.count() > 0 and await btn.is_visible(timeout=500):
                    disabled_attr = await btn.get_attribute("disabled")
                    aria_disabled = await btn.get_attribute("aria-disabled")
                    if disabled_attr is not None or aria_disabled == "true" or not await btn.is_enabled():
                        continue
                    await btn.scroll_into_view_if_needed()
                    await btn.click()
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    async def _scroll_studio_container(page, action: str = "step") -> Dict[str, Any]:
        """
        Cuộn đúng scroll container thực sự của bảng video trên TikTok Studio Content
        (tránh cuộn nhầm các div overflow:hidden hoặc nhảy cóc qua hàng trong virtualized list).
        """
        try:
            return await page.evaluate(
                """(action) => {
                    const isScrollable = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        const oy = (st.overflowY || '').toLowerCase();
                        return (oy === 'auto' || oy === 'scroll' || oy === 'overlay') && (el.scrollHeight > el.clientHeight + 20);
                    };

                    const findScroller = () => {
                        const row = document.querySelector('[role="row"], tr, [data-tt*="Post"], div[class*="table-row" i]');
                        let cur = row ? row.parentElement : null;
                        while (cur && cur !== document.body && cur !== document.documentElement) {
                            if (isScrollable(cur) && cur.clientHeight >= 220) {
                                return cur;
                            }
                            cur = cur.parentElement;
                        }
                        let best = null;
                        let bestArea = 0;
                        for (const d of document.querySelectorAll('div, main, section')) {
                            if (isScrollable(d) && d.clientHeight >= 240 && d.clientWidth >= 320) {
                                const area = d.clientWidth * d.clientHeight;
                                if (area > bestArea) {
                                    bestArea = area;
                                    best = d;
                                }
                            }
                        }
                        return best || document.scrollingElement || document.documentElement;
                    };

                    const scroller = findScroller();
                    const docScroller = document.scrollingElement || document.documentElement;

                    if (action === 'top') {
                        window.scrollTo(0, 0);
                        if (scroller) scroller.scrollTop = 0;
                        return {
                            moved: false,
                            at_bottom: false,
                            scroll_top: 0,
                            scroll_height: scroller ? scroller.scrollHeight : docScroller.scrollHeight,
                            client_height: scroller ? scroller.clientHeight : window.innerHeight,
                        };
                    }

                    const clientH = scroller ? scroller.clientHeight : window.innerHeight;
                    const stepPx = Math.max(360, Math.floor(clientH * 0.65));
                    const beforeTop = scroller ? scroller.scrollTop : window.scrollY;
                    const beforeWin = window.scrollY;

                    if (scroller && scroller !== docScroller && scroller !== document.body) {
                        scroller.scrollTop = Math.min(scroller.scrollHeight, scroller.scrollTop + stepPx);
                    } else {
                        window.scrollBy(0, stepPx);
                    }

                    const afterTop = scroller ? scroller.scrollTop : window.scrollY;
                    const afterWin = window.scrollY;
                    const sHeight = scroller ? scroller.scrollHeight : docScroller.scrollHeight;
                    const curTop = (scroller && scroller !== docScroller && scroller !== document.body) ? afterTop : afterWin;
                    const moved = Math.abs(afterTop - beforeTop) > 2 || Math.abs(afterWin - beforeWin) > 2;
                    const atBottom = (curTop + clientH) >= (sHeight - 40);

                    return {
                        moved,
                        at_bottom: atBottom,
                        scroll_top: Math.round(curTop),
                        scroll_height: Math.round(sHeight),
                        client_height: Math.round(clientH),
                    };
                }""",
                action,
            )
        except Exception:
            return {"moved": False, "at_bottom": True, "scroll_top": 0, "scroll_height": 0, "client_height": 0}

    @staticmethod
    async def _extract_visible_studio_rows(page) -> List[Dict[str, Any]]:
        """
        Trích xuất tất cả các hàng video (innermost DOM rows) đang hiển thị trong viewport hiện tại
        và gắn thuộc tính `data-agy-scan-idx` để có thể ẩn trực tiếp từng hàng mà không cần reset scroll.
        """
        raw_rows = await page.evaluate(
            """() => {
                document.querySelectorAll('[data-agy-scan-idx]').forEach(el => el.removeAttribute('data-agy-scan-idx'));
                const pub = ['mọi người', 'everyone', 'public', 'bạn bè', 'friends', 'công khai'];
                const priv = ['chỉ mình tôi', 'chỉ mình bạn', 'only you', 'only me', 'private'];
                const allMarkers = [...pub, ...priv];

                const candidates = Array.from(document.querySelectorAll(
                    '[role="row"], tr, [data-tt*="Post"], div[class*="table-row" i], div[class*="row" i], div[class*="post" i], div[class*="item" i]'
                ));

                const valid = [];
                for (const el of candidates) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width < 280 || rect.height < 36 || rect.height > 380) continue;
                    const raw = (el.innerText || '').trim();
                    if (!raw || raw.length > 1500) continue;
                    const low = raw.toLowerCase();
                    if (!allMarkers.some(m => low.includes(m))) continue;
                    valid.push({ el, rect, raw });
                }

                // Chỉ giữ innermost rows (loại bỏ các container cha bao nhiều hàng)
                const innermost = valid.filter((item) =>
                    !valid.some((other) => other.el !== item.el && item.el.contains(other.el))
                );
                innermost.sort((a, b) => a.rect.top - b.rect.top);

                const out = [];
                innermost.forEach((item, idx) => {
                    item.el.setAttribute('data-agy-scan-idx', String(idx));
                    const lines = item.raw.split(/\\n+/).map(s => s.trim()).filter(Boolean);
                    const lowRaw = item.raw.toLowerCase();
                    const hasPub = pub.some(m => lowRaw.includes(m));
                    const hasPriv = priv.some(m => lowRaw.includes(m));
                    const isPublic = hasPub && !hasPriv;

                    let duration = '';
                    let title = '';
                    let visLine = '';
                    let viewsLine = '0';
                    let visIdx = -1;

                    for (let i = 0; i < lines.length; i++) {
                        const l = lines[i];
                        const ll = l.toLowerCase();
                        if (!duration && /^\\d{1,2}:\\d{2}$/.test(l)) {
                            duration = l;
                            continue;
                        }
                        if (visIdx < 0 && allMarkers.some(m => ll === m || ll.includes(m))) {
                            visIdx = i;
                            visLine = l;
                            if (i + 1 < lines.length) viewsLine = lines[i + 1];
                        }
                    }

                    for (const l of lines) {
                        const ll = l.toLowerCase();
                        if (/^\\d{1,2}:\\d{2}$/.test(l)) continue;
                        if (allMarkers.some(m => ll === m)) continue;
                        if (l.length >= 2) {
                            title = l;
                            break;
                        }
                    }

                    out.push({
                        scanIdx: idx,
                        raw: item.raw,
                        lines,
                        title: title || (lines[0] || ''),
                        duration,
                        visLine,
                        isPublic,
                        viewsLine,
                    });
                });
                return out;
            }"""
        )

        parsed_rows: List[Dict[str, Any]] = []
        now_ref = datetime.now()
        for item in (raw_rows or []):
            title = (item.get("title") or "").strip()
            lines = item.get("lines") or []
            created_at = ""
            for l in lines:
                if parse_studio_created_at(l, now=now_ref) is not None:
                    created_at = l
                    break
            raw_text = item.get("raw") or ""
            r_flags = detect_video_restriction_flags(raw_text)
            duration = item.get("duration") or ""
            views_num = parse_tiktok_number(item.get("viewsLine"))
            row_key = f"{title[:40].lower()}|{created_at.lower()}|{duration}"
            parsed_rows.append({
                "scan_idx": item.get("scanIdx"),
                "row_key": row_key,
                "raw": raw_text,
                "duration": duration,
                "title": title,
                "created_at": created_at,
                "visibility": item.get("visLine") or ("Mọi người" if item.get("isPublic") else "Chỉ mình tôi"),
                "is_public": bool(item.get("isPublic")),
                "views": views_num,
                "likes": 0,
                "comments": 0,
                "is_unoriginal": r_flags["is_unoriginal"],
                "is_restricted": r_flags["is_restricted"],
                "restriction_reason": r_flags["restriction_reason"],
            })
        return parsed_rows

    @classmethod
    async def _sweep_and_hide_studio_videos(
        cls,
        page,
        account_id: int,
        mode: str = "all",
        filter_cfg: Optional[Dict[str, Any]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        max_pages: int = 30,
        max_passes: int = 3,
    ) -> Dict[str, Any]:
        """
        Engine quét cuốn chiếu từng khung hình (Viewport-by-Viewport Sweep) + Ẩn trực tiếp tại chỗ
        + Verification Pass cho TikTok Studio Content.
        Khắc phục triệt để việc bỏ sót clip do Virtual Scrolling / Lazy-Load / trùng tiêu đề.
        """
        max_v = int((filter_cfg or {}).get("max_views", 200))
        min_age = float((filter_cfg or {}).get("min_age_hours", 24.0))
        inc_low = bool((filter_cfg or {}).get("include_low_views", True))
        inc_restr = bool((filter_cfg or {}).get("include_restricted", True))

        collected_by_key: Dict[str, Dict[str, Any]] = {}
        failed_row_keys: set[str] = set()
        hidden_titles: List[str] = []
        details: List[Dict[str, Any]] = []
        skipped_young_keys: set[str] = set()
        total_matched_keys: set[str] = set()

        def _is_stopped() -> bool:
            return bool(stop_check and stop_check())

        def _row_matches(row: Dict[str, Any]) -> bool:
            if not row.get("is_public"):
                return False
            if mode == "all":
                return True
            matched = select_videos_to_hide(
                videos=[row],
                mode="filter",
                max_views=max_v,
                min_age_hours=min_age,
                include_low_views=inc_low,
                include_restricted=inc_restr,
            )
            if matched:
                return True
            if inc_low and min_age > 0 and int(row.get("views") or 0) <= max_v:
                skipped_young_keys.add(row["row_key"])
            return False

        for page_num in range(1, max_pages + 1):
            if _is_stopped():
                break

            for pass_num in range(1, max_passes + 1):
                if _is_stopped():
                    break

                pass_hidden = 0
                await cls._scroll_studio_container(page, action="top")
                await asyncio.sleep(0.6)

                prev_view_sig: Tuple[int, Tuple[str, ...]] = (-1, ())
                stable_bottom_rounds = 0

                for scroll_step in range(120):
                    if _is_stopped():
                        break

                    # Tại vị trí scroll hiện tại: ẩn lần lượt TẤT CẢ hàng thỏa điều kiện đang visible
                    for _inner in range(25):
                        if _is_stopped():
                            break
                        visible_rows = await cls._extract_visible_studio_rows(page)
                        for r in visible_rows:
                            rk = r["row_key"]
                            if rk not in collected_by_key:
                                collected_by_key[rk] = {k: v for k, v in r.items() if k not in ("scan_idx", "raw")}

                        next_target = None
                        for r in visible_rows:
                            rk = r["row_key"]
                            if rk in failed_row_keys:
                                continue
                            if _row_matches(r):
                                total_matched_keys.add(rk)
                                next_target = r
                                break

                        if not next_target:
                            break

                        title = next_target["title"]
                        rk = next_target["row_key"]
                        if on_progress:
                            on_progress({
                                "page_num": page_num,
                                "pass_num": pass_num,
                                "title": title,
                                "hidden_count": len(hidden_titles),
                                "failed_count": len(failed_row_keys),
                                "total_found": max(len(total_matched_keys), len(hidden_titles) + len(failed_row_keys)),
                            })

                        row_loc = page.locator(f"[data-agy-scan-idx='{next_target['scan_idx']}']").first
                        ok, msg = await cls._set_row_private_in_studio(
                            page=page,
                            target_row=row_loc,
                            initial_row_text=next_target["raw"],
                            video_title=title,
                            account_id=account_id,
                        )
                        details.append({"title": title, "success": ok, "message": msg})
                        if ok:
                            hidden_titles.append(title)
                            pass_hidden += 1
                            if rk in collected_by_key:
                                collected_by_key[rk]["visibility"] = "Chỉ mình tôi"
                                collected_by_key[rk]["is_public"] = False
                        else:
                            failed_row_keys.add(rk)
                        await asyncio.sleep(0.55)

                    if _is_stopped():
                        break

                    # Viewport hiện tại đã sạch -> cuộn xuống 1 bước gối đầu (65% viewport)
                    scroll_info = await cls._scroll_studio_container(page, action="step")
                    at_bottom = bool(scroll_info.get("at_bottom"))
                    await asyncio.sleep(1.5 if at_bottom else 0.75)

                    after_rows = await cls._extract_visible_studio_rows(page)
                    for r in after_rows:
                        rk = r["row_key"]
                        if rk not in collected_by_key:
                            collected_by_key[rk] = {k: v for k, v in r.items() if k not in ("scan_idx", "raw")}

                    cur_sig = (
                        int(scroll_info.get("scroll_height") or 0),
                        tuple(r["row_key"] for r in after_rows),
                    )
                    if at_bottom and not scroll_info.get("moved") and cur_sig == prev_view_sig:
                        stable_bottom_rounds += 1
                        if stable_bottom_rounds >= 3:
                            break
                    else:
                        stable_bottom_rounds = 0
                        prev_view_sig = cur_sig

                logger.info(
                    f"Acc #{account_id} [Trang {page_num} • Lượt {pass_num}]: "
                    f"Đã ẩn thêm {pass_hidden} clip (tổng đã ẩn {len(hidden_titles)}, quét được {len(collected_by_key)} clip)."
                )
                # Nếu lượt quét toàn bộ từ đầu tới cuối không ẩn thêm clip nào -> đã sạch hoàn toàn trên trang này
                if pass_hidden == 0:
                    break

            if _is_stopped():
                break

            # Kiểm tra xem có nút sang Trang tiếp / Xem thêm để ẩn nốt các clip ở trang sau không
            before_snap = await page.evaluate("() => (document.body?.innerText || '').slice(0, 400)")
            moved = await cls._advance_studio_content_page(page, next_page_num=page_num + 1)
            if not moved:
                break
            await asyncio.sleep(2.5)
            after_snap = await page.evaluate("() => (document.body?.innerText || '').slice(0, 400)")
            if after_snap == before_snap:
                break

        all_videos = list(collected_by_key.values())
        scanned_public_count = sum(1 for v in all_videos if v.get("is_public")) + len(hidden_titles)
        return {
            "hidden_titles": hidden_titles,
            "failed_count": len(failed_row_keys),
            "details": details,
            "live_videos": all_videos,
            "scanned_public_count": scanned_public_count,
            "skipped_young_count": len(skipped_young_keys),
            "total_matched": len(total_matched_keys),
        }

    @classmethod
    async def hide_account_videos_private(
        cls,
        account_id: int,
        db: AsyncSession,
        target_titles: List[str],
        headless: bool = False,
        monitor: str = "secondary",
        filter_cfg: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Mở trực tiếp trình duyệt vào TikTok Studio Content (không chạy nền) và chuyển các clip chỉ định về Riêng tư."""
        if not target_titles and not filter_cfg:
            return {"account_id": account_id, "hidden_count": 0, "failed_count": 0, "details": []}

        # Luôn chạy trực tiếp hiện cửa sổ trình duyệt để tránh lỗi UI/captcha khi chạy ngầm
        headless = False

        acc = await db.get(Account, account_id)
        if not acc:
            raise ValueError(f"Không tìm thấy tài khoản #{account_id}")

        proxy = await db.get(Proxy, acc.proxy_id) if acc.proxy_id else None
        adapter = get_browser_provider(acc.browser_engine)
        left, top, screen_w, screen_h = get_screen_work_area(monitor=monitor)
        window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

        hidden_titles: List[str] = []
        details: List[Dict[str, Any]] = []
        try:
            await ProxyGuard.preflight_proxy_guard(proxy)
            ctx = await adapter.launch_context(acc, proxy=proxy, headless=headless, window_bounds=window_bounds)
            await inject_account_cookies(ctx, acc.credentials_encrypted)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            page.set_default_timeout(25000)

            await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=35000)
            ready_state = await cls._wait_for_studio_content_ready(page, account_id, timeout_sec=22.0)

            if ready_state == "EXPIRED" or "/login" in page.url or "/signup" in page.url:
                acc.cookie_status = "EXPIRED"
                await db.commit()
                return {
                    "account_id": account_id,
                    "hidden_count": 0,
                    "failed_count": len(target_titles),
                    "error": "Cookie hết hạn (EXPIRED)",
                    "details": [],
                }

            if ready_state == "EMPTY":
                return {
                    "account_id": account_id,
                    "hidden_count": 0,
                    "failed_count": 0,
                    "error": "Kênh chưa có bài đăng nào trên TikTok Studio Content",
                    "details": [],
                }

            titles_to_hide = list(target_titles or [])
            live_videos: Optional[List[Dict[str, Any]]] = None
            scanned_public_count = 0
            skipped_young_count = 0

            if filter_cfg is not None:
                sweep_res = await cls._sweep_and_hide_studio_videos(
                    page=page,
                    account_id=account_id,
                    mode="filter",
                    filter_cfg=filter_cfg,
                )
                hidden_titles.extend(sweep_res["hidden_titles"])
                details.extend(sweep_res["details"])
                live_videos = sweep_res["live_videos"]
                scanned_public_count = sweep_res["scanned_public_count"]
                skipped_young_count = sweep_res["skipped_young_count"]
                if not hidden_titles and not details:
                    logger.info(
                        f"Acc #{account_id}: Quét {scanned_public_count} clip công khai, không có clip nào khớp điều kiện ẩn "
                        f"(bỏ qua {skipped_young_count} clip chưa đủ giờ tối thiểu)."
                    )
            else:
                if not titles_to_hide:
                    return {
                        "account_id": account_id,
                        "hidden_count": 0,
                        "failed_count": 0,
                        "scanned_public_count": 0,
                        "skipped_young_count": 0,
                        "details": [],
                    }
                logger.info(
                    f"Acc #{account_id}: Bắt đầu ẩn {len(titles_to_hide)} clip chỉ định trên TikTok Studio Content (state={ready_state})."
                )
                for title in titles_to_hide:
                    ok, msg = await cls._set_video_private_in_studio(page, title, account_id)
                    details.append({"title": title, "success": ok, "message": msg})
                    if ok:
                        hidden_titles.append(title)
                    await asyncio.sleep(0.8)

            # Cập nhật lại cache Analytics cho kênh (ưu tiên live_videos vừa quét nếu có)
            if hidden_titles or live_videos is not None:
                setting = await db.get(AppSetting, ANALYTICS_CACHE_KEY)
                cached: Dict[str, Any] = {}
                if setting and setting.value:
                    try:
                        cached = json.loads(setting.value)
                    except Exception:
                        cached = {}
                entry = cached.get(str(account_id))
                if entry is None and live_videos is not None:
                    entry = {
                        "id": acc.id,
                        "slot_number": acc.slot_number or acc.id,
                        "username": acc.username,
                        "display_name": acc.display_name or acc.username,
                        "videos": live_videos,
                    }
                    cached[str(account_id)] = entry
                if entry is not None:
                    if live_videos is not None:
                        entry["videos"] = live_videos
                        entry["scanned_at"] = datetime.now().isoformat()
                    if isinstance(entry.get("videos"), list):
                        hidden_set = {t.strip() for t in hidden_titles}
                        for v in entry["videos"]:
                            if (v.get("title") or "").strip() in hidden_set:
                                v["visibility"] = "Chỉ mình tôi"
                                v["is_public"] = False
                        if entry.get("latest_video") and (entry["latest_video"].get("title") or "").strip() in hidden_set:
                            entry["latest_video"]["visibility"] = "Chỉ mình tôi"
                            entry["latest_video"]["is_public"] = False
                        if entry.get("prev_video") and (entry["prev_video"].get("title") or "").strip() in hidden_set:
                            entry["prev_video"]["visibility"] = "Chỉ mình tôi"
                            entry["prev_video"]["is_public"] = False
                        health = evaluate_channel_health(entry["videos"])
                        entry["public_videos_count"] = len([v for v in entry["videos"] if v.get("is_public")])
                        entry["status_code"] = health["status_code"]
                        entry["status_label"] = health["status_label"]
                        entry["max_views"] = health["max_views"]
                        entry["total_views"] = health["total_views"]
                        entry["avg_views"] = health["avg_views"]
                        if entry["videos"]:
                            entry["latest_video"] = entry["videos"][0]
                            entry["prev_video"] = entry["videos"][1] if len(entry["videos"]) > 1 else None
                    serialized = json.dumps(cached, ensure_ascii=False)
                    if setting:
                        setting.value = serialized
                    else:
                        db.add(AppSetting(key=ANALYTICS_CACHE_KEY, value=serialized))
                await db.commit()

            return {
                "account_id": account_id,
                "hidden_count": len(hidden_titles),
                "failed_count": sum(1 for d in details if not d.get("success")),
                "scanned_public_count": scanned_public_count,
                "skipped_young_count": skipped_young_count,
                "details": details,
            }
        finally:
            try:
                await adapter.close_context()
            except Exception:
                pass

    @staticmethod
    async def get_full_report(db: AsyncSession) -> Dict[str, Any]:
        """Lấy báo cáo tổng hợp từ DB + kết quả quét gần nhất."""
        accs_res = await db.execute(select(Account).order_by(Account.id.asc()))
        accounts = [a for a in accs_res.scalars().all() if not getattr(a, "is_archived", False)]
        proxies_map = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}

        setting = await db.get(AppSetting, ANALYTICS_CACHE_KEY)
        cached: Dict[str, Any] = {}
        if setting and setting.value:
            try:
                cached = json.loads(setting.value)
            except Exception:
                cached = {}

        channels: List[Dict[str, Any]] = []
        for acc in accounts:
            proxy = proxies_map.get(acc.proxy_id) if acc.proxy_id else None
            proxy_str = f"{proxy.host}:{proxy.port}" if proxy else None
            entry = cached.get(str(acc.id))

            if entry:
                # Luôn đồng bộ thông tin proxy/username mới nhất từ DB
                entry["slot_number"] = acc.slot_number or acc.id
                entry["proxy_id"] = acc.proxy_id
                entry["proxy"] = proxy_str
                entry["username"] = acc.username
                entry["display_name"] = acc.display_name or acc.username
                channels.append(entry)
            else:
                channels.append({
                    "id": acc.id,
                    "slot_number": acc.slot_number or acc.id,
                    "username": acc.username,
                    "display_name": acc.display_name or acc.username,
                    "proxy_id": acc.proxy_id,
                    "proxy": proxy_str,
                    "followers": acc.followers_count or 0,
                    "likes": acc.total_likes or 0,
                    "total_videos": acc.total_videos or 0,
                    "public_videos_count": 0,
                    "latest_video": None,
                    "prev_video": None,
                    "videos": [],
                    "status_code": "UNSCANNED",
                    "status_label": "Chưa quét",
                    "max_views": 0,
                    "total_views": 0,
                    "avg_views": acc.avg_recent_views or 0.0,
                    "scanned_at": None,
                    "error": None,
                })

        diagnostics = build_diagnostics(channels)
        channels_with_views = sum(1 for c in channels if (c.get("total_views") or 0) > 0)
        channels_zero_views = sum(1 for c in channels if c.get("status_code") == "ZERO_VIEW")
        total_views_sum = sum(c.get("total_views") or 0 for c in channels)
        total_likes_sum = sum(c.get("likes") or 0 for c in channels)

        return {
            "summary": {
                "total_channels": len(channels),
                "channels_with_views": channels_with_views,
                "channels_zero_views": channels_zero_views,
                "total_views": total_views_sum,
                "total_likes": total_likes_sum,
            },
            "diagnostics": diagnostics,
            "channels": channels,
        }
