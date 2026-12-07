import time
import asyncio
from datetime import datetime, timezone
import httpx
from typing import Tuple, Dict, Any, Optional

from app.db.models.proxy import Proxy
from app.core.async_utils import spawn_background_task
from app.core.config import settings
from app.core.logging import logger
from app.services.audit_service import log_activity
from app.services.proxy_service import check_proxy_health
from app.services.ip_trust_service import check_ip_reputation


class ProxyKillSwitchTriggered(Exception):
    """Raised when Proxy Guard detects an unsafe proxy connection (Dead, Wrong Region, Dirty IP, or Home IP Leak)."""
    pass


# Bộ nhớ đệm trạng thái Proxy (TTL: 60s cho ALIVE, 180s negative-cache cho DIRTY_IP) + Single-flight lock
_PROXY_HEALTH_CACHE: Dict[int, Tuple[float, Dict[str, Any]]] = {}
_PROXY_GUARD_LOCKS: Dict[int, asyncio.Lock] = {}
_LOCAL_IP_CACHE: Tuple[float, str] = (0.0, "")


def evaluate_ip_trust_policy(report: Optional[Dict[str, Any]]) -> Tuple[bool, bool, str]:
    """
    Evaluate an IP reputation report against ProxyGuard policy:
    Returns (is_blocked, is_warning, reason).
    - Block when Tor / Datacenter (if configured) / >=3 DNSBL blacklists /
      (>=2 DNSBL blacklists when fraud_score > 50 or grade RISKY/SPAM) /
      fraud_score > PROXY_MAX_FRAUD_SCORE (default 75).
    - Warn (allow running) when grade is MEDIUM (e.g. fraud_score 26..50 or 1-2 legacy DNSBLs),
      or 51 <= fraud_score <= max_fraud with <=1 DNSBL, or UNKNOWN unavailable.
    """
    if not report or not isinstance(report, dict):
        return False, False, ""

    if report.get("data_unavailable") or report.get("grade") == "UNKNOWN":
        return False, True, "Không tra cứu được API độ sạch IP (rate-limit/mạng)"

    flags = report.get("flags") or {}
    bl_info = report.get("blacklists") or {}
    fraud_score = int(report.get("fraud_score") or 0)
    grade = str(report.get("grade") or "").upper()
    bl_count = int(bl_info.get("listed_count") or 0)
    max_fraud = int(getattr(settings, "PROXY_MAX_FRAUD_SCORE", 75) or 75)
    block_dc = bool(getattr(settings, "PROXY_BLOCK_DATACENTER", True))

    reasons = []
    if flags.get("is_tor"):
        reasons.append("Tor Exit Node")
    if block_dc and flags.get("is_datacenter"):
        reasons.append(f"IP Datacenter ({report.get('ip_type') or 'Hosting'})")
    if bl_count >= 3 or (bl_count >= 2 and (fraud_score > 50 or grade in ("RISKY", "SPAM"))):
        listed = ", ".join(bl_info.get("listed_names") or [])
        reasons.append(f"Dính {bl_count} Blacklist ({listed})")
    if fraud_score > max_fraud:
        reasons.append(f"Fraud Score {fraud_score}/100 > ngưỡng {max_fraud}")

    if reasons:
        return True, False, " | ".join(reasons)

    if fraud_score > 50 or bl_count >= 1 or flags.get("is_vpn") or grade == "MEDIUM":
        warn_parts = []
        if fraud_score > 25:
            warn_parts.append(f"Fraud {fraud_score}/100 ({grade or 'MEDIUM'})")
        if bl_count >= 1:
            warn_parts.append(f"{bl_count} DNSBL ({', '.join(bl_info.get('listed_names') or [])})")
        if flags.get("is_vpn"):
            warn_parts.append("Cờ VPN")
        return False, True, " | ".join(warn_parts)

    return False, False, ""


def _apply_trust_report_to_proxy(proxy: Proxy, report: Dict[str, Any]) -> None:
    """Persist latest trust metrics onto the SQLAlchemy Proxy instance."""
    if report.get("fraud_score") is not None:
        proxy.last_fraud_score = int(report.get("fraud_score"))
    proxy.last_trust_grade = str(report.get("grade") or "") or None
    proxy.last_ip_type = str(report.get("ip_type") or "")[:60] or None
    proxy.last_isp = str(report.get("isp") or "")[:150] or None
    proxy.trust_checked_at = datetime.now(timezone.utc)


class ProxyGuard:
    @staticmethod
    def invalidate_cache(proxy_id: Optional[int] = None):
        """Xóa cache của proxy chỉ định hoặc toàn bộ cache."""
        if proxy_id is not None:
            _PROXY_HEALTH_CACHE.pop(proxy_id, None)
        else:
            _PROXY_HEALTH_CACHE.clear()

    @staticmethod
    async def get_local_machine_ip() -> str:
        """Fetches public IP of local machine without proxy (cached 5m with Cloudflare fallback)."""
        global _LOCAL_IP_CACHE
        now = time.time()
        if _LOCAL_IP_CACHE[1] and (now - _LOCAL_IP_CACHE[0] < 300.0):
            return _LOCAL_IP_CACHE[1]

        async with httpx.AsyncClient(timeout=6.0) as client:
            try:
                res = await client.get("https://api.ipify.org?format=json")
                if res.status_code == 200:
                    ip = str(res.json().get("ip") or "").strip()
                    if ip:
                        _LOCAL_IP_CACHE = (time.time(), ip)
                        return ip
            except Exception:
                pass
            try:
                res2 = await client.get("https://1.1.1.1/cdn-cgi/trace")
                if res2.status_code == 200:
                    for line in res2.text.splitlines():
                        if line.startswith("ip="):
                            ip = line.split("=", 1)[1].strip()
                            if ip:
                                _LOCAL_IP_CACHE = (time.time(), ip)
                                return ip
            except Exception:
                pass
        return _LOCAL_IP_CACHE[1] or ""

    @staticmethod
    async def rotate_4g_proxy(proxy: Proxy, max_wait_sec: int = 30) -> str:
        """Triggers 4G IP rotation URL and waits for clean VN new IP != local machine IP."""
        if not proxy.rotate_url:
            raise ValueError("Proxy 4G không có rotate_url")

        from app.core.security import validate_outbound_url
        safe_rotate_url = await asyncio.to_thread(validate_outbound_url, proxy.rotate_url)

        old_ip = proxy.last_checked_ip or ""
        local_ip = await ProxyGuard.get_local_machine_ip()
        logger.info(f"Đang gọi URL đổi IP 4G cho proxy #{proxy.id}...")

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(safe_rotate_url)
            logger.info(f"Phản hồi từ rotate_url: {resp.status_code}")

        start_time = time.time()
        while time.time() - start_time < max_wait_sec:
            await asyncio.sleep(4.0)
            health = await check_proxy_health(proxy)
            new_ip = health.get("public_ip")
            if (
                health.get("is_alive")
                and health.get("is_vn")
                and new_ip
                and new_ip != old_ip
                and (not local_ip or new_ip != local_ip)
            ):
                logger.info(f"Đã xoay IP VN thành công cho proxy #{proxy.id}: {old_ip} -> {new_ip}")
                proxy.last_checked_ip = new_ip
                proxy.status = "ALIVE"
                ProxyGuard.invalidate_cache(proxy.id)
                return new_ip

        raise TimeoutError(f"Hết thời gian chờ đổi IP 4G hợp lệ ({max_wait_sec}s)!")

    @classmethod
    async def preflight_proxy_guard(cls, proxy: Optional[Proxy]) -> Dict[str, Any]:
        """Pre-flight check before opening browser with per-proxy single-flight lock & negative cache."""
        if not proxy:
            logger.warning("Cảnh báo: Tài khoản không có Proxy riêng!")
            return {"safe": True, "ip": None, "message": "Không dùng proxy"}

        lock = _PROXY_GUARD_LOCKS.setdefault(proxy.id, asyncio.Lock())
        async with lock:
            now = time.time()
            cached = _PROXY_HEALTH_CACHE.get(proxy.id)
            if cached:
                cached_time, cached_health = cached
                ttl = 180.0 if cached_health.get("trust_blocked") else 60.0
                if (now - cached_time < ttl) and cached_health.get("is_alive") and cached_health.get("is_vn"):
                    if cached_health.get("trust_blocked") and getattr(settings, "PROXY_BLOCK_DIRTY_IP", True):
                        raise ProxyKillSwitchTriggered(
                            cached_health.get("trust_block_msg")
                            or f"[KILL SWITCH IP BẨN] Proxy #{proxy.id} ({cached_health.get('public_ip')}) đang bị chặn!"
                        )
                    logger.info(
                        f"Proxy Guard [CACHE HIT]: Proxy #{proxy.id} ({cached_health.get('public_ip')} - VN) "
                        f"vừa được kiểm tra an toàn cách đây {int(now - cached_time)}s."
                    )
                    return {
                        "safe": True,
                        "ip": cached_health["public_ip"],
                        "latency_ms": cached_health.get("latency_ms", 300),
                        "country_code": cached_health.get("country_code", "VN"),
                        "fraud_score": cached_health.get("fraud_score"),
                        "trust_grade": cached_health.get("trust_grade"),
                        "trust_warning": cached_health.get("trust_warning", False),
                    }

            # 1. Check health với retry nếu bị nghẽn mạng tạm thời
            health = await check_proxy_health(proxy, timeout_sec=10.0)
            if not health["is_alive"]:
                await asyncio.sleep(1.0)
                health = await check_proxy_health(proxy, timeout_sec=12.0)
            if not health["is_alive"]:
                await asyncio.sleep(1.5)
                health = await check_proxy_health(proxy, timeout_sec=15.0)

            if not health["is_alive"]:
                _PROXY_HEALTH_CACHE.pop(proxy.id, None)
                proxy.status = "DEAD"
                err_msg = f"[KILL SWITCH] Proxy #{proxy.id} ({proxy.host}:{proxy.port}) bị chết hoặc timeout sau 3 lần thử!"
                logger.error(err_msg)
                await log_activity("PROXY_DEAD", err_msg, level="ERROR")
                raise ProxyKillSwitchTriggered(err_msg)

            # 2. Verify VN country code
            if not health["is_vn"]:
                _PROXY_HEALTH_CACHE.pop(proxy.id, None)
                proxy.status = "WRONG_REGION"
                err_msg = f"[KILL SWITCH] Proxy #{proxy.id} thuộc quốc gia {health['country_code']}, không phải Việt Nam (VN)!"
                logger.error(err_msg)
                await log_activity("PROXY_WRONG_REGION", err_msg, level="ERROR")
                raise ProxyKillSwitchTriggered(err_msg)

            # 3. Check against local IP leak
            local_ip = await cls.get_local_machine_ip()
            if local_ip and health["public_ip"] == local_ip:
                _PROXY_HEALTH_CACHE.pop(proxy.id, None)
                proxy.status = "DEAD"
                err_msg = f"[KILL SWITCH CỰC KỲ NGUY HIỂM] Proxy #{proxy.id} bị rò rỉ IP thật của máy ({local_ip})!"
                logger.critical(err_msg)
                await log_activity("PROXY_IP_LEAK", err_msg, level="ERROR")
                raise ProxyKillSwitchTriggered(err_msg)

            # 4. Kiểm tra độ sạch / IP bẩn
            trust_report: Optional[Dict[str, Any]] = None
            trust_blocked = False
            trust_warning = False
            trust_reason = ""
            public_ip = health.get("public_ip") or ""

            if public_ip and getattr(settings, "PROXY_BLOCK_DIRTY_IP", True):
                try:
                    trust_report = await check_ip_reputation(public_ip)
                    trust_blocked, trust_warning, trust_reason = evaluate_ip_trust_policy(trust_report)
                    if trust_report:
                        _apply_trust_report_to_proxy(proxy, trust_report)

                    if (
                        trust_blocked
                        and getattr(proxy, "proxy_type", "") == "VN_MOBILE_4G_ROTATING"
                        and getattr(proxy, "rotate_url", None)
                    ):
                        logger.warning(
                            f"Proxy Guard [4G AUTO-ROTATE]: Proxy #{proxy.id} dính IP bẩn ({public_ip} - {trust_reason}). Đang xoay IP mới..."
                        )
                        try:
                            rotated_ip = await cls.rotate_4g_proxy(proxy, max_wait_sec=25)
                            public_ip = rotated_ip
                            health["public_ip"] = rotated_ip
                            trust_report = await check_ip_reputation(rotated_ip, force_refresh=True)
                            trust_blocked, trust_warning, trust_reason = evaluate_ip_trust_policy(trust_report)
                            if trust_report:
                                _apply_trust_report_to_proxy(proxy, trust_report)
                        except Exception as rot_err:
                            logger.warning(f"Proxy Guard [4G AUTO-ROTATE FAIL] Proxy #{proxy.id}: {rot_err}")
                except ProxyKillSwitchTriggered:
                    raise
                except Exception as trust_err:
                    logger.debug(f"Bỏ qua check trust cho Proxy #{proxy.id} ({public_ip}) do lỗi tra cứu: {trust_err}")

                if trust_blocked:
                    proxy.status = "DIRTY_IP"
                    proxy.last_checked_ip = public_ip
                    proxy.latency_ms = health.get("latency_ms")
                    err_msg = (
                        f"[KILL SWITCH IP BẨN] Proxy #{proxy.id} ({public_ip}) bị chặn để bảo vệ tài khoản: {trust_reason}!"
                    )
                    # Negative-cache 180s để không đập lại API liên tục khi proxy bẩn
                    neg_payload = dict(health)
                    neg_payload["trust_blocked"] = True
                    neg_payload["trust_block_msg"] = err_msg
                    neg_payload["fraud_score"] = (trust_report or {}).get("fraud_score")
                    neg_payload["trust_grade"] = (trust_report or {}).get("grade")
                    _PROXY_HEALTH_CACHE[proxy.id] = (time.time(), neg_payload)
                    logger.error(err_msg)
                    await log_activity("PROXY_DIRTY_IP", err_msg, level="WARN")
                    raise ProxyKillSwitchTriggered(err_msg)

            proxy.status = "ALIVE"
            proxy.last_checked_ip = public_ip or health["public_ip"]
            proxy.latency_ms = health["latency_ms"]

            fraud_score = (trust_report or {}).get("fraud_score")
            trust_grade = (trust_report or {}).get("grade")

            cached_payload = dict(health)
            cached_payload["fraud_score"] = fraud_score
            cached_payload["trust_grade"] = trust_grade
            cached_payload["trust_warning"] = trust_warning
            cached_payload["trust_blocked"] = False
            # Lưu timestamp SAU khi toàn bộ kiểm tra hoàn tất
            _PROXY_HEALTH_CACHE[proxy.id] = (time.time(), cached_payload)

            if trust_warning:
                logger.warning(
                    f"Proxy Guard [CẢNH BÁO VÀNG]: Proxy #{proxy.id} ({public_ip} - VN, {health['latency_ms']}ms) -> {trust_reason}"
                )
            else:
                logger.info(
                    f"Proxy Guard [SAFE]: Proxy #{proxy.id} ({public_ip} - VN, {health['latency_ms']}ms"
                    + (f", Fraud {fraud_score}/100 {trust_grade}" if fraud_score is not None else "")
                    + ")"
                )
            return {
                "safe": True,
                "ip": public_ip or health["public_ip"],
                "latency_ms": health["latency_ms"],
                "country_code": health["country_code"],
                "fraud_score": fraud_score,
                "trust_grade": trust_grade,
                "trust_warning": trust_warning,
            }
