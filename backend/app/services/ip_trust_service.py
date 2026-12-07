import asyncio
import ipaddress
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple
import httpx

from app.core.logging import logger

# Danh sách 12 cơ sở dữ liệu Blacklist DNSBL uy tín (Kế thừa cơ chế APIVoid)
DNSBL_PROVIDERS: List[Tuple[str, str]] = [
    ("Barracuda", "b.barracudacentral.org"),
    ("SpamCop", "bl.spamcop.net"),
    ("UCEPROTECT-L1", "dnsbl-1.uceprotect.net"),
    ("SORBS-All", "dnsbl.sorbs.net"),
    ("SORBS-Spam", "spam.dnsbl.sorbs.net"),
    ("DroneBL", "dnsbl.dronebl.org"),
    ("S5H-Proxy", "all.s5h.net"),
    ("InterServer", "rbl.interserver.net"),
    ("Tor-DanMe", "tor.dan.me.uk"),
    ("WPBL", "db.wpbl.info"),
    ("Mailspike", "bl.mailspike.net"),
    ("Blocklist.de", "bl.blocklist.de"),
]

# Cache trong RAM với TTL 15 phút (900s) để tránh bị rate-limit khi check lại cùng IP
_TRUST_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_SEC = 900.0


def _is_valid_ipv4(ip: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(ip.strip()), ipaddress.IPv4Address)
    except Exception:
        return False


def _sync_query_single_dnsbl(reversed_ip: str, name: str, zone: str) -> Dict[str, Any]:
    """
    Truy vấn 1 máy chủ DNSBL.
    CHÚ Ý: Mã 127.255.x.x là thông báo từ chối truy vấn qua Public DNS Resolver (không phải blacklist),
    nên chỉ tính liệt kê thật khi kết quả nằm trong dải 127.0.x.x (và không bắt đầu bằng 127.255.).
    """
    query = f"{reversed_ip}.{zone}"
    try:
        resolved = socket.gethostbyname(query)
        if resolved and resolved.startswith("127.") and not resolved.startswith("127.255."):
            return {"name": name, "zone": zone, "listed": True, "code": resolved}
        return {"name": name, "zone": zone, "listed": False, "code": None}
    except Exception:
        return {"name": name, "zone": zone, "listed": False, "code": None}


async def _scan_dnsbl_blacklists(ip: str) -> Dict[str, Any]:
    """Quét song song 12 cơ sở dữ liệu Blacklist toàn cầu."""
    if not _is_valid_ipv4(ip):
        return {"checked": 0, "listed_count": 0, "listed_names": [], "details": []}

    reversed_ip = ".".join(ip.strip().split(".")[::-1])

    async def _run_one(name: str, zone: str):
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_sync_query_single_dnsbl, reversed_ip, name, zone),
                timeout=2.5,
            )
        except Exception:
            return {"name": name, "zone": zone, "listed": False, "code": None}

    results = await asyncio.gather(*(_run_one(n, z) for n, z in DNSBL_PROVIDERS))
    listed = [r for r in results if r["listed"]]
    return {
        "checked": len(results),
        "listed_count": len(listed),
        "listed_names": [r["name"] for r in listed],
        "details": results,
    }


async def _fetch_scamalytics(client: httpx.AsyncClient, ip: str) -> Dict[str, Any]:
    """Kế thừa Scamalytics: lấy Fraud Score (0-100), Risk Level và các cờ VPN/Tor/Server/Proxy."""
    out: Dict[str, Any] = {
        "available": False,
        "score": None,
        "risk": None,
        "anonymizing_vpn": False,
        "tor_exit_node": False,
        "server": False,
        "public_proxy": False,
        "web_proxy": False,
        "search_engine_robot": False,
    }
    try:
        r = await client.get(
            f"https://scamalytics.com/ip/{ip}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"},
            timeout=5.5,
        )
        if r.status_code != 200:
            return out

        text = r.text
        m_score = re.search(r"Fraud Score:\s*(\d+)", text, flags=re.IGNORECASE)
        if m_score:
            out["available"] = True
            out["score"] = min(100, max(0, int(m_score.group(1))))

        # Trích xuất Risk Level từ JSON nhúng hoặc text
        m_risk = re.search(r'"risk"\s*:\s*"([^"]+)"', text, flags=re.IGNORECASE)
        if m_risk:
            out["risk"] = m_risk.group(1).lower()

        # Phân tích các bảng cờ trong HTML Scamalytics (ví dụ <th>Anonymizing VPN</th><td><div class="risk yes">Yes</div>)
        flag_map = {
            "anonymizing_vpn": r"Anonymizing VPN.*?<td[^>]*>(.*?)</td>",
            "tor_exit_node": r"Tor Exit Node.*?<td[^>]*>(.*?)</td>",
            "server": r">Server<.*?<td[^>]*>(.*?)</td>",
            "public_proxy": r"Public Proxy.*?<td[^>]*>(.*?)</td>",
            "web_proxy": r"Web Proxy.*?<td[^>]*>(.*?)</td>",
            "search_engine_robot": r"Search Engine Robot.*?<td[^>]*>(.*?)</td>",
        }
        for key, pattern in flag_map.items():
            m = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
            if m:
                val = re.sub(r"<[^>]+>", "", m.group(1)).strip().lower()
                out[key] = (val == "yes")
    except Exception as e:
        logger.debug(f"Scamalytics lookup skip for {ip}: {e}")
    return out


async def _fetch_proxycheck_io(client: httpx.AsyncClient, ip: str) -> Dict[str, Any]:
    """Kế thừa CleanIP/IPQS thông qua ProxyCheck.io Intelligence: Residential vs Hosting/VPN/Proxy + Risk Score."""
    out: Dict[str, Any] = {
        "available": False,
        "proxy": False,
        "type": None,
        "risk": None,
        "provider": None,
        "asn": None,
        "city": None,
        "country_code": None,
    }
    try:
        r = await client.get(f"https://proxycheck.io/v2/{ip}?vpn=1&asn=1&risk=1", timeout=5.0)
        if r.status_code != 200:
            return out
        data = r.json()
        info = data.get(ip)
        if isinstance(info, dict):
            out["available"] = True
            out["proxy"] = str(info.get("proxy", "no")).lower() == "yes"
            out["type"] = info.get("type")
            try:
                out["risk"] = int(info.get("risk", 0))
            except Exception:
                out["risk"] = 0
            out["provider"] = info.get("provider") or info.get("organisation")
            out["asn"] = info.get("asn")
            out["city"] = info.get("city")
            out["country_code"] = info.get("isocode")
    except Exception as e:
        logger.debug(f"ProxyCheck.io lookup skip for {ip}: {e}")
    return out


async def _fetch_ip_api(client: httpx.AsyncClient, ip: str) -> Dict[str, Any]:
    """Truy vấn IP-API để xác thực cờ Datacenter (hosting), Proxy, Mobile, ISP, ASN."""
    out: Dict[str, Any] = {
        "available": False,
        "proxy": False,
        "hosting": False,
        "mobile": False,
        "isp": None,
        "org": None,
        "asn": None,
        "city": None,
        "country_code": None,
    }
    # Dùng HTTPS (ipwho.is) thay cho http://ip-api.com plaintext để chống MITM (M-7)
    try:
        r = await client.get(f"https://ipwho.is/{ip}", timeout=5.0)
        if r.status_code == 200:
            d = r.json()
            if d.get("success") is True:
                conn = d.get("connection") or {}
                sec = d.get("security") or {}
                isp_str = str(conn.get("isp") or conn.get("org") or "")
                low_isp = isp_str.lower()
                is_mobile = any(k in low_isp for k in ("mobile", "cellular", "4g", "5g", "mobifone", "vinaphone"))
                is_hosting = bool(sec.get("hosting")) or any(
                    k in low_isp for k in ("datacenter", "hosting", "digitalocean", "vultr", "linode", "amazon", "aws", "ovh", "hetzner", "google cloud", "microsoft azure", "alibaba")
                )
                out["available"] = True
                out["proxy"] = bool(sec.get("proxy", False))
                out["hosting"] = is_hosting
                out["mobile"] = is_mobile
                out["isp"] = conn.get("isp")
                out["org"] = conn.get("org")
                out["asn"] = f"AS{conn.get('asn')}" if conn.get("asn") else None
                out["city"] = d.get("city")
                out["country_code"] = d.get("country_code")
    except Exception as e:
        logger.debug(f"HTTPS IP geo/ISP lookup skip for {ip}: {e}")
    return out


_IP_LOCKS: Dict[str, asyncio.Lock] = {}


def _evict_expired_trust_cache(now: float) -> None:
    expired = [k for k, (ts, _) in _TRUST_CACHE.items() if now - ts >= _CACHE_TTL_SEC]
    for k in expired:
        _TRUST_CACHE.pop(k, None)
    if len(_TRUST_CACHE) > 500:
        oldest = sorted(_TRUST_CACHE.items(), key=lambda kv: kv[1][0])[:100]
        for k, _ in oldest:
            _TRUST_CACHE.pop(k, None)


def compute_unified_trust_score(
    ip: str,
    scamalytics: Dict[str, Any],
    proxycheck: Dict[str, Any],
    ip_api: Dict[str, Any],
    dnsbl: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Tổng hợp toàn bộ tín hiệu từ 4 lớp (Scamalytics + ProxyCheck.io + HTTPS IPWhois + 12 DNSBL Blacklists)
    thành Fraud Score thống nhất (0-100), phân loại IP & khuyến nghị dùng cho TikTok.
    """
    any_http_source_ok = bool(
        scamalytics.get("available") or proxycheck.get("available") or ip_api.get("available")
    )
    listed_count = int(dnsbl.get("listed_count", 0))

    # 1. Tổng hợp cờ an ninh (Security Flags)
    is_tor = bool(scamalytics.get("tor_exit_node")) or ("Tor-DanMe" in dnsbl.get("listed_names", []))
    is_vpn = bool(scamalytics.get("anonymizing_vpn")) or str(proxycheck.get("type") or "").upper() == "VPN"
    is_datacenter = (
        bool(scamalytics.get("server"))
        or bool(ip_api.get("hosting"))
        or str(proxycheck.get("type") or "").lower() in ("hosting", "datacenter", "server")
    )
    is_proxy = (
        bool(scamalytics.get("public_proxy"))
        or bool(scamalytics.get("web_proxy"))
        or bool(proxycheck.get("proxy"))
        or bool(ip_api.get("proxy"))
    )
    is_bot = bool(scamalytics.get("search_engine_robot"))
    is_mobile = bool(ip_api.get("mobile")) or str(proxycheck.get("type") or "").lower() == "wireless"

    # Nếu cả 3 nguồn API đều fail (rate limit / mất mạng) và chưa dính DNSBL -> UNKNOWN (không fail-open CLEAN 0/100!)
    if not any_http_source_ok and listed_count == 0:
        return {
            "ip": ip,
            "fraud_score": None,
            "trust_score": None,
            "grade": "UNKNOWN",
            "grade_label": "KHÔNG XÁC ĐỊNH",
            "is_clean": False,
            "data_unavailable": True,
            "tiktok_verdict": "Không tra cứu được nguồn uy tín IP (rate-limit/mạng) — cần kiểm tra lại",
            "ip_type": "Unknown",
            "isp": "",
            "asn": "",
            "city": "",
            "country_code": "",
            "flags": {
                "is_proxy": False,
                "is_vpn": False,
                "is_tor": False,
                "is_datacenter": False,
                "is_mobile": False,
                "is_bot": False,
            },
            "sources": {
                "scamalytics": {"available": False, "score": None, "risk": None},
                "proxycheck_io": {"available": False, "risk": None, "type": None, "proxy": False},
                "ip_api": {"available": False, "hosting": False, "proxy": False, "mobile": False},
            },
            "blacklists": dnsbl,
        }

    # Phân loại kết nối (Connection Type)
    if is_tor:
        ip_type = "Tor Exit Node"
    elif is_vpn:
        ip_type = "VPN"
    elif is_datacenter:
        ip_type = "Datacenter"
    elif is_mobile:
        ip_type = "Mobile 4G/5G"
    else:
        ip_type = proxycheck.get("type") or "Residential (Dân cư)"
        if str(ip_type).lower() == "residential":
            ip_type = "Residential (Dân cư)"

    # 2. Tính Fraud Score (0 - 100) — tránh cộng chồng quá mức lên base_score đã phản ánh cùng rủi ro
    base_scores = []
    if scamalytics.get("score") is not None:
        base_scores.append(int(scamalytics["score"]))
    if proxycheck.get("risk") is not None:
        base_scores.append(int(proxycheck["risk"]))

    score = max(base_scores) if base_scores else 0

    flag_penalty = 0
    if is_tor:
        score = max(score, 85)
    if is_vpn:
        flag_penalty += 25
    if is_proxy:
        flag_penalty += 20
    if is_datacenter:
        flag_penalty += 25
    if is_bot:
        flag_penalty += 15
    # Giảm double-penalty khi base_score đã tính sẵn rủi ro; vẫn giữ đủ nặng cho datacenter + proxy + blacklist
    score += min(45, flag_penalty) if base_scores else flag_penalty

    if listed_count > 0:
        score += min(45, listed_count * 12)

    fraud_score = min(100, max(0, int(score)))

    # 3. Phân 4 hạng chuẩn (SẠCH / TRUNG BÌNH / RỦI RO / SPAM)
    if fraud_score <= 25:
        grade = "CLEAN"
        grade_label = "SẠCH"
        tiktok_verdict = "Tuyệt vời — An toàn cho nuôi nick & đăng TikTok"
    elif fraud_score <= 50:
        grade = "MEDIUM"
        grade_label = "TRUNG BÌNH"
        tiktok_verdict = "Tạm ổn — Nên theo dõi view, tránh dùng cho kênh chính"
    elif fraud_score <= 75:
        grade = "RISKY"
        grade_label = "RỦI RO"
        tiktok_verdict = "Cảnh báo — Dễ dính Captcha / bóp 0 view"
    else:
        grade = "SPAM"
        grade_label = "SPAM / BẨN"
        tiktok_verdict = "Nguy hiểm — Tuyệt đối không dùng cho TikTok"

    isp = proxycheck.get("provider") or ip_api.get("isp") or ip_api.get("org") or ""
    asn = proxycheck.get("asn") or ip_api.get("asn") or ""
    city = proxycheck.get("city") or ip_api.get("city") or ""
    country_code = proxycheck.get("country_code") or ip_api.get("country_code") or ""

    return {
        "ip": ip,
        "fraud_score": fraud_score,
        "trust_score": 100 - fraud_score,
        "grade": grade,
        "grade_label": grade_label,
        "is_clean": fraud_score <= 25,
        "data_unavailable": False,
        "tiktok_verdict": tiktok_verdict,
        "ip_type": ip_type,
        "isp": isp,
        "asn": asn,
        "city": city,
        "country_code": country_code,
        "flags": {
            "is_proxy": is_proxy,
            "is_vpn": is_vpn,
            "is_tor": is_tor,
            "is_datacenter": is_datacenter,
            "is_mobile": is_mobile,
            "is_bot": is_bot,
        },
        "sources": {
            "scamalytics": {
                "available": scamalytics.get("available", False),
                "score": scamalytics.get("score"),
                "risk": scamalytics.get("risk"),
            },
            "proxycheck_io": {
                "available": proxycheck.get("available", False),
                "risk": proxycheck.get("risk"),
                "type": proxycheck.get("type"),
                "proxy": proxycheck.get("proxy", False),
            },
            "ip_api": {
                "available": ip_api.get("available", False),
                "hosting": ip_api.get("hosting", False),
                "proxy": ip_api.get("proxy", False),
                "mobile": ip_api.get("mobile", False),
            },
        },
        "blacklists": dnsbl,
    }


async def check_ip_reputation(ip: str, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Thực thi kiểm tra đa tầng (Scamalytics + ProxyCheck.io + HTTPS IPWhois + 12 DNSBL Blacklists)
    với per-IP single-flight lock chống thundering herd và eviction cache hết hạn.
    """
    clean_ip = (ip or "").strip()
    if not clean_ip:
        raise ValueError("Địa chỉ IP trống!")
    try:
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError:
        raise ValueError("Địa chỉ IP không hợp lệ!")
    if not ip_obj.is_global:
        raise ValueError("Không hỗ trợ kiểm tra địa chỉ IP nội bộ/private/loopback!")
    clean_ip = str(ip_obj)

    lock = _IP_LOCKS.setdefault(clean_ip, asyncio.Lock())
    async with lock:
        now = time.time()
        _evict_expired_trust_cache(now)
        if not force_refresh and clean_ip in _TRUST_CACHE:
            ts, cached_val = _TRUST_CACHE[clean_ip]
            if now - ts < _CACHE_TTL_SEC:
                return cached_val

        async with httpx.AsyncClient(follow_redirects=True) as client:
            scam_res, pc_res, ipapi_res, dnsbl_res = await asyncio.gather(
                _fetch_scamalytics(client, clean_ip),
                _fetch_proxycheck_io(client, clean_ip),
                _fetch_ip_api(client, clean_ip),
                _scan_dnsbl_blacklists(clean_ip),
            )

        report = compute_unified_trust_score(clean_ip, scam_res, pc_res, ipapi_res, dnsbl_res)
        # Chỉ cache 15 phút khi có dữ liệu thật; không cache trạng thái UNKNOWN (rate-limit/mất mạng)
        if not report.get("data_unavailable"):
            _TRUST_CACHE[clean_ip] = (time.time(), report)
        return report
