from __future__ import annotations

import copy
import ctypes
import glob
import hashlib
import json
import os
import random
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

import fpgen

POPULAR_SCREENS = [
    {"width": 1920, "height": 1080},
    {"width": 1536, "height": 864},
    {"width": 1440, "height": 900},
    {"width": 1366, "height": 768},
    {"width": 1600, "height": 900},
]

WEBGL_RENDERERS = [
    {
        "vendor": "Google Inc. (NVIDIA)",
        "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (NVIDIA)",
        "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (NVIDIA)",
        "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (NVIDIA)",
        "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (NVIDIA)",
        "renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (ATI Technologies Inc.)",
        "renderer": "ANGLE (ATI Technologies Inc., AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
    {
        "vendor": "Google Inc. (Intel)",
        "renderer": "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)",
    },
]

_MAC_GPUS = [
    {
        "vendor": "Google Inc. (Apple)",
        "renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)",
    },
    {
        "vendor": "Google Inc. (Apple)",
        "renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M1 Pro, Unspecified Version)",
    },
    {
        "vendor": "Google Inc. (Intel)",
        "renderer": "ANGLE (Intel, ANGLE Metal Renderer: Intel(R) Iris(TM) Plus Graphics 655, Unspecified Version)",
    },
]

_LINUX_GPUS = [
    {
        "vendor": "Google Inc. (Intel)",
        "renderer": "ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)",
    },
    {
        "vendor": "Google Inc. (AMD)",
        "renderer": "ANGLE (AMD, AMD Radeon RX 580 Series (polaris10, LLVM 15.0.7), OpenGL 4.6)",
    },
]

_OS_FONTS = {
    "windows": ["Arial", "Calibri", "Cambria", "Consolas", "Courier New", "Georgia", "Segoe UI", "Tahoma", "Times New Roman", "Verdana"],
    "macos": ["Arial", "Courier New", "Georgia", "Helvetica", "Helvetica Neue", "Menlo", "Monaco", "Times New Roman"],
    "linux": ["DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "Liberation Sans", "Liberation Mono", "Noto Sans", "Ubuntu"],
}

_COUNTRY_GEO_DEFAULTS = {
    "VN": ("Asia/Ho_Chi_Minh", "vi-VN", ["vi-VN", "vi", "en-US", "en"], 10.8231, 106.6297),
    "US": ("America/New_York", "en-US", ["en-US", "en"], 40.7128, -74.0060),
    "GB": ("Europe/London", "en-GB", ["en-GB", "en"], 51.5074, -0.1278),
    "SG": ("Asia/Singapore", "en-SG", ["en-SG", "en"], 1.3521, 103.8198),
    "JP": ("Asia/Tokyo", "ja-JP", ["ja-JP", "ja", "en-US", "en"], 35.6762, 139.6503),
    "DE": ("Europe/Berlin", "de-DE", ["de-DE", "de", "en-US", "en"], 52.5200, 13.4050),
}

# Chromium valid navigator.deviceMemory values (spec caps at 8 GB)
_VALID_DEVICE_MEMORY = (4, 8)


def _read_win_pe_version(exe_path: str) -> Optional[str]:
    """Read Windows PE FileVersion via Win32 version.dll in <1ms without spawning subprocesses."""
    if sys.platform != "win32" or not exe_path or not os.path.exists(exe_path):
        return None
    try:
        version_dll = ctypes.windll.version
        size = version_dll.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
            return None
        lplp = ctypes.c_void_p()
        pu_len = ctypes.c_uint()
        if not version_dll.VerQueryValueW(buf, "\\", ctypes.byref(lplp), ctypes.byref(pu_len)):
            return None
        if not lplp.value:
            return None

        class _VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", ctypes.c_uint32),
                ("dwStrucVersion", ctypes.c_uint32),
                ("dwFileVersionMS", ctypes.c_uint32),
                ("dwFileVersionLS", ctypes.c_uint32),
            ]

        info = _VS_FIXEDFILEINFO.from_address(lplp.value)
        if info.dwSignature != 0xFEEF04BD:
            return None
        v1 = (info.dwFileVersionMS >> 16) & 0xFFFF
        v2 = info.dwFileVersionMS & 0xFFFF
        v3 = (info.dwFileVersionLS >> 16) & 0xFFFF
        v4 = info.dwFileVersionLS & 0xFFFF
        if v1 >= 100:
            return f"{v1}.{v2}.{v3}.{v4}"
    except Exception:
        return None
    return None


@lru_cache(maxsize=1)
def detect_installed_chromium_version() -> Tuple[str, str]:
    """
    Detect actual Chromium binary version shipped with Patchright/Playwright so User-Agent
    and Sec-CH-UA match real TLS/JA4/JS features 100% (prevents Chrome version skew).
    Returns (major_str, full_version_str).
    """
    candidates: List[str] = []
    # Prefer Patchright's exact bundled executable path if installed
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        # Sort ascending by revision folder name; Patchright 1.64 uses chromium-1248
        exes = sorted(glob.glob(os.path.join(local_app, "ms-playwright", "chromium-*", "chrome-win*", "chrome.exe")))
        candidates.extend(exes)
    try:
        from patchright._impl._driver import compute_driver_executable  # noqa: F401
        import patchright
        browsers_json = Path(patchright.__file__).resolve().parent / "driver" / "package" / "browsers.json"
        if browsers_json.exists() and local_app:
            bdata = json.loads(browsers_json.read_text(encoding="utf-8", errors="ignore"))
            for b in bdata.get("browsers", []):
                if b.get("name") == "chromium" and b.get("revision"):
                    rev = str(b["revision"])
                    exact_exes = glob.glob(os.path.join(local_app, "ms-playwright", f"chromium-{rev}", "chrome-win*", "chrome.exe"))
                    if exact_exes:
                        candidates = exact_exes + candidates
                    break
    except Exception:
        pass

    for exe in candidates:
        ver = _read_win_pe_version(exe)
        if ver:
            major = ver.split(".")[0]
            return major, ver

    return "136", "136.0.7103.93"


def _extract_chrome_major(ua: str) -> str:
    m = re.search(r"Chrome/(\d+)", ua or "")
    if m:
        return m.group(1)
    return detect_installed_chromium_version()[0]


def _build_grease_brand(major_int: int) -> Tuple[str, str]:
    """Chromium official GREASE brand/version rotation formula (matches Blink user_agent_utils.cc)."""
    chars = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"]
    versions = ["8", "99", "24"]
    c1 = chars[major_int % len(chars)]
    c2 = chars[(major_int + 1) % len(chars)]
    brand = f"Not{c1}A{c2}Brand"
    ver = versions[major_int % len(versions)]
    return brand, ver


def _build_chrome_ua(major: str, os_type: str) -> str:
    if os_type == "macos":
        return f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    if os_type == "linux":
        return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    return f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


def _build_sec_ch_ua(major: str, os_type: str, full_version: Optional[str] = None) -> Dict[str, Any]:
    plat_map = {
        "windows": ("Windows", "15.0.0", "x86"),
        "macos": ("macOS", "14.5.0", "arm"),
        "linux": ("Linux", "6.5.0", "x86"),
    }
    ch_plat, ch_pver, ch_arch = plat_map.get(os_type, ("Windows", "15.0.0", "x86"))
    det_major, det_full = detect_installed_chromium_version()
    if full_version and full_version.startswith(f"{major}."):
        actual_full = full_version
    elif major == det_major:
        actual_full = det_full
    else:
        actual_full = f"{major}.0.6998.165"

    try:
        m_int = int(major)
    except (ValueError, TypeError):
        m_int = 136
    grease_brand, grease_ver = _build_grease_brand(m_int)

    # Chromium brand ordering permutation by major % 6
    base_brands = [
        {"brand": grease_brand, "version": grease_ver},
        {"brand": "Chromium", "version": str(major)},
        {"brand": "Google Chrome", "version": str(major)},
    ]
    orders = (
        (0, 1, 2),
        (0, 2, 1),
        (1, 0, 2),
        (1, 2, 0),
        (2, 0, 1),
        (2, 1, 0),
    )
    perm = orders[m_int % len(orders)]
    ordered_brands = [base_brands[i] for i in perm]

    return {
        "brands": ordered_brands,
        "greaseBrand": grease_brand,
        "greaseVersion": grease_ver,
        "fullVersion": actual_full,
        "platform": ch_plat,
        "platformVersion": ch_pver,
        "architecture": ch_arch,
        "bitness": "64",
        "mobile": False,
    }


def _synth_mac(rng: random.Random) -> str:
    first = (rng.randint(0, 255) & 0xFC) | 0x02
    return ":".join(f"{b:02X}" for b in [first, *[rng.randint(0, 255) for _ in range(5)]])


def _synth_local_ip(rng: random.Random) -> str:
    return f"192.168.{rng.randint(1, 10)}.{rng.randint(15, 240)}"


def _synth_media_devices(rng: random.Random, os_type: str) -> List[Dict[str, str]]:
    def _hid(tag: str) -> str:
        return hashlib.sha256(f"{rng.random()}-{tag}".encode()).hexdigest()[:48]

    mic = "Microphone (Realtek(R) Audio)" if os_type == "windows" else "Built-in Microphone"
    spk = "Speakers (Realtek(R) Audio)" if os_type == "windows" else "Built-in Output"
    cam = "Integrated Webcam (04f2:b67f)" if os_type == "windows" else "FaceTime HD Camera"
    grp = _hid("grp")[:24]
    return [
        {"deviceId": "default", "kind": "audioinput", "label": f"Default - {mic}", "groupId": grp},
        {"deviceId": _hid("mic"), "kind": "audioinput", "label": mic, "groupId": grp},
        {"deviceId": "default", "kind": "audiooutput", "label": f"Default - {spk}", "groupId": grp},
        {"deviceId": _hid("spk"), "kind": "audiooutput", "label": spk, "groupId": grp},
        {"deviceId": _hid("cam"), "kind": "videoinput", "label": cam, "groupId": _hid("camgrp")[:24]},
    ]


def generate_hardware_fingerprint(
    account_id: int = 0,
    os_type: Literal["windows", "macos", "linux"] = "windows",
    engine: str = "PATCHRIGHT",
    seed: Optional[int] = None,
    proxy_geo: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Generate a coherent, realistic hardware & browser fingerprint matched to the real
    installed Chromium binary version, with Chromium-spec deviceMemory in [4, 8].
    """
    actual_seed = seed if seed is not None else random.SystemRandom().randint(100_000, 999_999_999)
    rng = random.Random(actual_seed)

    norm_os = os_type if os_type in ("windows", "macos", "linux") else "windows"
    is_firefox = str(engine or "").upper() in ("CAMOUFOX_CPP",)
    browser_target = "firefox" if is_firefox else "chrome"

    try:
        raw = fpgen.generate(os=norm_os, browser=browser_target)
    except Exception:
        raw = {}

    nav = raw.get("navigator", {}) if isinstance(raw, dict) else {}
    det_major, det_full = detect_installed_chromium_version()
    if is_firefox:
        raw_ua = str(nav.get("userAgent") or "")
        if not raw_ua or "Firefox/" not in raw_ua:
            if norm_os == "macos":
                raw_ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:135.0) Gecko/20100101 Firefox/135.0"
            elif norm_os == "linux":
                raw_ua = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
            else:
                raw_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0"
    else:
        # Match actual Patchright Chromium major so JA4/TLS/JS features never skew
        raw_ua = _build_chrome_ua(det_major, norm_os)

    platform = {"windows": "Win32", "macos": "MacIntel", "linux": "Linux x86_64"}[norm_os]

    # Screen dimensions (coherent & desktop-grade)
    scr_raw = raw.get("screen", {}) if isinstance(raw, dict) else {}
    sw = int(scr_raw.get("width") or 0)
    sh = int(scr_raw.get("height") or 0)
    if sw < 1200 or sh < 720:
        picked_scr = rng.choice(POPULAR_SCREENS)
        sw, sh = picked_scr["width"], picked_scr["height"]

    # GPU WebGL matched strictly to OS
    gpu_raw = raw.get("gpu", {}) if isinstance(raw, dict) else {}
    gpu_vendor = str(gpu_raw.get("vendor") or "")
    gpu_renderer = str(gpu_raw.get("renderer") or "")
    if (
        not gpu_vendor
        or not gpu_renderer
        or (norm_os == "windows" and ("Metal" in gpu_renderer or "Apple" in gpu_renderer or "Mesa" in gpu_renderer))
        or (norm_os == "macos" and ("Direct3D" in gpu_renderer or "Mesa" in gpu_renderer))
        or (norm_os == "linux" and ("Direct3D" in gpu_renderer or "Metal" in gpu_renderer))
    ):
        pool = WEBGL_RENDERERS if norm_os == "windows" else (_MAC_GPUS if norm_os == "macos" else _LINUX_GPUS)
        picked_gpu = rng.choice(pool)
        gpu_vendor, gpu_renderer = picked_gpu["vendor"], picked_gpu["renderer"]

    try:
        raw_hw = int(nav.get("hardwareConcurrency"))
    except (TypeError, ValueError):
        raw_hw = 0
    hardware_concurrency = raw_hw if raw_hw in (8, 12, 16, 20) else rng.choice([8, 12, 16, 20])

    # Real Chromium strictly caps navigator.deviceMemory at 8 GB ({0.25, 0.5, 1, 2, 4, 8})
    try:
        raw_mem = int(nav.get("deviceMemory"))
    except (TypeError, ValueError):
        raw_mem = 0
    device_memory = raw_mem if raw_mem in _VALID_DEVICE_MEMORY else rng.choice([4, 8, 8])

    canvas_seed = round(rng.uniform(0.0001, 0.0099), 6)
    audio_seed = round(rng.uniform(0.0001, 0.0099), 6)
    webgl_seed = (actual_seed * 31 + 7) % 2_147_483_647
    rects_seed = (actual_seed * 43 + 23) % 2_147_483_647
    debug_port = 9222 + (account_id if account_id > 0 else rng.randint(100, 900))

    tz, locale, langs, lat, lon = _COUNTRY_GEO_DEFAULTS["VN"]
    webrtc_public_ip = ""
    if proxy_geo:
        cc = str(proxy_geo.get("country_code") or proxy_geo.get("country") or "").upper()
        if cc in _COUNTRY_GEO_DEFAULTS:
            tz, locale, langs, lat, lon = _COUNTRY_GEO_DEFAULTS[cc]
        if proxy_geo.get("timezone"):
            tz = str(proxy_geo["timezone"])
        if proxy_geo.get("latitude") is not None and proxy_geo.get("longitude") is not None:
            lat = float(proxy_geo["latitude"])
            lon = float(proxy_geo["longitude"])
        if proxy_geo.get("ip"):
            webrtc_public_ip = str(proxy_geo["ip"])

    return {
        "os": norm_os,
        "platform": platform,
        "locale": locale,
        "languages": langs,
        "timezone": tz,
        "debug_port": debug_port,
        "fingerprintSeed": actual_seed,
        "userAgent": raw_ua,
        "secChUa": _build_sec_ch_ua(det_major, norm_os, full_version=det_full) if not is_firefox else {},
        "screen": {
            "width": sw,
            "height": sh,
            "availWidth": sw,
            "availHeight": max(600, sh - 40),
            "colorDepth": 24,
            "pixelDepth": 24,
            "devicePixelRatio": 1.0,
        },
        "webgl": {
            "vendor": gpu_vendor,
            "renderer": gpu_renderer,
            "mode": "noise",
            "noiseSeed": webgl_seed,
        },
        "canvasMode": "noise",
        "canvasNoiseSeed": canvas_seed,
        "audioMode": "noise",
        "audioNoiseSeed": audio_seed,
        "audioNoise": audio_seed,
        "clientRectsMode": "noise",
        "clientRectsNoiseSeed": rects_seed,
        "hardwareConcurrency": hardware_concurrency,
        "deviceMemory": device_memory,
        "maxTouchPoints": 0,
        "mediaDevices": _synth_media_devices(rng, norm_os),
        "geolocation": {
            "mode": "auto",
            "latitude": lat,
            "longitude": lon,
            "accuracy": float(rng.randint(15, 55)),
        },
        "webrtc": {
            "mode": "proxy_ip" if webrtc_public_ip else "altered",
            "policy": "disable_non_proxied_udp",
            "block_leak": True,
            "publicIp": webrtc_public_ip,
            "localIp": _synth_local_ip(rng),
        },
        "macAddress": _synth_mac(rng),
        "fonts": list(_OS_FONTS[norm_os]),
    }


def validate_hardware_fingerprint(
    fp: Dict[str, Any],
    has_proxy: bool = False,
    proxy_timezone: str = "",
) -> Dict[str, Any]:
    """Validate internal coherence across OS, UA, Platform, GPU, Client Hints, deviceMemory, Screen, WebRTC, and Timezone."""
    issues: List[Dict[str, str]] = []
    score = 0

    os_type = str(fp.get("os") or "windows").lower()
    ua = str(fp.get("userAgent") or "")
    platform = str(fp.get("platform") or "")
    webgl = fp.get("webgl") or {}
    renderer = str(webgl.get("renderer") or "")
    screen = fp.get("screen") or {}
    webrtc = fp.get("webrtc") or {}

    if os_type == "windows":
        if ua and "Windows" not in ua:
            score += 30
            issues.append({"code": "UA_OS_MISMATCH", "severity": "critical", "message": "OS Windows nhưng User-Agent không phải Windows"})
        if platform and platform != "Win32":
            score += 25
            issues.append({"code": "PLATFORM_MISMATCH", "severity": "critical", "message": f"navigator.platform='{platform}' lệch Win32"})
        if any(k in renderer for k in ("Metal", "Apple", "Mesa")):
            score += 25
            issues.append({"code": "GPU_OS_MISMATCH", "severity": "critical", "message": "GPU macOS/Linux gắn trên profile Windows"})
    elif os_type == "macos":
        if ua and "Macintosh" not in ua and "Mac OS" not in ua:
            score += 30
            issues.append({"code": "UA_OS_MISMATCH", "severity": "critical", "message": "OS macOS nhưng User-Agent không phải Macintosh"})
        if platform and platform != "MacIntel":
            score += 25
            issues.append({"code": "PLATFORM_MISMATCH", "severity": "critical", "message": f"navigator.platform='{platform}' lệch MacIntel"})
        if any(k in renderer for k in ("Direct3D", "Mesa")):
            score += 25
            issues.append({"code": "GPU_OS_MISMATCH", "severity": "critical", "message": "GPU Direct3D/Mesa bất thường trên macOS"})
    elif os_type == "linux":
        if ua and "Linux" not in ua and "X11" not in ua:
            score += 30
            issues.append({"code": "UA_OS_MISMATCH", "severity": "critical", "message": "OS Linux nhưng User-Agent không chứa Linux/X11"})
        if platform and not platform.startswith("Linux"):
            score += 25
            issues.append({"code": "PLATFORM_MISMATCH", "severity": "critical", "message": f"navigator.platform='{platform}' lệch Linux"})
        if any(k in renderer for k in ("Direct3D", "Metal")):
            score += 25
            issues.append({"code": "GPU_OS_MISMATCH", "severity": "critical", "message": "GPU Direct3D/Metal bất thường trên Linux"})

    try:
        dev_mem = float(fp.get("deviceMemory") or 8)
    except (TypeError, ValueError):
        dev_mem = 8.0
    if dev_mem > 8:
        score += 25
        issues.append({"code": "DEVICE_MEMORY_IMPOSSIBLE", "severity": "critical", "message": f"navigator.deviceMemory={dev_mem} vượt ngưỡng tối đa 8 GB của Chromium"})

    sec_ch = fp.get("secChUa") or {}
    if ua and "Chrome/" in ua:
        ua_major = _extract_chrome_major(ua)
        if isinstance(sec_ch, dict) and sec_ch.get("brands"):
            ch_majors = {str(b.get("version")) for b in sec_ch["brands"] if b.get("brand") in ("Chromium", "Google Chrome")}
            if ch_majors and ua_major not in ch_majors:
                score += 20
                issues.append({"code": "CLIENT_HINTS_DRIFT", "severity": "critical", "message": f"User-Agent v{ua_major} lệch sec-ch-ua {sorted(ch_majors)}"})
        det_major, _ = detect_installed_chromium_version()
        try:
            if abs(int(ua_major) - int(det_major)) > 5:
                score += 20
                issues.append({"code": "CHROME_BINARY_SKEW", "severity": "warn", "message": f"UA Chrome/{ua_major} lệch binary Chromium/{det_major} thực tế"})
        except ValueError:
            pass

    sw, sh = int(screen.get("width") or 1920), int(screen.get("height") or 1080)
    aw, ah = int(screen.get("availWidth") or sw), int(screen.get("availHeight") or sh)
    if aw > sw or ah > sh or sw < 800 or sh < 600:
        score += 15
        issues.append({"code": "SCREEN_INVALID", "severity": "warn", "message": "Kích thước màn hình/availWidth không hợp lệ"})

    if has_proxy and (not webrtc.get("block_leak", True) or webrtc.get("mode") == "real"):
        score += 25
        issues.append({"code": "WEBRTC_IP_LEAK", "severity": "critical", "message": "WebRTC chưa bật bảo vệ chống lộ IP thật khi dùng Proxy"})

    tz = str(fp.get("timezone") or "")
    if proxy_timezone and tz and proxy_timezone != tz:
        score += 20
        issues.append({"code": "TIMEZONE_PROXY_MISMATCH", "severity": "critical", "message": f"Timezone profile ({tz}) lệch IP Proxy ({proxy_timezone})"})

    capped = min(100, score)
    status = "high_risk" if capped >= 40 else ("warning" if capped > 0 else "clean")
    return {"risk_score": capped, "status": status, "issues": issues}


def auto_fix_hardware_fingerprint(
    fp: Dict[str, Any],
    proxy_geo: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Repair detected contradictions in an existing fingerprint dict while keeping stable seeds."""
    fixed = copy.deepcopy(fp or {})
    os_type = str(fixed.get("os") or "windows").lower()
    if os_type not in ("windows", "macos", "linux"):
        os_type = "windows"
    fixed["os"] = os_type
    fixed["platform"] = {"windows": "Win32", "macos": "MacIntel", "linux": "Linux x86_64"}[os_type]

    det_major, det_full = detect_installed_chromium_version()
    ua = str(fixed.get("userAgent") or "")
    is_fx = "Firefox/" in ua or str(fixed.get("engine") or "").upper() == "CAMOUFOX_CPP"
    if is_fx:
        if os_type == "macos" and "Macintosh" not in ua:
            fixed["userAgent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:135.0) Gecko/20100101 Firefox/135.0"
        elif os_type == "linux" and "Linux" not in ua:
            fixed["userAgent"] = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
        elif os_type == "windows" and "Windows" not in ua:
            fixed["userAgent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0"
        fixed["secChUa"] = {}
    else:
        fixed["userAgent"] = _build_chrome_ua(det_major, os_type)
        fixed["secChUa"] = _build_sec_ch_ua(det_major, os_type, full_version=det_full)

    # Clamp deviceMemory to Chromium spec (<= 8 GB)
    try:
        dm = int(fixed.get("deviceMemory") or 8)
    except (TypeError, ValueError):
        dm = 8
    fixed["deviceMemory"] = dm if dm in _VALID_DEVICE_MEMORY else 8

    webgl = dict(fixed.get("webgl") or {})
    renderer = str(webgl.get("renderer") or "")
    if os_type == "windows" and (not renderer or any(k in renderer for k in ("Metal", "Apple", "Mesa"))):
        webgl.update(WEBGL_RENDERERS[0])
    elif os_type == "macos" and (not renderer or any(k in renderer for k in ("Direct3D", "Mesa"))):
        webgl.update(_MAC_GPUS[0])
    elif os_type == "linux" and (not renderer or any(k in renderer for k in ("Direct3D", "Metal"))):
        webgl.update(_LINUX_GPUS[0])
    webgl.setdefault("mode", "noise")
    webgl.setdefault("noiseSeed", 104729)
    fixed["webgl"] = webgl

    screen = dict(fixed.get("screen") or {"width": 1920, "height": 1080})
    sw = max(800, int(screen.get("width") or 1920))
    sh = max(600, int(screen.get("height") or 1080))
    screen["width"] = sw
    screen["height"] = sh
    screen["availWidth"] = min(sw, int(screen.get("availWidth") or sw))
    screen["availHeight"] = min(sh, int(screen.get("availHeight") or (sh - 40)))
    screen.setdefault("colorDepth", 24)
    screen.setdefault("pixelDepth", 24)
    fixed["screen"] = screen

    webrtc = dict(fixed.get("webrtc") or {})
    webrtc["block_leak"] = True
    webrtc["policy"] = "disable_non_proxied_udp"
    if webrtc.get("mode") in (None, "", "real"):
        webrtc["mode"] = "proxy_ip" if (proxy_geo and proxy_geo.get("ip")) else "altered"
    if proxy_geo and proxy_geo.get("ip"):
        webrtc["publicIp"] = str(proxy_geo["ip"])
        webrtc["mode"] = "proxy_ip"
    if not webrtc.get("localIp"):
        webrtc["localIp"] = _synth_local_ip(random.Random(int(fixed.get("fingerprintSeed") or 4242) + 29))
    fixed["webrtc"] = webrtc

    if proxy_geo:
        cc = str(proxy_geo.get("country_code") or proxy_geo.get("country") or "").upper()
        if cc in _COUNTRY_GEO_DEFAULTS:
            tz, locale, langs, lat, lon = _COUNTRY_GEO_DEFAULTS[cc]
            fixed["timezone"] = proxy_geo.get("timezone") or tz
            fixed.setdefault("locale", locale)
            fixed.setdefault("languages", langs)
            fixed["geolocation"] = {
                "mode": "auto",
                "latitude": float(proxy_geo.get("latitude") if proxy_geo.get("latitude") is not None else lat),
                "longitude": float(proxy_geo.get("longitude") if proxy_geo.get("longitude") is not None else lon),
                "accuracy": 35.0,
            }
        elif proxy_geo.get("timezone"):
            fixed["timezone"] = str(proxy_geo["timezone"])

    fixed.setdefault("clientRectsMode", "noise")
    fixed.setdefault("clientRectsNoiseSeed", 204817)
    fixed.setdefault("canvasMode", "noise")
    fixed.setdefault("audioMode", "noise")
    fixed.setdefault("fonts", list(_OS_FONTS[os_type]))
    if not fixed.get("mediaDevices"):
        fixed["mediaDevices"] = _synth_media_devices(random.Random(int(fixed.get("fingerprintSeed") or 4242)), os_type)
    return fixed


def build_proxy_geo_dict(proxy: Optional[Any]) -> Optional[Dict[str, Any]]:
    """Build normalized proxy_geo dictionary from a SQLAlchemy Proxy object (or None)."""
    if not proxy:
        return None
    geo: Dict[str, Any] = {}
    if getattr(proxy, "last_checked_ip", None):
        geo["ip"] = str(proxy.last_checked_ip)
    if getattr(proxy, "country_code", None):
        geo["country_code"] = str(proxy.country_code).upper()
    if getattr(proxy, "timezone", None):
        geo["timezone"] = str(proxy.timezone)
    return geo or None


def upgrade_fingerprint_preserve_identity(
    fp: Optional[Dict[str, Any]],
    account_id: int = 0,
    engine: str = "PATCHRIGHT",
    proxy_geo: Optional[Dict[str, Any]] = None,
    sync_browser_version: bool = True,
) -> Tuple[Dict[str, Any], bool]:
    """
    Upgrade a legacy or partial fingerprint dict in-place safely WITHOUT altering core
    hardware identity (canvasNoiseSeed, audioNoiseSeed, webgl.renderer, screen, CPU,
    debug_port, os) so existing TikTok sessions/cookies stay intact, while:
    - Keeping Chromium UA & Sec-CH-UA aligned with the real Patchright binary version
    - Clamping deviceMemory to Chromium spec [4, 8]
    - Ensuring stable deterministic localIp & Proxy geo/WebRTC sync.
    Idempotent: calling twice produces changed=False on second call.
    """
    raw = dict(fp or {})
    if not raw:
        generated = generate_hardware_fingerprint(
            account_id=account_id,
            os_type="windows",
            engine=engine,
            proxy_geo=proxy_geo,
        )
        return generated, True

    before_serialized = json.dumps(raw, sort_keys=True, ensure_ascii=False)
    upgraded = copy.deepcopy(raw)

    os_type = str(upgraded.get("os") or "windows").lower()
    if os_type not in ("windows", "macos", "linux"):
        os_type = "windows"
    upgraded["os"] = os_type
    upgraded["platform"] = {"windows": "Win32", "macos": "MacIntel", "linux": "Linux x86_64"}[os_type]

    norm_engine = "CAMOUFOX_CPP" if str(engine or "").upper() == "CAMOUFOX_CPP" else "PATCHRIGHT"
    upgraded["engine"] = norm_engine

    # Deterministic per-account seed preserving identity across restarts
    seed_val = int(upgraded.get("fingerprintSeed") or (100_000 + max(1, account_id) * 7919))
    upgraded["fingerprintSeed"] = seed_val
    rng = random.Random(seed_val)

    # Preserve debug_port if already assigned
    if not upgraded.get("debug_port"):
        upgraded["debug_port"] = 9222 + (account_id if account_id > 0 else rng.randint(100, 900))

    # Preserve existing core GPU/Screen/CPU/Canvas/Audio, only filling gaps
    if not upgraded.get("screen"):
        scr = rng.choice(POPULAR_SCREENS)
        upgraded["screen"] = {
            "width": scr["width"],
            "height": scr["height"],
            "availWidth": scr["width"],
            "availHeight": max(600, scr["height"] - 40),
            "colorDepth": 24,
            "pixelDepth": 24,
            "devicePixelRatio": 1.0,
        }
    else:
        scr = dict(upgraded["screen"])
        sw = max(800, int(scr.get("width") or 1920))
        sh = max(600, int(scr.get("height") or 1080))
        scr["width"] = sw
        scr["height"] = sh
        scr.setdefault("availWidth", sw)
        scr.setdefault("availHeight", max(600, sh - 40))
        scr.setdefault("colorDepth", 24)
        scr.setdefault("pixelDepth", 24)
        scr.setdefault("devicePixelRatio", 1.0)
        upgraded["screen"] = scr

    if not upgraded.get("webgl"):
        pool = WEBGL_RENDERERS if os_type == "windows" else (_MAC_GPUS if os_type == "macos" else _LINUX_GPUS)
        picked = rng.choice(pool)
        upgraded["webgl"] = dict(picked)
    webgl = dict(upgraded["webgl"])
    webgl.setdefault("mode", "noise")
    webgl.setdefault("noiseSeed", (seed_val * 31 + 7) % 2_147_483_647)
    upgraded["webgl"] = webgl

    if not upgraded.get("hardwareConcurrency"):
        upgraded["hardwareConcurrency"] = rng.choice([8, 12, 16, 20])

    # Clamp deviceMemory to Chromium real cap [4, 8] (16/32 is impossible in Chromium)
    cur_mem = upgraded.get("deviceMemory")
    if cur_mem not in _VALID_DEVICE_MEMORY:
        upgraded["deviceMemory"] = 8 if (isinstance(cur_mem, (int, float)) and cur_mem >= 8) else random.Random(seed_val + 2).choice([4, 8, 8])

    upgraded.setdefault("maxTouchPoints", 0)
    upgraded.setdefault("canvasMode", "noise")
    if upgraded.get("canvasNoiseSeed") is None:
        upgraded["canvasNoiseSeed"] = round(random.Random(seed_val + 3).uniform(0.0001, 0.0099), 6)
    upgraded.setdefault("audioMode", "noise")
    audio_seed = upgraded.get("audioNoiseSeed") or upgraded.get("audioNoise")
    if audio_seed is None:
        audio_seed = round(random.Random(seed_val + 5).uniform(0.0001, 0.0099), 6)
    upgraded["audioNoiseSeed"] = audio_seed
    upgraded["audioNoise"] = audio_seed

    upgraded.setdefault("clientRectsMode", "noise")
    upgraded.setdefault("clientRectsNoiseSeed", (seed_val * 43 + 23) % 2_147_483_647)
    upgraded.setdefault("fonts", list(_OS_FONTS[os_type]))
    if not upgraded.get("macAddress"):
        upgraded["macAddress"] = _synth_mac(random.Random(seed_val + 7))
    if not upgraded.get("mediaDevices"):
        upgraded["mediaDevices"] = _synth_media_devices(random.Random(seed_val + 11), os_type)

    # Align User-Agent & Sec-CH-UA with actual installed Chromium binary version
    cur_ua = str(upgraded.get("userAgent") or "")
    is_fx_engine = norm_engine == "CAMOUFOX_CPP"
    det_major, det_full = detect_installed_chromium_version()
    cur_major = _extract_chrome_major(cur_ua) if ("Chrome/" in cur_ua) else ""
    cur_sec = upgraded.get("secChUa") if isinstance(upgraded.get("secChUa"), dict) else {}

    need_new_ua = (
        not cur_ua
        or (is_fx_engine and "Firefox/" not in cur_ua)
        or (not is_fx_engine and "Chrome/" not in cur_ua)
        or (os_type == "windows" and "Windows" not in cur_ua)
        or (os_type == "macos" and "Macintosh" not in cur_ua)
        or (os_type == "linux" and "Linux" not in cur_ua)
        or (not is_fx_engine and sync_browser_version and cur_major != det_major)
    )
    if need_new_ua:
        if is_fx_engine:
            if os_type == "macos":
                upgraded["userAgent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:135.0) Gecko/20100101 Firefox/135.0"
            elif os_type == "linux":
                upgraded["userAgent"] = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
            else:
                upgraded["userAgent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0"
            upgraded["secChUa"] = {}
        else:
            upgraded["userAgent"] = _build_chrome_ua(det_major, os_type)
            upgraded["secChUa"] = _build_sec_ch_ua(det_major, os_type, full_version=det_full)
    elif not is_fx_engine and (
        not cur_sec
        or str(cur_sec.get("fullVersion") or "").endswith(".0.0.0")
        or not cur_sec.get("greaseBrand")
    ):
        upgraded["secChUa"] = _build_sec_ch_ua(cur_major or det_major, os_type, full_version=det_full if (cur_major == det_major) else None)

    # Proxy geo + WebRTC synchronization with subtle deterministic geo micro-offset per account
    cc = str((proxy_geo or {}).get("country_code") or (proxy_geo or {}).get("country") or "VN").upper()
    tz, loc, langs, lat, lon = _COUNTRY_GEO_DEFAULTS.get(cc, _COUNTRY_GEO_DEFAULTS["VN"])
    if proxy_geo and proxy_geo.get("timezone"):
        tz = str(proxy_geo["timezone"])
    if proxy_geo:
        upgraded["timezone"] = tz
    else:
        upgraded.setdefault("timezone", tz)
    upgraded.setdefault("locale", loc)
    upgraded.setdefault("languages", langs)

    if not upgraded.get("geolocation") or (proxy_geo and proxy_geo.get("country_code")):
        geo_rng = random.Random(seed_val + 17)
        base_lat = float((proxy_geo or {}).get("latitude") if (proxy_geo and proxy_geo.get("latitude") is not None) else lat)
        base_lon = float((proxy_geo or {}).get("longitude") if (proxy_geo and proxy_geo.get("longitude") is not None) else lon)
        lat_off = round((geo_rng.random() - 0.5) * 0.04, 4)
        lon_off = round((geo_rng.random() - 0.5) * 0.04, 4)
        upgraded["geolocation"] = {
            "mode": "auto",
            "latitude": round(base_lat + lat_off, 4),
            "longitude": round(base_lon + lon_off, 4),
            "accuracy": float(geo_rng.randint(15, 55)),
        }

    webrtc = dict(upgraded.get("webrtc") or {})
    webrtc["block_leak"] = True
    webrtc["policy"] = "disable_non_proxied_udp"
    if not webrtc.get("localIp"):
        webrtc["localIp"] = _synth_local_ip(random.Random(seed_val + 29))
    if proxy_geo and proxy_geo.get("ip"):
        webrtc["publicIp"] = str(proxy_geo["ip"])
        webrtc["mode"] = "proxy_ip"
    else:
        webrtc.setdefault("mode", "altered")
    upgraded["webrtc"] = webrtc

    # Validate coherence and auto-fix any OS/GPU/Timezone/Memory contradictions
    val = validate_hardware_fingerprint(
        upgraded,
        has_proxy=bool(proxy_geo),
        proxy_timezone=(proxy_geo or {}).get("timezone"),
    )
    if val["risk_score"] > 0:
        upgraded = auto_fix_hardware_fingerprint(upgraded, proxy_geo=proxy_geo)

    after_serialized = json.dumps(upgraded, sort_keys=True, ensure_ascii=False)
    return upgraded, (after_serialized != before_serialized)
