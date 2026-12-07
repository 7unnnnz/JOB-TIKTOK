from datetime import datetime, timezone
import asyncio
import json
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.db.models.proxy import Proxy
from app.db.models.account import Account
from app.schemas.proxy import (
    ProxyCreate, ProxyUpdate, ProxyResponse, ProxyCheckResult, BulkProxyImportRequest
)
from app.core.security import encrypt_data, decrypt_data
from app.services.proxy_service import (
    check_proxy_health, parse_bulk_proxies, parse_proxy_line,
    live_check_single_proxy, normalize_proxy_raw
)
from app.services.ip_trust_service import check_ip_reputation
from app.core.logging import logger

router = APIRouter(prefix="/proxies", tags=["Proxies"])

@router.post("/bulk-import")
async def bulk_import_proxies(
    payload: BulkProxyImportRequest,
    db: AsyncSession = Depends(get_db)
):
    parsed_list = parse_bulk_proxies(payload.raw_text, payload.default_protocol)
    if not parsed_list:
        raise HTTPException(status_code=400, detail="Không tìm thấy proxy hợp lệ trong văn bản đã nhập!")

    created = []
    prefix = payload.name_prefix or "Proxy_VN"
    for i, item in enumerate(parsed_list, 1):
        # Check duplicate host & port
        existing = await db.execute(
            select(Proxy).where(Proxy.host == item["host"], Proxy.port == item["port"])
        )
        if existing.scalar_one_or_none():
            continue

        pw_enc = encrypt_data(item["password"]) if item["password"] else None
        name = f"{prefix}_{item['host'].replace('.', '_')}"

        proxy = Proxy(
            name=name,
            protocol=item["protocol"],
            host=item["host"],
            port=item["port"],
            username=item["username"],
            password_encrypted=pw_enc,
            proxy_type=payload.proxy_type,
            country_code="VN",
            timezone="Asia/Ho_Chi_Minh",
            status="UNCHECKED"
        )
        db.add(proxy)
        created.append(proxy)

    await db.commit()
    for p in created:
        await db.refresh(p)

    # Optional immediate parallel health check
    check_results = []
    if payload.auto_check and created:
        sem = asyncio.Semaphore(10)

        async def _check_item(p: Proxy):
            async with sem:
                res = await check_proxy_health(p)
                p.status = res["status"]
                p.last_checked_ip = res["public_ip"]
                p.latency_ms = res["latency_ms"]
                if res.get("detected_protocol") and res["detected_protocol"] != p.protocol:
                    p.protocol = res["detected_protocol"]
                return {
                    "id": p.id,
                    "host": p.host,
                    "port": p.port,
                    "protocol": p.protocol,
                    **res
                }

        check_results = await asyncio.gather(*(_check_item(p) for p in created))
        await db.commit()

    return {
        "success": True,
        "total_parsed": len(parsed_list),
        "imported_count": len(created),
        "proxies": [
            {
                "id": p.id,
                "name": p.name,
                "host": p.host,
                "port": p.port,
                "protocol": p.protocol,
                "username": p.username,
                "status": p.status,
                "last_checked_ip": p.last_checked_ip,
                "latency_ms": p.latency_ms
            }
            for p in created
        ],
        "check_results": check_results
    }

@router.get("/export-raw-list")
async def export_raw_proxies_list(db: AsyncSession = Depends(get_db)):
    """
    Trích xuất toàn bộ danh sách Proxy từ Kho hệ thống dưới dạng text (ip:port:user:pass)
    để nạp nhanh vào Live Checker Studio.
    """
    stmt = select(Proxy).order_by(Proxy.id.asc())
    proxies = list((await db.execute(stmt)).scalars().all())
    lines = []
    for p in proxies:
        pwd = decrypt_data(p.password_encrypted) if p.password_encrypted else ""
        proto = (p.protocol or "HTTP").lower()
        if proto in ("socks", "socks5"):
            if p.username:
                lines.append(f"socks5://{p.username}:{pwd}@{p.host}:{p.port}")
            else:
                lines.append(f"socks5://{p.host}:{p.port}")
        elif p.username:
            lines.append(f"{p.host}:{p.port}:{p.username}:{pwd}")
        else:
            lines.append(f"{p.host}:{p.port}")
    return {
        "total": len(lines),
        "raw_text": "\n".join(lines),
        "proxies": lines
    }

@router.get("", response_model=List[ProxyResponse])
async def list_proxies(
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Proxy).order_by(Proxy.id.desc())
    if status:
        stmt = stmt.where(Proxy.status == status)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.post("", response_model=ProxyResponse)
async def create_proxy(
    payload: ProxyCreate,
    db: AsyncSession = Depends(get_db)
):
    from app.core.security import validate_proxy_host, validate_outbound_url
    try:
        clean_host = await asyncio.to_thread(validate_proxy_host, payload.host)
        if payload.rotate_url and payload.rotate_url.strip():
            await asyncio.to_thread(validate_outbound_url, payload.rotate_url)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    password_enc = encrypt_data(payload.password) if payload.password else None
    proxy = Proxy(
        name=payload.name,
        protocol=payload.protocol.upper(),
        host=clean_host,
        port=payload.port,
        username=payload.username.strip() if payload.username else None,
        password_encrypted=password_enc,
        proxy_type=payload.proxy_type,
        rotate_url=payload.rotate_url,
        country_code=payload.country_code.upper(),
        timezone=payload.timezone,
        max_accounts=payload.max_accounts,
        status="UNCHECKED"
    )
    db.add(proxy)
    await db.commit()
    await db.refresh(proxy)
    return proxy


@router.get("/{proxy_id}", response_model=ProxyResponse)
async def get_proxy(proxy_id: int, db: AsyncSession = Depends(get_db)):
    proxy = await db.get(Proxy, proxy_id)
    if not proxy:
        raise HTTPException(status_code=404, detail="Proxy not found")
    return proxy


@router.put("/{proxy_id}", response_model=ProxyResponse)
async def update_proxy(
    proxy_id: int,
    payload: ProxyUpdate,
    db: AsyncSession = Depends(get_db)
):
    from app.core.security import validate_proxy_host, validate_outbound_url
    from app.services.proxy_guard import ProxyGuard

    proxy = await db.get(Proxy, proxy_id)
    if not proxy:
        raise HTTPException(status_code=404, detail="Proxy not found")

    data = payload.model_dump(exclude_unset=True)
    try:
        if "host" in data and data["host"]:
            data["host"] = await asyncio.to_thread(validate_proxy_host, data["host"])
        if "rotate_url" in data and data["rotate_url"]:
            await asyncio.to_thread(validate_outbound_url, data["rotate_url"])
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    if "password" in data:
        raw_pw = data.pop("password")
        if raw_pw:
            proxy.password_encrypted = encrypt_data(raw_pw)

    for k, v in data.items():
        setattr(proxy, k, v)

    await db.commit()
    await db.refresh(proxy)
    ProxyGuard.invalidate_cache(proxy_id)
    return proxy


@router.delete("/{proxy_id}")
async def delete_proxy(proxy_id: int, db: AsyncSession = Depends(get_db)):
    from app.services.proxy_guard import ProxyGuard
    proxy = await db.get(Proxy, proxy_id)
    if not proxy:
        raise HTTPException(status_code=404, detail="Proxy not found")
    await db.delete(proxy)
    await db.commit()
    ProxyGuard.invalidate_cache(proxy_id)
    return {"success": True, "message": f"Proxy {proxy_id} deleted"}


@router.post("/{proxy_id}/check", response_model=ProxyCheckResult)
async def check_proxy(proxy_id: int, db: AsyncSession = Depends(get_db)):
    from app.services.proxy_guard import ProxyGuard
    proxy = await db.get(Proxy, proxy_id)
    if not proxy:
        raise HTTPException(status_code=404, detail="Proxy not found")

    old_ip = proxy.last_checked_ip
    res = await check_proxy_health(proxy)
    new_status = res["status"]
    # Không xóa nhầm cờ DIRTY_IP thành ALIVE nếu IP xuất không đổi và trust vẫn là SPAM
    if new_status == "ALIVE" and proxy.status == "DIRTY_IP" and proxy.last_trust_grade == "SPAM" and res["public_ip"] == old_ip:
        new_status = "DIRTY_IP"
    proxy.status = new_status
    proxy.last_checked_ip = res["public_ip"]
    proxy.latency_ms = res["latency_ms"]
    if res.get("detected_protocol") and res["detected_protocol"] != proxy.protocol:
        proxy.protocol = res["detected_protocol"]

    await db.commit()
    await db.refresh(proxy)
    ProxyGuard.invalidate_cache(proxy_id)

    return ProxyCheckResult(
        proxy_id=proxy.id,
        is_alive=res["is_alive"],
        public_ip=res["public_ip"],
        country_code=res["country_code"],
        is_vn=res["is_vn"],
        latency_ms=res["latency_ms"],
        detected_protocol=res.get("detected_protocol"),
        message=res["message"]
    )


@router.post("/check-all")
async def check_all_proxies(db: AsyncSession = Depends(get_db)):
    """Fast parallel health check for all proxies using asyncio.gather."""
    from app.services.proxy_guard import ProxyGuard
    proxies = (await db.execute(select(Proxy))).scalars().all()
    if not proxies:
        return {"success": True, "total": 0, "alive_count": 0, "dead_count": 0, "results": []}

    sem = asyncio.Semaphore(10)

    async def _check_one(proxy: Proxy):
        async with sem:
            old_ip = proxy.last_checked_ip
            res = await check_proxy_health(proxy)
            new_status = res["status"]
            if new_status == "ALIVE" and proxy.status == "DIRTY_IP" and proxy.last_trust_grade == "SPAM" and res["public_ip"] == old_ip:
                new_status = "DIRTY_IP"
            proxy.status = new_status
            proxy.last_checked_ip = res["public_ip"]
            proxy.latency_ms = res["latency_ms"]
            if res.get("detected_protocol") and res["detected_protocol"] != proxy.protocol:
                proxy.protocol = res["detected_protocol"]
            ProxyGuard.invalidate_cache(proxy.id)
            return {
                "proxy_id": proxy.id,
                "name": proxy.name,
                "protocol": proxy.protocol,
                **res,
                "status": new_status,
            }

    results = await asyncio.gather(*(_check_one(p) for p in proxies))
    await db.commit()

    alive_count = sum(1 for r in results if r["status"] == "ALIVE")
    wrong_region_count = sum(1 for r in results if r["status"] == "WRONG_REGION")
    dead_count = sum(1 for r in results if r["status"] == "DEAD")

    return {
        "success": True,
        "total": len(proxies),
        "alive_count": alive_count,
        "wrong_region_count": wrong_region_count,
        "dead_count": dead_count,
        "results": results
    }


# =========================================================================
# PROXYCHECK.VN INHERITED & EXTENDED APIS (LIVE CHECKER STUDIO)
# =========================================================================

class LiveCheckBatchRequest(BaseModel):
    proxies: List[str] = Field(..., description="Danh sách các dòng proxy thô")
    protocol: str = Field("HTTP", description="'HTTP' hoặc 'SOCKS5'")
    check_tiktok: bool = Field(True, description="Kiểm tra khả năng kết nối tới TikTok")
    check_trust: bool = Field(True, description="Kiểm tra Độ Sạch / Fraud Score / 12 Blacklists")
    concurrency: int = Field(10, ge=1, le=50)


class CheckIpTrustRequest(BaseModel):
    ip: str = Field(..., description="Địa chỉ IPv4 cần kiểm tra uy tín")
    force_refresh: bool = Field(False, description="Bỏ qua cache 15 phút")


class AutoAssignChannelsRequest(BaseModel):
    live_proxies: List[str] = Field(..., description="Danh sách proxy sống cần gán")
    protocol: str = Field("HTTP", description="'HTTP' hoặc 'SOCKS5'")
    proxy_type: str = Field("VN_STATIC_RESIDENTIAL", description="Loại proxy")


@router.post("/live-check-batch")
async def live_check_batch_endpoint(req: LiveCheckBatchRequest):
    """
    Kiểm tra hàng loạt proxy song song tương tự proxycheck.vn,
    đồng thời mở rộng thêm kiểm tra kết nối TikTok và nhận diện nhà mạng (ISP).
    """
    raw_lines = req.proxies
    if not raw_lines:
        return {"ok": True, "total": 0, "live_count": 0, "die_count": 0, "data": []}

    # Normalize & lọc trùng
    unique_proxies = []
    seen = set()
    for line in raw_lines:
        c = normalize_proxy_raw(line)
        if c and c not in seen:
            seen.add(c)
            unique_proxies.append(c)

    if not unique_proxies:
        return {"ok": True, "total": 0, "live_count": 0, "die_count": 0, "data": []}

    sem = asyncio.Semaphore(req.concurrency)

    async def _check_one(item: str, idx: int):
        async with sem:
            res = await live_check_single_proxy(
                raw_proxy=item,
                default_proto=req.protocol,
                check_tiktok=req.check_tiktok,
                check_trust=req.check_trust,
                timeout_sec=6.0
            )
            res["order"] = idx
            return res

    tasks = [_check_one(p, i) for i, p in enumerate(unique_proxies)]
    results = await asyncio.gather(*tasks)

    live_count = sum(1 for r in results if r.get("live"))
    die_count = len(results) - live_count
    clean_count = sum(1 for r in results if r.get("live") and (r.get("trust") or {}).get("is_clean"))

    return {
        "ok": True,
        "total": len(results),
        "live_count": live_count,
        "die_count": die_count,
        "clean_count": clean_count,
        "data": results
    }


@router.post("/check-ip-trust")
async def check_ip_trust_endpoint(req: CheckIpTrustRequest):
    """
    Kiểm tra độ sạch - spam - trust của 1 địa chỉ IP (Kế thừa IPQualityScore + CleanIP + Scamalytics + APIVoid).
    """
    try:
        report = await check_ip_reputation(req.ip, force_refresh=req.force_refresh)
        return {"ok": True, "trust": report}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi kiểm tra uy tín IP: {str(e)}")


@router.get("/{proxy_id}/trust")
async def check_saved_proxy_trust(proxy_id: int, force_refresh: bool = False, db: AsyncSession = Depends(get_db)):
    """
    Kiểm tra độ sạch & điểm Fraud Score cho 1 Proxy đã lưu trong Kho Hệ Thống.
    """
    proxy = await db.get(Proxy, proxy_id)
    if not proxy:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy Proxy #{proxy_id}")

    target_ip = proxy.last_checked_ip
    if not target_ip:
        health = await check_proxy_health(proxy)
        proxy.status = health["status"]
        proxy.last_checked_ip = health["public_ip"]
        proxy.latency_ms = health["latency_ms"]
        await db.commit()
        target_ip = health["public_ip"]

    if not target_ip:
        raise HTTPException(status_code=400, detail=f"Proxy #{proxy_id} đang chết hoặc không lấy được IP xuất!")

    from app.services.proxy_guard import ProxyGuard, evaluate_ip_trust_policy

    report = await check_ip_reputation(target_ip, force_refresh=force_refresh)
    proxy.last_fraud_score = report.get("fraud_score")
    proxy.last_trust_grade = report.get("grade")
    proxy.last_ip_type = report.get("ip_type")
    proxy.last_isp = (report.get("isp") or "")[:150] or None
    proxy.trust_checked_at = datetime.now(timezone.utc)
    blocked, _, _ = evaluate_ip_trust_policy(report)
    if blocked or report.get("grade") == "SPAM":
        proxy.status = "DIRTY_IP"
    elif proxy.status == "DIRTY_IP" and report.get("grade") in ("CLEAN", "MEDIUM"):
        proxy.status = "ALIVE"
    await db.commit()
    ProxyGuard.invalidate_cache(proxy.id)
    return {"ok": True, "proxy_id": proxy.id, "proxy_name": proxy.name, "trust": report}


@router.post("/check-all-trust")
async def check_all_proxies_trust(force_refresh: bool = False, db: AsyncSession = Depends(get_db)):
    """Quét độ sạch IP (Scamalytics + ProxyCheck.io + HTTPS IPWhois + 12 DNSBL Blacklists) cho toàn bộ kho Proxy và lưu vào DB."""
    from app.services.proxy_guard import ProxyGuard, evaluate_ip_trust_policy

    proxies = (await db.execute(select(Proxy).order_by(Proxy.id.asc()))).scalars().all()
    if not proxies:
        return {"ok": True, "total": 0, "clean_count": 0, "risky_count": 0, "spam_count": 0, "results": []}

    sem = asyncio.Semaphore(5)

    async def _scan_one(p: Proxy):
        async with sem:
            if not p.last_checked_ip or force_refresh:
                health = await check_proxy_health(p)
                p.status = health["status"]
                p.last_checked_ip = health["public_ip"]
                p.latency_ms = health["latency_ms"]
            ip = p.last_checked_ip
            if not ip:
                return {"proxy_id": p.id, "name": p.name, "ok": False, "grade": None, "fraud_score": None}
            try:
                rep = await check_ip_reputation(ip, force_refresh=force_refresh)
                p.last_fraud_score = rep.get("fraud_score")
                p.last_trust_grade = rep.get("grade")
                p.last_ip_type = rep.get("ip_type")
                p.last_isp = (rep.get("isp") or "")[:150] or None
                p.trust_checked_at = datetime.now(timezone.utc)
                blocked, _, _ = evaluate_ip_trust_policy(rep)
                if blocked or rep.get("grade") == "SPAM":
                    p.status = "DIRTY_IP"
                elif p.status == "DIRTY_IP" and rep.get("grade") in ("CLEAN", "MEDIUM"):
                    p.status = "ALIVE"
                ProxyGuard.invalidate_cache(p.id)
                return {
                    "proxy_id": p.id,
                    "name": p.name,
                    "ok": True,
                    "ip": ip,
                    "fraud_score": p.last_fraud_score,
                    "grade": p.last_trust_grade,
                    "ip_type": p.last_ip_type,
                    "isp": p.last_isp,
                }
            except Exception as e:
                return {"proxy_id": p.id, "name": p.name, "ok": False, "error": type(e).__name__}

    results = await asyncio.gather(*(_scan_one(p) for p in proxies))
    await db.commit()
    clean_cnt = sum(1 for r in results if r.get("grade") == "CLEAN")
    risky_cnt = sum(1 for r in results if r.get("grade") in ("MEDIUM", "RISKY"))
    spam_cnt = sum(1 for r in results if r.get("grade") == "SPAM")
    return {
        "ok": True,
        "total": len(proxies),
        "clean_count": clean_cnt,
        "risky_count": risky_cnt,
        "spam_count": spam_cnt,
        "results": results,
    }


@router.post("/auto-assign-channels")
async def auto_assign_channels_endpoint(req: AutoAssignChannelsRequest, db: AsyncSession = Depends(get_db)):
    """
    Lấy danh sách các proxy LIVE vừa check:
    1. Lưu tự động vào DB proxies (tránh trùng lặp).
    2. Tự động gán 1:1 cho 10 Kênh TikTok theo thứ tự ID.
    """
    if not req.live_proxies:
        raise HTTPException(status_code=400, detail="Không có proxy hoạt động nào để gán!")

    # 1. Parse & lưu proxies
    proxy_objs = []
    for line in req.live_proxies:
        c = normalize_proxy_raw(line)
        parsed = parse_proxy_line(c, req.protocol)
        if not parsed:
            continue

        stmt = select(Proxy).where(Proxy.host == parsed["host"], Proxy.port == parsed["port"])
        p = (await db.execute(stmt)).scalar_one_or_none()
        if not p:
            pw_enc = encrypt_data(parsed["password"]) if parsed["password"] else None
            p = Proxy(
                name=f"VN_{parsed['host'].replace('.', '_')}",
                protocol=parsed["protocol"],
                host=parsed["host"],
                port=parsed["port"],
                username=parsed["username"],
                password_encrypted=pw_enc,
                proxy_type=req.proxy_type,
                country_code="VN",
                timezone="Asia/Ho_Chi_Minh",
                status="ALIVE"
            )
            db.add(p)
            await db.flush()
        else:
            p.status = "ALIVE"
        proxy_objs.append(p)

    if not proxy_objs:
        raise HTTPException(status_code=400, detail="Không tìm thấy proxy hợp lệ để gán!")

    # 2. Truy vấn danh sách kênh TikTok đang hoạt động (bỏ qua Kho lưu trữ)
    from app.db.session import not_archived_clause
    accs_res = await db.execute(select(Account).where(not_archived_clause()).order_by(Account.id.asc()))
    accounts = list(accs_res.scalars().all())

    from app.services.fingerprint_generator import upgrade_fingerprint_preserve_identity, build_proxy_geo_dict
    assignments = []
    # Phân bổ cân bằng qua toàn bộ danh sách proxy_objs cho tất cả kênh (VD 30 acc / 15 proxy => 2 acc/proxy)
    usage_counts: Dict[int, int] = {p.id: 0 for p in proxy_objs}
    for acc in accounts:
        under_cap = [p for p in proxy_objs if usage_counts[p.id] < max(1, int(p.max_accounts or 2))]
        pool = under_cap or proxy_objs
        target_proxy = min(pool, key=lambda p: (usage_counts[p.id], p.id))
        usage_counts[target_proxy.id] += 1

        acc.proxy_id = target_proxy.id
        cur_fp = {}
        if acc.fingerprint_config_json:
            try:
                cur_fp = json.loads(acc.fingerprint_config_json)
            except Exception:
                cur_fp = {}
        synced_fp, _ = upgrade_fingerprint_preserve_identity(
            cur_fp,
            account_id=acc.id,
            engine=acc.browser_engine or "PATCHRIGHT",
            proxy_geo=build_proxy_geo_dict(target_proxy),
        )
        acc.fingerprint_config_json = json.dumps(synced_fp, ensure_ascii=False)
        assignments.append({
            "account_id": acc.id,
            "username": acc.username,
            "display_name": acc.display_name or acc.username,
            "proxy_id": target_proxy.id,
            "proxy": f"{target_proxy.host}:{target_proxy.port}"
        })

    await db.commit()
    return {
        "success": True,
        "assigned_count": len(assignments),
        "total_accounts": len(accounts),
        "assignments": assignments
    }
