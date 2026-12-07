import time
import json
import socket
import ssl
import asyncio
from typing import Dict, Any, Optional, List, Tuple
from urllib.parse import quote

import httpx
import socks

from app.db.models.proxy import Proxy
from app.core.security import decrypt_data
from app.core.logging import logger

def parse_proxy_line(raw: str, default_proto: str = "HTTP") -> Optional[Dict[str, Any]]:
    """
    Parses a single proxy string into structured fields.
    Supports formats:
    - ip:port
    - ip:port:user:pass
    - user:pass@ip:port
    - domain:port:user:pass
    - user:pass@domain:port
    - Optional prefix: http:// or socks5://
    """
    if not raw:
        return None
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None

    proto = default_proto.upper()
    if "://" in raw:
        prefix, raw = raw.split("://", 1)
        proto = prefix.upper()

    # Case 1: user:pass@host:port
    if "@" in raw:
        auth_part, host_part = raw.split("@", 1)
        user_pass = auth_part.split(":", 1)
        username = user_pass[0].strip() if user_pass[0].strip() else None
        password = user_pass[1].strip() if len(user_pass) > 1 and user_pass[1].strip() else None

        hp = host_part.split(":")
        if len(hp) < 2:
            return None
        host = hp[0].strip()
        try:
            port = int(hp[1].strip())
        except ValueError:
            return None

        return {
            "protocol": proto,
            "host": host,
            "port": port,
            "username": username,
            "password": password
        }

    # Case 2: host:port:user:pass or host:port
    parts = raw.split(":")
    if len(parts) == 2:
        host = parts[0].strip()
        try:
            port = int(parts[1].strip())
        except ValueError:
            return None
        return {
            "protocol": proto,
            "host": host,
            "port": port,
            "username": None,
            "password": None
        }
    elif len(parts) >= 4:
        host = parts[0].strip()
        try:
            port = int(parts[1].strip())
        except ValueError:
            return None
        username = parts[2].strip() if parts[2].strip() else None
        password = ":".join(parts[3:]).strip() if ":".join(parts[3:]).strip() else None
        return {
            "protocol": proto,
            "host": host,
            "port": port,
            "username": username,
            "password": password
        }

    return None

def parse_bulk_proxies(text: str, default_proto: str = "HTTP") -> List[Dict[str, Any]]:
    """Parses multiline proxy text into a list of valid proxy dicts."""
    results = []
    for line in text.splitlines():
        parsed = parse_proxy_line(line, default_proto)
        if parsed:
            results.append(parsed)
    return results

def build_proxy_url(protocol: str, host: str, port: int, username: Optional[str] = None, password: Optional[str] = None) -> str:
    """Safely builds proxy URL escaping special characters in credentials."""
    proto = (protocol or "HTTP").lower()
    if proto in ["socks", "socks5", "socks5h"]:
        proto = "socks5"
    elif proto not in ["http", "https"]:
        proto = "http"

    auth = ""
    if username:
        u = quote(username, safe="")
        p = quote(password, safe="") if password else ""
        auth = f"{u}:{p}@" if p else f"{u}@"
    return f"{proto}://{auth}{host}:{port}"


def _sync_check_via_cloudflare(
    proto_type: int,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    timeout: float = 7.0
) -> Tuple[str, str, int]:
    """
    Checks proxy via Cloudflare Anycast SSL (port 443).
    Returns (public_ip, country_code, latency_ms).
    """
    t0 = time.time()
    s = socks.socksocket()
    ss = None
    try:
        s.set_proxy(proto_type, host, port, username=username, password=password)
        s.settimeout(timeout)
        s.connect(("cloudflare.com", 443))
        ctx = ssl.create_default_context()
        ss = ctx.wrap_socket(s, server_hostname="cloudflare.com")
        req = b"GET /cdn-cgi/trace HTTP/1.1\r\nHost: cloudflare.com\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
        ss.sendall(req)

        buf = b""
        while True:
            chunk = ss.recv(2048)
            if not chunk:
                break
            buf += chunk
            if b"\r\n\r\n" in buf and b"loc=" in buf:
                break
    finally:
        for sock_obj in (ss, s):
            if sock_obj is not None:
                try:
                    sock_obj.close()
                except Exception:
                    pass

    ms = max(1, int((time.time() - t0) * 1000))
    text = buf.decode(errors="ignore")
    d = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    ip = d.get("ip")
    loc = d.get("loc")
    if not ip or not loc:
        raise ValueError("Cloudflare response missing ip or loc")
    return ip.strip(), loc.strip().upper(), ms


def _sync_check_via_ipwhois(
    proto_type: int,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    timeout: float = 7.0
) -> Tuple[str, str, int, str, str, str]:
    """
    Fallback check via ipwho.is SSL (port 443).
    Returns (public_ip, country_code, latency_ms, isp, city, asn).
    """
    t0 = time.time()
    s = socks.socksocket()
    ss = None
    try:
        s.set_proxy(proto_type, host, port, username=username, password=password)
        s.settimeout(timeout)
        s.connect(("ipwho.is", 443))
        ctx = ssl.create_default_context()
        ss = ctx.wrap_socket(s, server_hostname="ipwho.is")
        req = b"GET / HTTP/1.1\r\nHost: ipwho.is\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
        ss.sendall(req)

        buf = b""
        while len(buf) < 65536:
            chunk = ss.recv(4096)
            if not chunk:
                break
            buf += chunk
    finally:
        for sock_obj in (ss, s):
            if sock_obj is not None:
                try:
                    sock_obj.close()
                except Exception:
                    pass

    ms = max(1, int((time.time() - t0) * 1000))
    text = buf.decode(errors="ignore")
    body = text.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in text else text
    # Strip HTTP chunked encoding framing if present
    json_start = body.find("{")
    json_end = body.rfind("}")
    if json_start != -1 and json_end != -1 and json_end > json_start:
        body = body[json_start:json_end + 1]
    data = json.loads(body)
    ip = data.get("ip")
    cc = data.get("country_code")
    city = data.get("city") or ""
    conn_info = data.get("connection") or {}
    isp = conn_info.get("isp") or conn_info.get("org") or ""
    asn = str(conn_info.get("asn") or "")
    if not ip or not cc:
        raise ValueError("ipwho.is response missing ip or country_code")
    return ip.strip(), str(cc).strip().upper(), ms, isp, city, asn


def _sync_check_tiktok_reachability(
    proto_type: int,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    timeout: float = 6.0
) -> Tuple[bool, int, str]:
    """
    Kiểm tra xem proxy có truy cập được TikTok (www.tiktok.com) không bị chặn/403.
    """
    t0 = time.time()
    s = socks.socksocket()
    ss = None
    try:
        s.set_proxy(proto_type, host, port, username=username, password=password)
        s.settimeout(timeout)
        s.connect(("www.tiktok.com", 443))
        ctx = ssl.create_default_context()
        ss = ctx.wrap_socket(s, server_hostname="www.tiktok.com")
        req = b"HEAD / HTTP/1.1\r\nHost: www.tiktok.com\r\nUser-Agent: Mozilla/5.0\r\nConnection: close\r\n\r\n"
        ss.sendall(req)
        resp = ss.recv(512).decode(errors="ignore")
    finally:
        for sock_obj in (ss, s):
            if sock_obj is not None:
                try:
                    sock_obj.close()
                except Exception:
                    pass
    ms = max(1, int((time.time() - t0) * 1000))
    status_line = resp.splitlines()[0] if resp.splitlines() else ""
    accessible = bool(status_line and (" 200 " in status_line or " 301 " in status_line or " 302 " in status_line))
    return accessible, ms, status_line


def normalize_proxy_raw(line: str, preserve_scheme: bool = False) -> str:
    """
    Chuẩn hóa dòng proxy tương tự proxycheck.vn:
    Xóa BOM, ký tự vô hình, số thứ tự (1., #1), dấu gạch đầu dòng, tùy chọn giữ tiền tố http://, socks5://.
    """
    if not line:
        return ""
    import re
    s = str(line).replace("\ufeff", "").strip()
    s = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", s).strip()
    s = re.sub(r"^\s*[•●▪■►▶◆◇\-\*]+\s*", "", s).strip()
    s = re.sub(r"^\s*#?\d{1,7}\s*(?:[\.\)\|;,\-])\s+", "", s).strip()
    if not preserve_scheme:
        s = re.sub(r"^(?:http|https|socks4|socks5):\/\/", "", s, flags=re.IGNORECASE).strip()
    return s.strip()


def _sync_probe_via_httpx(
    proto_str: str,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    check_tiktok: bool = False,
    timeout_sec: float = 6.0,
) -> Dict[str, Any]:
    """
    Kiểm tra proxy qua httpx chuẩn RFC (giải quyết triệt để lỗi 407 Proxy Auth của PySocks).
    Hỗ trợ HTTP, HTTPS và SOCKS5.
    """
    proxy_url = build_proxy_url(proto_str, host, port, username, password)
    t0 = time.time()

    with httpx.Client(proxy=proxy_url, timeout=timeout_sec, follow_redirects=True) as client:
        ip = ""
        cc = ""
        city = ""
        isp = ""
        asn = ""
        provider = ""

        # 1. Thử ipwho.is để lấy đủ IP + Nhà mạng (ISP) + Thành phố
        try:
            r = client.get("https://ipwho.is/", headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                data = r.json()
                ip = (data.get("ip") or "").strip()
                cc = (data.get("country_code") or "").strip().upper()
                city = data.get("city") or ""
                conn_info = data.get("connection") or {}
                isp = conn_info.get("isp") or conn_info.get("org") or ""
                asn = str(conn_info.get("asn") or "")
                provider = "ipwho.is"
        except Exception:
            pass

        # 2. Fallback qua Cloudflare trace nếu ipwho.is không trả về
        if not ip or not cc:
            r_cf = client.get("https://cloudflare.com/cdn-cgi/trace", headers={"User-Agent": "Mozilla/5.0"})
            r_cf.raise_for_status()
            d = dict(line.split("=", 1) for line in r_cf.text.splitlines() if "=" in line)
            ip = (d.get("ip") or "").strip()
            cc = (d.get("loc") or "").strip().upper()
            provider = "Cloudflare"

        if not ip or not cc:
            raise ValueError("Không lấy được IP công khai từ phản hồi proxy")

        ms = max(1, int((time.time() - t0) * 1000))
        tt_ok = False
        if check_tiktok:
            try:
                r_tt = client.head("https://www.tiktok.com/", headers={"User-Agent": "Mozilla/5.0"})
                tt_ok = r_tt.status_code in (200, 301, 302)
            except Exception:
                tt_ok = False

        return {
            "public_ip": ip,
            "country_code": cc,
            "city": city,
            "isp": isp or "Việt Nam ISP",
            "asn": asn,
            "latency_ms": ms,
            "tiktok_ok": tt_ok,
            "provider": provider,
        }


def _sync_probe_single_protocol(
    proto_str: str,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    timeout_sec: float = 7.0
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Probes proxy: ưu tiên httpx chuẩn RFC (sửa triệt để lỗi 407 HTTP Proxy Auth),
    fallback sang PySocks socket nếu là SOCKS5.
    """
    last_err = ""
    try:
        info = _sync_probe_via_httpx(proto_str, host, port, username, password, check_tiktok=False, timeout_sec=timeout_sec)
        return True, info, ""
    except Exception as e:
        last_err = f"httpx: {e}"

    # Fallback PySocks cho trường hợp SOCKS5 đặc biệt
    if proto_str.upper() in ["SOCKS", "SOCKS5", "SOCKS5H"]:
        proto_type = socks.SOCKS5
        try:
            ip, cc, ms = _sync_check_via_cloudflare(proto_type, host, port, username, password, timeout=timeout_sec)
            return True, {"public_ip": ip, "country_code": cc, "latency_ms": ms, "provider": "Cloudflare"}, ""
        except Exception as e:
            last_err += f"; PySocks: {e}"

    return False, None, last_err


async def check_proxy_health(
    proxy: Proxy,
    try_protocol_fallback: bool = True,
    timeout_sec: float = 7.0
) -> Dict[str, Any]:
    """
    Rock-Solid & Ultra-Fast Proxy Health Check:
    1. Uses PySocks socket directly to prevent SOCKS5 TCP fragmentation bug in httpx/socksio.
    2. Tests against Cloudflare Anycast SSL 443 (~200-300ms, accurate VN detection, 0 rate limit).
    3. Runs via asyncio.to_thread for non-blocking async execution.
    4. Auto-detects protocol: if HTTP fails, automatically tests SOCKS5 (and vice versa)
       to avoid false negatives caused by protocol mismatch.
    """
    password = decrypt_data(proxy.password_encrypted) if proxy.password_encrypted else None
    configured_proto = (proxy.protocol or "HTTP").upper()

    # 1. Probe with configured protocol
    success, res, err = await asyncio.to_thread(
        _sync_probe_single_protocol,
        configured_proto, proxy.host, proxy.port, proxy.username, password, timeout_sec
    )

    detected_proto = configured_proto

    # 2. If failed and fallback enabled, try alternative protocol (HTTP/HTTPS <-> SOCKS5)
    if not success and try_protocol_fallback:
        alt_proto = "SOCKS5" if configured_proto in ("HTTP", "HTTPS") else "HTTP"
        alt_success, alt_res, alt_err = await asyncio.to_thread(
            _sync_probe_single_protocol,
            alt_proto, proxy.host, proxy.port, proxy.username, password, timeout_sec
        )
        if alt_success:
            success = True
            res = alt_res
            detected_proto = alt_proto
            logger.info(f"Auto-detected working protocol for proxy #{proxy.id} ({proxy.host}): {configured_proto} -> {alt_proto}")
        else:
            err = f"{configured_proto} ({err}) | {alt_proto} ({alt_err})"

    if success and res:
        country = res["country_code"]
        is_vn = (country == "VN")
        status = "ALIVE" if is_vn else "WRONG_REGION"

        return {
            "is_alive": True,
            "public_ip": res["public_ip"],
            "country_code": country,
            "is_vn": is_vn,
            "latency_ms": res["latency_ms"],
            "status": status,
            "detected_protocol": detected_proto,
            "message": "Proxy kết nối tốt, đúng IP Việt Nam." if is_vn else f"Cảnh báo: IP thuộc quốc gia {country}, không phải Việt Nam (VN)!"
        }

    logger.warning(f"Proxy check failed for #{proxy.id} ({proxy.host}:{proxy.port}) - {err}")
    return {
        "is_alive": False,
        "public_ip": None,
        "country_code": None,
        "is_vn": False,
        "latency_ms": None,
        "status": "DEAD",
        "detected_protocol": None,
        "message": f"Không thể kết nối proxy (Timeout hoặc sai thông tin xác thực): {err}"
    }


async def live_check_single_proxy(
    raw_proxy: str,
    default_proto: str = "HTTP",
    check_tiktok: bool = True,
    check_trust: bool = True,
    timeout_sec: float = 6.0
) -> Dict[str, Any]:
    """
    Kiểm tra nhanh 1 proxy với đầy đủ thông tin:
    Live/Die, IP xuất, ISP/Nhà mạng, Thành phố, Ping thời gian thực, Khả năng kết nối TikTok.
    """
    cleaned_with_scheme = normalize_proxy_raw(raw_proxy, preserve_scheme=True)
    cleaned = normalize_proxy_raw(raw_proxy, preserve_scheme=False)
    parsed = parse_proxy_line(cleaned_with_scheme, default_proto)
    if not parsed:
        return {
            "proxy": raw_proxy,
            "protocol": default_proto.upper(),
            "live": False,
            "ip": "",
            "time": None,
            "isp": "",
            "city": "",
            "country": "",
            "tiktok_ok": False,
            "error": "Định dạng proxy không hợp lệ (Ví dụ đúng: 103.1.2.3:8080:user:pass)"
        }

    # Chặn SSRF quét port nội bộ qua live-check-batch
    from app.core.security import validate_proxy_host
    try:
        await asyncio.to_thread(validate_proxy_host, parsed["host"])
    except ValueError as ve:
        return {
            "proxy": cleaned,
            "protocol": (parsed.get("protocol") or default_proto).upper(),
            "live": False,
            "ip": "",
            "time": None,
            "isp": "",
            "city": "",
            "country": "",
            "tiktok_ok": False,
            "error": str(ve),
        }

    proto_str = (parsed.get("protocol") or default_proto).upper()

    def _do_check():
        t0 = time.time()
        try:
            info = _sync_probe_via_httpx(
                proto_str=proto_str,
                host=parsed["host"],
                port=parsed["port"],
                username=parsed["username"],
                password=parsed["password"],
                check_tiktok=check_tiktok,
                timeout_sec=timeout_sec,
            )
            elapsed = round((time.time() - t0), 2)
            return {
                "live": True,
                "ip": info["public_ip"],
                "country": info["country_code"],
                "city": info.get("city", ""),
                "isp": info.get("isp", "Việt Nam ISP"),
                "asn": info.get("asn", ""),
                "latency_ms": info["latency_ms"],
                "time": elapsed,
                "tiktok_ok": info.get("tiktok_ok", False),
                "error": None
            }
        except Exception as e_httpx:
            # Fallback PySocks cho SOCKS5 nếu httpx không xử lý được
            if proto_str in ["SOCKS", "SOCKS5", "SOCKS5H"]:
                try:
                    ip, cc, ms, isp, city, asn = _sync_check_via_ipwhois(
                        socks.SOCKS5, parsed["host"], parsed["port"],
                        parsed["username"], parsed["password"], timeout=timeout_sec
                    )
                    tt_ok = False
                    if check_tiktok:
                        try:
                            tt_ok, _, _ = _sync_check_tiktok_reachability(
                                socks.SOCKS5, parsed["host"], parsed["port"],
                                parsed["username"], parsed["password"], timeout=timeout_sec
                            )
                        except Exception:
                            tt_ok = False
                    elapsed = round((time.time() - t0), 2)
                    return {
                        "live": True,
                        "ip": ip,
                        "country": cc,
                        "city": city,
                        "isp": isp,
                        "asn": asn,
                        "latency_ms": ms,
                        "time": elapsed,
                        "tiktok_ok": tt_ok,
                        "error": None
                    }
                except Exception:
                    pass

            elapsed = round((time.time() - t0), 2)
            return {
                "live": False,
                "ip": "",
                "country": "",
                "city": "",
                "isp": "",
                "asn": "",
                "latency_ms": None,
                "time": elapsed,
                "tiktok_ok": False,
                "error": f"Không nhận được phản hồi ({type(e_httpx).__name__})"
            }

    res = await asyncio.to_thread(_do_check)
    res["proxy"] = cleaned
    res["protocol"] = proto_str
    res["trust"] = None
    if check_trust and res.get("live") and res.get("ip"):
        try:
            from app.services.ip_trust_service import check_ip_reputation
            trust_report = await check_ip_reputation(res["ip"])
            res["trust"] = trust_report
            if not res.get("isp") and trust_report.get("isp"):
                res["isp"] = trust_report["isp"]
            if not res.get("city") and trust_report.get("city"):
                res["city"] = trust_report["city"]
            if not res.get("asn") and trust_report.get("asn"):
                res["asn"] = trust_report["asn"]
        except Exception as e_trust:
            logger.debug(f"Lỗi check IP trust cho {res.get('ip')}: {e_trust}")
    return res
