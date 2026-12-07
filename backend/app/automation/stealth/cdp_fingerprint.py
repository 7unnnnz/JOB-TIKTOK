"""
CDP Native Hardware Fingerprint Injection Shield (Hardened Engine v2).
Injects deterministic multi-layer hardware & browser identity parameters into Chromium before page scripts run:
- Zero global flag exposure (no __jobTiktokShieldActive or __adNoised on public objects)
- Global Function.prototype.toString WeakMap Native Masking + Strict Prototype getters (receiver check, non-constructible)
- Navigator & Hardware (preserves real false webdriver from Patchright, clamps deviceMemory <= 8)
- Canvas 2D Context-Aware Offscreen Clone Noise (never touches WebGL or uninitialized canvases)
- WebGL & WebGL2 Vendor/Renderer + Uint8-safe opaque readPixels noise
- AudioContext Frequency Micro-Noise (deduplicated via closure WeakSet)
- ClientRects Sub-pixel Deterministic Jitter (skips 0x0 hidden elements)
- MediaDevices Privacy-Aligned Enumeration Spoofing
- Screen & Viewport Alignment
- Hardened WebRTC RTCPeerConnection/webkitRTCPeerConnection ICE/SDP Leak Shield
"""

from __future__ import annotations

import json
from typing import Any, Dict


def build_cdp_user_agent_metadata(fp: Dict[str, Any]) -> Dict[str, Any]:
    """Build payload for CDP Network.setUserAgentOverride including real Client Hints (sec-ch-ua*)."""
    ua = str(fp.get("userAgent") or "")
    langs = fp.get("languages") or [fp.get("locale") or "vi-VN"]
    accept_lang = ",".join(str(x) for x in langs if x)
    payload: Dict[str, Any] = {
        "userAgent": ua,
        "acceptLanguage": accept_lang,
        "platform": str(fp.get("platform") or "Win32"),
    }
    sec_ch = fp.get("secChUa") or {}
    brands = sec_ch.get("brands") if isinstance(sec_ch, dict) else None
    if brands:
        full_ver = str(sec_ch.get("fullVersion") or "156.0.8078.4")
        grease_ver = str(sec_ch.get("greaseVersion") or "99")
        grease_full = f"{grease_ver}.0.0.0"
        payload["userAgentMetadata"] = {
            "brands": brands,
            "fullVersionList": [
                {
                    "brand": b["brand"],
                    "version": full_ver if b.get("brand") in ("Chromium", "Google Chrome") else grease_full,
                }
                for b in brands
            ],
            "platform": str(sec_ch.get("platform") or "Windows"),
            "platformVersion": str(sec_ch.get("platformVersion") or "15.0.0"),
            "architecture": str(sec_ch.get("architecture") or "x86"),
            "model": "",
            "mobile": bool(sec_ch.get("mobile", False)),
            "bitness": str(sec_ch.get("bitness") or "64"),
            "wow64": False,
        }
    return payload


def build_cdp_fingerprint_script(fp: Dict[str, Any]) -> str:
    """
    Generate standalone pre-page JavaScript stealth shield tailored to the account's fingerprint.
    Runs via context.add_init_script without leaving detectable custom properties on window.
    """
    fp_json = json.dumps(fp or {}, ensure_ascii=True, allow_nan=False)

    return f"""(function() {{
    'use strict';
    const fp = {fp_json};
    if (!fp) return;

    // Closure-only native registry & dedupe WeakSets (zero custom window/buffer properties)
    const nativeToString = Function.prototype.toString;
    const nativeRegistry = new WeakMap();
    const noisedBuffers = new WeakSet();
    const canvasContextTypes = new WeakMap();

    function makeNative(targetFn, name) {{
        try {{
            if (name) Object.defineProperty(targetFn, 'name', {{ value: name, configurable: true }});
            nativeRegistry.set(targetFn, `function ${{name || targetFn.name || ''}}() {{ [native code] }}`);
        }} catch (_e) {{}}
        return targetFn;
    }}
    Function.prototype.toString = makeNative(function toString() {{
        if (nativeRegistry.has(this)) return nativeRegistry.get(this);
        return nativeToString.call(this);
    }}, 'toString');

    // Non-constructible prototype getter with WebIDL receiver validation (Illegal invocation on wrong `this`)
    const defineProtoGetter = (proto, prop, val, ctor) => {{
        try {{
            const holder = {{
                get [prop]() {{
                    if (ctor && !(this instanceof ctor)) {{
                        throw new TypeError('Illegal invocation');
                    }}
                    return val;
                }}
            }};
            const getter = Object.getOwnPropertyDescriptor(holder, prop).get;
            makeNative(getter, `get ${{prop}}`);
            Object.defineProperty(proto, prop, {{ get: getter, configurable: true, enumerable: true }});
        }} catch (_e) {{}}
    }};

    const seedToInt = (s, fallback) => {{
        if (typeof s === 'number' && !Number.isNaN(s)) {{
            if (s > 0 && s < 1) return Math.floor(s * 10000000) || fallback;
            return (Math.floor(s) >>> 0) || fallback;
        }}
        return fallback;
    }};
    const makeRng = (seed) => {{
        let a = (seed >>> 0) || 1;
        return () => {{
            a |= 0; a = (a + 0x6D2B79F5) | 0;
            let t = Math.imul(a ^ (a >>> 15), 1 | a);
            t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        }};
    }};

    // 1. NAVIGATOR & HARDWARE (Prototype-level with strict receiver check; keep Chrome-native webdriver=false)
    if (navigator.webdriver !== false) {{
        defineProtoGetter(Navigator.prototype, 'webdriver', false, Navigator);
    }}
    if (fp.platform) defineProtoGetter(Navigator.prototype, 'platform', fp.platform, Navigator);
    if (fp.hardwareConcurrency) defineProtoGetter(Navigator.prototype, 'hardwareConcurrency', fp.hardwareConcurrency, Navigator);
    if (fp.deviceMemory) {{
        const safeMem = Math.min(8, Number(fp.deviceMemory) || 8);
        defineProtoGetter(Navigator.prototype, 'deviceMemory', safeMem, Navigator);
    }}
    if (typeof fp.maxTouchPoints === 'number') defineProtoGetter(Navigator.prototype, 'maxTouchPoints', fp.maxTouchPoints, Navigator);
    if (Array.isArray(fp.languages) && fp.languages.length > 0) {{
        defineProtoGetter(Navigator.prototype, 'language', fp.languages[0], Navigator);
        defineProtoGetter(Navigator.prototype, 'languages', Object.freeze([...fp.languages]), Navigator);
    }}

    // 2. WEBGL & WEBGL2 (UNMASKED_VENDOR_WEBGL / UNMASKED_RENDERER_WEBGL + safe opaque Uint8 readPixels noise)
    try {{
        const wg = fp.webgl || {{}};
        const unmaskedVendor = wg.vendor || 'Google Inc. (NVIDIA)';
        const unmaskedRenderer = wg.renderer || 'ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)';
        const webglSeed = seedToInt(wg.noiseSeed, 918273);
        const webglMode = wg.mode || 'noise';

        function patchWebGL(proto) {{
            if (!proto || !proto.getParameter) return;
            const originalGetParameter = proto.getParameter;
            proto.getParameter = makeNative(function getParameter(param) {{
                // UNMASKED_VENDOR_WEBGL (0x9245) & UNMASKED_RENDERER_WEBGL (0x9246)
                if (param === 0x9245) return unmaskedVendor;
                if (param === 0x9246) return unmaskedRenderer;
                return originalGetParameter.apply(this, arguments);
            }}, 'getParameter');

            if (webglMode === 'noise' && proto.readPixels) {{
                const origReadPixels = proto.readPixels;
                proto.readPixels = makeNative(function readPixels() {{
                    const out = origReadPixels.apply(this, arguments);
                    const pixels = arguments[6];
                    // Only perturb Uint8Array / Uint8ClampedArray non-transparent RGB channels
                    if (pixels && (pixels instanceof Uint8Array || pixels instanceof Uint8ClampedArray) && pixels.length >= 16) {{
                        const rng = makeRng(webglSeed ^ pixels.length);
                        const pxCount = Math.floor(pixels.length / 4);
                        for (let i = 0; i < Math.min(8, pxCount); i++) {{
                            const base = Math.floor(rng() * pxCount) * 4;
                            if (pixels[base + 3] > 0) {{
                                const ch = Math.floor(rng() * 3);
                                const delta = rng() > 0.5 ? 1 : -1;
                                pixels[base + ch] = Math.max(0, Math.min(255, pixels[base + ch] + delta));
                            }}
                        }}
                    }}
                    return out;
                }}, 'readPixels');
            }}
        }}
        if (window.WebGLRenderingContext) patchWebGL(WebGLRenderingContext.prototype);
        if (window.WebGL2RenderingContext) patchWebGL(WebGL2RenderingContext.prototype);
    }} catch (_e) {{}}

    // 3. CANVAS 2D CONTEXT-AWARE DETERMINISTIC OFFSCREEN CLONE NOISE
    try {{
        const canvasMode = fp.canvasMode || 'noise';
        const canvasSeedInt = seedToInt(fp.canvasNoiseSeed, 42042);

        if (canvasMode === 'noise' && window.HTMLCanvasElement && window.CanvasRenderingContext2D) {{
            const origGetContext = HTMLCanvasElement.prototype.getContext;
            const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
            const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
            const origToBlob = HTMLCanvasElement.prototype.toBlob;

            HTMLCanvasElement.prototype.getContext = makeNative(function getContext(type) {{
                const ctx = origGetContext.apply(this, arguments);
                if (ctx && !canvasContextTypes.has(this)) {{
                    canvasContextTypes.set(this, String(type || '').toLowerCase());
                }}
                return ctx;
            }}, 'getContext');

            const noisePixelArray = (data, w, h) => {{
                const rng = makeRng(canvasSeedInt ^ ((w || 1) * 31 + (h || 1)));
                const totalPixels = Math.floor(data.length / 4);
                const picks = Math.min(18, totalPixels);
                for (let i = 0; i < picks; i++) {{
                    const pIdx = Math.floor(rng() * totalPixels) * 4;
                    const delta = rng() > 0.5 ? 1 : -1;
                    data[pIdx] = Math.max(0, Math.min(255, data[pIdx] + delta));
                }}
            }};

            CanvasRenderingContext2D.prototype.getImageData = makeNative(function getImageData(sx, sy, sw, sh) {{
                const imageData = origGetImageData.apply(this, arguments);
                if (imageData && imageData.data && imageData.data.length > 0) {{
                    noisePixelArray(imageData.data, sw, sh);
                }}
                return imageData;
            }}, 'getImageData');

            const makeNoisedClone = (srcCanvas) => {{
                if (!srcCanvas || !srcCanvas.width || !srcCanvas.height) return null;
                const clone = document.createElement('canvas');
                clone.width = srcCanvas.width;
                clone.height = srcCanvas.height;
                const cctx = origGetContext.call(clone, '2d');
                if (!cctx) return null;
                cctx.drawImage(srcCanvas, 0, 0);
                const rw = Math.min(clone.width, 128);
                const rh = Math.min(clone.height, 128);
                const img = origGetImageData.call(cctx, 0, 0, rw, rh);
                noisePixelArray(img.data, clone.width, clone.height);
                cctx.putImageData(img, 0, 0);
                return clone;
            }};

            HTMLCanvasElement.prototype.toDataURL = makeNative(function toDataURL() {{
                try {{
                    if (canvasContextTypes.get(this) === '2d') {{
                        const clone = makeNoisedClone(this);
                        if (clone) return origToDataURL.apply(clone, arguments);
                    }}
                }} catch (_e) {{}}
                return origToDataURL.apply(this, arguments);
            }}, 'toDataURL');

            HTMLCanvasElement.prototype.toBlob = makeNative(function toBlob() {{
                try {{
                    if (canvasContextTypes.get(this) === '2d') {{
                        const clone = makeNoisedClone(this);
                        if (clone) return origToBlob.apply(clone, arguments);
                    }}
                }} catch (_e) {{}}
                return origToBlob.apply(this, arguments);
            }}, 'toBlob');
        }}
    }} catch (_e) {{}}

    // 4. AUDIOCONTEXT FREQUENCY DETERMINISTIC MICRO-NOISE (WeakSet deduplicated)
    try {{
        const audioMode = fp.audioMode || 'noise';
        const audioSeedInt = seedToInt(fp.audioNoiseSeed, 15015);
        if (audioMode === 'noise') {{
            if (window.AudioBuffer) {{
                const origGetChannelData = AudioBuffer.prototype.getChannelData;
                AudioBuffer.prototype.getChannelData = makeNative(function getChannelData(ch) {{
                    const data = origGetChannelData.apply(this, arguments);
                    try {{
                        if (data && data.length > 0 && !noisedBuffers.has(data)) {{
                            const rng = makeRng(audioSeedInt ^ ((ch || 0) + 1));
                            const step = Math.max(1, Math.floor(data.length / 64));
                            for (let i = 0; i < data.length; i += step) {{
                                data[i] += (rng() - 0.5) * 1e-6;
                            }}
                            noisedBuffers.add(data);
                        }}
                    }} catch (_e) {{}}
                    return data;
                }}, 'getChannelData');
            }}
            if (window.AnalyserNode && AnalyserNode.prototype.getFloatFrequencyData) {{
                const origGetFloatFreq = AnalyserNode.prototype.getFloatFrequencyData;
                AnalyserNode.prototype.getFloatFrequencyData = makeNative(function getFloatFrequencyData(arr) {{
                    origGetFloatFreq.apply(this, arguments);
                    if (arr && arr.length > 0) {{
                        const rng = makeRng(audioSeedInt ^ arr.length);
                        for (let i = 0; i < Math.min(arr.length, 64); i += 4) {{
                            arr[i] += (rng() - 0.5) * 0.0005;
                        }}
                    }}
                }}, 'getFloatFrequencyData');
            }}
        }}
    }} catch (_e) {{}}

    // 5. CLIENT RECTS SUB-PIXEL DETERMINISTIC JITTER (skips 0x0 invisible elements)
    try {{
        if ((fp.clientRectsMode || 'noise') === 'noise') {{
            const rectSeed = seedToInt(fp.clientRectsNoiseSeed, 204817);
            const jitter = ((rectSeed % 97) + 1) * 1e-5;
            const origGetRect = Element.prototype.getBoundingClientRect;
            Element.prototype.getBoundingClientRect = makeNative(function getBoundingClientRect() {{
                const r = origGetRect.call(this);
                if (r.width === 0 && r.height === 0) return r;
                return new DOMRect(r.x + jitter, r.y + jitter, r.width + jitter, r.height + jitter);
            }}, 'getBoundingClientRect');
        }}
    }} catch (_e) {{}}

    // 6. MEDIA DEVICES SPOOFING (privacy-aligned: empty labels until permission granted)
    try {{
        if (navigator.mediaDevices && Array.isArray(fp.mediaDevices) && fp.mediaDevices.length > 0) {{
            navigator.mediaDevices.enumerateDevices = makeNative(async function enumerateDevices() {{
                return fp.mediaDevices.map((d) => ({{
                    deviceId: d.deviceId,
                    kind: d.kind,
                    label: '',
                    groupId: d.groupId,
                    toJSON() {{ return {{ deviceId: this.deviceId, kind: this.kind, label: this.label, groupId: this.groupId }}; }},
                }}));
            }}, 'enumerateDevices');
        }}
    }} catch (_e) {{}}

    // 7. SCREEN & VIEWPORT HARMONIZATION
    // Keep Chromium's native Screen & window.devicePixelRatio intact so JS screen.width/height,
    // CSS @media (device-width / resolution), and window.outerWidth/outerHeight stay 100% coherent
    // (spoofing Screen.prototype in JS without OS-level metrics triggers Iphey/CreepJS "pineapple" mismatch).

    // 8. PERMISSIONS & HARDENED WEBRTC LEAK SHIELD
    try {{
        if (navigator.permissions && navigator.permissions.query) {{
            const origQuery = navigator.permissions.query;
            navigator.permissions.query = makeNative(function query(parameters) {{
                if (parameters && parameters.name === 'notifications') {{
                    return origQuery.apply(this, arguments).catch(() => {{
                        const perm = (window.Notification && Notification.permission) || 'default';
                        const mapped = perm === 'default' ? 'prompt' : perm;
                        return {{ state: mapped, onchange: null }};
                    }});
                }}
                return origQuery.apply(this, arguments);
            }}, 'query');
        }}

        const rtc = fp.webrtc || {{}};
        const rtcMode = rtc.mode || (rtc.block_leak !== false ? 'altered' : 'real');
        if (rtcMode === 'disabled') {{
            Object.defineProperty(window, 'RTCPeerConnection', {{ value: undefined, configurable: true }});
            Object.defineProperty(window, 'webkitRTCPeerConnection', {{ value: undefined, configurable: true }});
        }} else if ((rtcMode === 'altered' || rtcMode === 'proxy_ip') && window.RTCPeerConnection) {{
            const OrigRTC = window.RTCPeerConnection;
            const safeLocalIp = String(rtc.localIp || '192.168.1.42');
            const safePublicIp = String(rtc.publicIp || '');
            const privateIpRe = /(10\\.\\d+\\.\\d+\\.\\d+|192\\.168\\.\\d+\\.\\d+|172\\.(1[6-9]|2\\d|3[01])\\.\\d+\\.\\d+)/g;
            const srflxCandRe = /(candidate:\\S+\\s+\\d+\\s+\\S+\\s+\\d+\\s+)(\\S+)(\\s+\\d+\\s+typ\\s+srflx)/g;
            const connLineRe = /^(c=IN IP4 )(\\S+)/gm;

            const scrubSdp = (sdp) => {{
                if (!sdp) return sdp;
                let out = String(sdp).replace(privateIpRe, () => safeLocalIp);
                if (safePublicIp) {{
                    out = out.replace(srflxCandRe, (_m, p1, _ip, p3) => p1 + safePublicIp + p3);
                    out = out.replace(connLineRe, (_m, p1, ip) => (ip === '0.0.0.0' ? p1 + ip : p1 + safePublicIp));
                }}
                return out;
            }};

            const shouldDropCandidate = (candStr) => {{
                if (!candStr) return false;
                return /192\\.168\\.|10\\.|172\\.(1[6-9]|2\\d|3[01])\\.|\\.local/i.test(candStr);
            }};

            const wrapDescGetter = (pc, propName) => {{
                const desc = Object.getOwnPropertyDescriptor(OrigRTC.prototype, propName);
                if (desc && desc.get) {{
                    Object.defineProperty(pc, propName, {{
                        configurable: true,
                        get() {{
                            const d = desc.get.call(pc);
                            return d ? {{ type: d.type, sdp: scrubSdp(d.sdp) }} : d;
                        }},
                    }});
                }}
            }};

            const WrappedRTC = makeNative(function RTCPeerConnection(config) {{
                const pc = new OrigRTC(config);
                const origAdd = pc.addEventListener.bind(pc);
                pc.addEventListener = makeNative(function addEventListener(type, listener, opts) {{
                    if (type === 'icecandidate' && typeof listener === 'function') {{
                        return origAdd(type, (ev) => {{
                            if (ev && ev.candidate && shouldDropCandidate(ev.candidate.candidate)) return;
                            listener(ev);
                        }}, opts);
                    }}
                    return origAdd(type, listener, opts);
                }}, 'addEventListener');

                const onIceDesc = Object.getOwnPropertyDescriptor(OrigRTC.prototype, 'onicecandidate');
                if (onIceDesc && onIceDesc.set) {{
                    let userHandler = null;
                    Object.defineProperty(pc, 'onicecandidate', {{
                        configurable: true,
                        get() {{ return userHandler; }},
                        set(fn) {{
                            userHandler = fn;
                            if (typeof fn === 'function') {{
                                onIceDesc.set.call(pc, (ev) => {{
                                    if (ev && ev.candidate && shouldDropCandidate(ev.candidate.candidate)) return;
                                    fn.call(pc, ev);
                                }});
                            }} else {{
                                onIceDesc.set.call(pc, fn);
                            }}
                        }},
                    }});
                }}

                wrapDescGetter(pc, 'localDescription');
                wrapDescGetter(pc, 'currentLocalDescription');
                wrapDescGetter(pc, 'pendingLocalDescription');
                return pc;
            }}, 'RTCPeerConnection');
            WrappedRTC.prototype = OrigRTC.prototype;
            window.RTCPeerConnection = WrappedRTC;
            if (window.webkitRTCPeerConnection) {{
                window.webkitRTCPeerConnection = WrappedRTC;
            }}
        }}
    }} catch (_e) {{}}
}})();
"""
