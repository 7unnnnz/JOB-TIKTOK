import asyncio
import json
import random
import re
from typing import Any, Dict, List, Optional
import httpx
from sqlalchemy import select

from app.core.logging import logger
from app.core.security import decrypt_data
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal, not_archived_clause
from app.services.fingerprint_generator import upgrade_fingerprint_preserve_identity, build_proxy_geo_dict
from app.services.proxy_coordinator import order_items_proxy_safe
from app.services.proxy_service import build_proxy_url


def classify_account_readiness(
    tt_live: bool,
    cookie_status: str,
    has_session: bool,
    proxy_status: Optional[str],
    followers: int,
    videos: int,
    likes: int,
) -> tuple[str, str]:
    """
    Chấm điểm & phân nhóm tài khoản thành:
    - 'READY': LIVE trên TikTok + Cookie LIVE/VALID + Proxy ALIVE + đã có tương tác thật (likes > 0 hoặc followers > 0).
    - 'WARMUP': Chưa đủ điều kiện đăng bài ngay (chết, hết hạn cookie, proxy die/bẩn, kênh trắng 0 video, hoặc 0 tim).
    """
    reasons: List[str] = []
    if not tt_live:
        reasons.append("Nick bị khóa/không tìm thấy trên TikTok")
    if (cookie_status or "").upper() not in ("LIVE", "VALID") or not has_session:
        reasons.append(f"Cookie chưa LIVE ({cookie_status or 'EMPTY'})")
    if proxy_status is not None and proxy_status.upper() != "ALIVE":
        reasons.append(f"Proxy lỗi/bẩn ({proxy_status})")

    if reasons:
        return "WARMUP", " | ".join(reasons)

    if likes > 0 or followers > 0:
        return "READY", f"Đạt chuẩn đăng bài ({videos} vid, {likes} tim, {followers} fol)"
    if videos == 0:
        return "WARMUP", "Kênh trắng (0 video) — Cần warm-up FYP thêm"
    return "WARMUP", f"Có {videos} video nhưng 0 tim/0 fol — Cần nuôi FYP tăng trust"


class DeepAuditService:
    """Kiểm tra chuyên sâu toàn bộ tài khoản (TikTok Public Profile qua Proxy riêng từng nick + DB Cookie + Proxy Trust) và phân nhóm READY / WARMUP."""

    @classmethod
    async def run_deep_audit(cls, account_ids: Optional[List[int]] = None) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            stmt = select(Account).where(not_archived_clause()).order_by(Account.id.asc())
            if account_ids:
                stmt = select(Account).where(Account.id.in_(account_ids)).order_by(Account.id.asc())
            accounts = list((await db.execute(stmt)).scalars().all())
            proxies = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}

        if not accounts:
            return {"success": True, "total": 0, "ready_count": 0, "warmup_count": 0, "results": []}

        ordered_accounts = order_items_proxy_safe(accounts, lambda a: a.proxy_id)
        alive_clean_proxies = [
            p for p in proxies.values()
            if (p.status or "").upper() == "ALIVE" and (p.last_trust_grade or "") != "SPAM"
        ]

        live_stats_map: Dict[int, Dict[str, Any]] = {}
        sem = asyncio.Semaphore(4)

        async def _probe_account(idx: int, acc: Account):
            uname = (acc.username or "").strip().lstrip("@")
            if not uname:
                live_stats_map[acc.id] = {"tt_live": False, "followers": 0, "videos": 0, "likes": 0}
                return

            proxy_obj = proxies.get(acc.proxy_id) if acc.proxy_id else None
            if not proxy_obj and alive_clean_proxies:
                proxy_obj = alive_clean_proxies[idx % len(alive_clean_proxies)]

            proxy_url: Optional[str] = None
            if proxy_obj and (proxy_obj.status or "").upper() not in ("DEAD", "DIRTY_IP"):
                pw = decrypt_data(proxy_obj.password_encrypted) if proxy_obj.password_encrypted else None
                proxy_url = build_proxy_url(proxy_obj.protocol, proxy_obj.host, proxy_obj.port, proxy_obj.username, pw)

            fp = {}
            if acc.fingerprint_config_json:
                try:
                    fp = json.loads(acc.fingerprint_config_json)
                except Exception:
                    fp = {}
            fp, _ = upgrade_fingerprint_preserve_identity(
                fp,
                account_id=acc.id,
                engine=acc.browser_engine or "PATCHRIGHT",
                proxy_geo=build_proxy_geo_dict(proxy_obj),
            )
            ua = str(
                fp.get("userAgent")
                or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
            )

            tt_live = False
            fol = acc.followers_count or 0
            vid = acc.total_videos or 0
            heart = acc.total_likes or 0

            async with sem:
                if idx > 0:
                    await asyncio.sleep(random.uniform(0.4, 1.4))
                try:
                    async with httpx.AsyncClient(proxy=proxy_url, follow_redirects=True, timeout=14.0) as client:
                        resp = await client.get(
                            f"https://www.tiktok.com/@{uname}",
                            headers={
                                "User-Agent": ua,
                                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                            },
                        )
                    html = resp.text if resp.status_code == 200 else ""
                    m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html)
                    if m:
                        data = json.loads(m.group(1))
                        ud = data.get("__DEFAULT_SCOPE__", {}).get("webapp.user-detail", {})
                        sc = ud.get("statusCode")
                        ui = ud.get("userInfo", {})
                        user = ui.get("user", {})
                        stats = ui.get("stats", {})
                        if sc == 0 and user.get("uniqueId"):
                            tt_live = True
                            fol = int(stats.get("followerCount") or 0)
                            vid = int(stats.get("videoCount") or 0)
                            heart = int(stats.get("heartCount") or 0)
                except Exception as e:
                    logger.debug(f"DeepAudit lỗi quét @{uname} (proxy={proxy_obj.id if proxy_obj else 'direct'}): {e}")

            live_stats_map[acc.id] = {"tt_live": tt_live, "followers": fol, "videos": vid, "likes": heart}

        await asyncio.gather(*[_probe_account(i, acc) for i, acc in enumerate(ordered_accounts)])

        results: List[Dict[str, Any]] = []
        ready_cnt = 0
        warmup_cnt = 0

        async with AsyncSessionLocal() as db:
            for acc_snap in accounts:
                acc = await db.get(Account, acc_snap.id)
                if not acc:
                    continue
                creds = decrypt_data(acc.credentials_encrypted, as_json=True) or {}
                has_session = bool(creds.get("sessionid") and (creds.get("cookie") or creds.get("cookies")))
                proxy_obj = proxies.get(acc.proxy_id) if acc.proxy_id else None
                proxy_status = proxy_obj.status if proxy_obj else None
                if proxy_obj and (proxy_obj.last_trust_grade or "") == "SPAM" and (proxy_status or "").upper() == "ALIVE":
                    proxy_status = "DIRTY_IP"

                st_info = live_stats_map.get(acc.id)
                if st_info and (st_info["tt_live"] or st_info["followers"] or st_info["videos"]):
                    tt_live = st_info["tt_live"]
                    fol = st_info["followers"]
                    vid = st_info["videos"]
                    likes = st_info["likes"]
                    acc.followers_count = fol
                    acc.total_videos = vid
                    acc.total_likes = likes
                else:
                    tt_live = acc.cookie_status in ("LIVE", "VALID")
                    fol = acc.followers_count or 0
                    vid = acc.total_videos or 0
                    likes = acc.total_likes or 0

                group, reason = classify_account_readiness(
                    tt_live=tt_live,
                    cookie_status=acc.cookie_status,
                    has_session=has_session,
                    proxy_status=proxy_status,
                    followers=fol,
                    videos=vid,
                    likes=likes,
                )
                acc.readiness_group = group
                acc.readiness_reason = reason
                if group == "READY":
                    ready_cnt += 1
                else:
                    warmup_cnt += 1

                results.append({
                    "account_id": acc.id,
                    "username": acc.username,
                    "readiness_group": group,
                    "readiness_reason": reason,
                    "followers": fol,
                    "videos": vid,
                    "likes": likes,
                })
            await db.commit()

        return {
            "success": True,
            "total": len(results),
            "ready_count": ready_cnt,
            "warmup_count": warmup_cnt,
            "message": f"Đã kiểm tra chuyên sâu {len(results)} tài khoản (qua Proxy & UA riêng): {ready_cnt} Sẵn sàng đăng (READY) | {warmup_cnt} Cần nuôi thêm (WARMUP).",
            "results": results,
        }
