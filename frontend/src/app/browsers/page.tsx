"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Fingerprint,
  Play,
  RefreshCw,
  Trash2,
  LayoutGrid,
  Save,
  ShieldCheck,
  AlertTriangle,
  Sparkles,
  Wrench,
  Globe2,
  Cpu,
  Monitor,
  Layers,
  Send,
  RotateCw,
  X,
  Eye,
  CheckCircle2,
  Code2,
  Square,
  FolderArchive,
  Pencil,
  Search,
} from "lucide-react";
import {
  AntidetectQuickPresets,
  AntidetectSavedProfile,
  AntidetectSessionSummary,
  autofixAntidetectFingerprint,
  closeAllAntidetectSessions,
  closeAntidetectSession,
  deleteSavedAntidetectProfile,
  fetchAntidetectPresets,
  fetchAntidetectProfiles,
  fetchAntidetectSessions,
  fetchSyncStatus,
  launchAntidetectBrowser,
  launchSavedAntidetectProfile,
  previewAntidetectFingerprint,
  saveAntidetectSessionAsProfile,
  startWindowSync,
  stopWindowSync,
  syncBroadcastReload,
  syncBroadcastUrl,
  tileAntidetectSessions,
  updateSavedAntidetectProfile,
  validateAntidetectFingerprint,
} from "@/lib/api";
import { usePolling } from "@/hooks/usePolling";

const RESTRICTED_INPUT_REGEX =
  /(sessionid\s*=|sid_tt\s*=|-----BEGIN\s+(?:RSA\s+)?PRIVATE\s+KEY-----|sk-[a-zA-Z0-9]{20,}|(?:\b\d[ -]*?){13,19}\b)/i;

function formatUptime(sec: number): string {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}h ${m}m ${rem}s`;
  if (m > 0) return `${m}m ${rem}s`;
  return `${rem}s`;
}

function formatTimestamp(ts: number): string {
  if (!ts) return "—";
  try {
    return new Date(ts * 1000).toLocaleString("vi-VN", {
      hour: "2-digit",
      minute: "2-digit",
      day: "2-digit",
      month: "2-digit",
    });
  } catch {
    return "—";
  }
}

export default function AntidetectBrowsersPage() {
  // Data state
  const [sessions, setSessions] = useState<AntidetectSessionSummary[]>([]);
  const [savedProfiles, setSavedProfiles] = useState<AntidetectSavedProfile[]>([]);
  const [profileSearch, setProfileSearch] = useState("");
  const [reopeningProfileId, setReopeningProfileId] = useState<string | null>(null);
  const [deletingProfileId, setDeletingProfileId] = useState<string | null>(null);
  const [editProfileModal, setEditProfileModal] = useState<AntidetectSavedProfile | null>(null);
  const [editProfileName, setEditProfileName] = useState("");
  const [editProfileProxyId, setEditProfileProxyId] = useState<number | null>(null);
  const [editProfileUrl, setEditProfileUrl] = useState("");
  const [editProfileNotes, setEditProfileNotes] = useState("");
  const [savingEditProfile, setSavingEditProfile] = useState(false);

  const [presets, setPresets] = useState<AntidetectQuickPresets>({
    url_presets: [],
    proxies: [],
  });
  const [loadingInit, setLoadingInit] = useState(true);

  // Toast / Status banner (A11Y polite live region)
  const [banner, setBanner] = useState<{
    type: "success" | "error" | "info";
    text: string;
  } | null>(null);

  // Launcher form state (default isDisposable=false so profiles are saved permanently & reusable)
  const [customName, setCustomName] = useState("");
  const [engine, setEngine] = useState<"PATCHRIGHT" | "CAMOUFOX_CPP">("PATCHRIGHT");
  const [osType, setOsType] = useState<"windows" | "macos" | "linux">("windows");
  const [proxyId, setProxyId] = useState<number | null>(null);
  const [initialUrl, setInitialUrl] = useState("https://browserleaks.com/webgl");
  const [isDisposable, setIsDisposable] = useState(false);
  const [autoTile, setAutoTile] = useState(true);
  const [autoMatchProxyGeo, setAutoMatchProxyGeo] = useState(true);
  const [usePreviewFpOnLaunch, setUsePreviewFpOnLaunch] = useState(true);
  const [batchCount, setBatchCount] = useState<number>(1);
  const [launching, setLaunching] = useState(false);

  // Fingerprint Preview & Validator state
  const [fpPreview, setFpPreview] = useState<Record<string, any> | null>(null);
  const [fpValidation, setFpValidation] = useState<{
    risk_score: number;
    status: string;
    issues: string[];
  } | null>(null);
  const [fpBusy, setFpBusy] = useState(false);
  const [showRawJsonEditor, setShowRawJsonEditor] = useState(false);
  const [rawFpJson, setRawFpJson] = useState("");

  // Save as TikTok Account modal
  const [saveModalSession, setSaveModalSession] = useState<AntidetectSessionSummary | null>(null);
  const [saveProfileName, setSaveProfileName] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);

  // Inspect active session modal
  const [inspectSession, setInspectSession] = useState<AntidetectSessionSummary | null>(null);

  // Action busy flags
  const [closingId, setClosingId] = useState<string | null>(null);
  const [closingAll, setClosingAll] = useState(false);
  const [tilingMonitor, setTilingMonitor] = useState<"primary" | "secondary" | null>(null);

  // Multi-Window Synchronizer state
  const [syncActive, setSyncActive] = useState(false);
  const [syncMasterId, setSyncMasterId] = useState("");
  const [syncSlaveIds, setSyncSlaveIds] = useState<string[]>([]);
  const [syncMode, setSyncMode] = useState<"cdp_dom" | "win32_os">("cdp_dom");
  const [delayMinMs, setDelayMinMs] = useState(15);
  const [delayMaxMs, setDelayMaxMs] = useState(80);
  const [syncClick, setSyncClick] = useState(true);
  const [syncScroll, setSyncScroll] = useState(true);
  const [syncKeyboard, setSyncKeyboard] = useState(true);
  const [syncNavigation, setSyncNavigation] = useState(true);
  const [broadcastUrlInput, setBroadcastUrlInput] = useState("https://www.tiktok.com");
  const [syncBusy, setSyncBusy] = useState(false);

  const showMessage = useCallback((type: "success" | "error" | "info", text: string) => {
    setBanner({ type, text });
  }, []);

  const refreshLiveState = useCallback(async (signal?: AbortSignal) => {
    const [sessRes, syncRes, profRes] = await Promise.all([
      fetchAntidetectSessions(signal),
      fetchSyncStatus(signal).catch(() => null),
      fetchAntidetectProfiles(signal).catch(() => null),
    ]);
    if (sessRes && Array.isArray(sessRes.sessions)) {
      setSessions(sessRes.sessions);
    }
    if (profRes && Array.isArray(profRes.profiles)) {
      setSavedProfiles(profRes.profiles);
    }
    if (syncRes) {
      setSyncActive(Boolean(syncRes.active));
      if (syncRes.active && syncRes.config) {
        setSyncMasterId(syncRes.config.master_id || "");
        setSyncSlaveIds(Array.isArray(syncRes.config.slave_ids) ? syncRes.config.slave_ids : []);
        if (syncRes.config.mode === "cdp_dom" || syncRes.config.mode === "win32_os") {
          setSyncMode(syncRes.config.mode);
        }
      }
    }
  }, []);

  const generatePreview = useCallback(
    async (
      nextOs: "windows" | "macos" | "linux" = osType,
      nextEngine: "PATCHRIGHT" | "CAMOUFOX_CPP" = engine,
      nextProxyId: number | null = proxyId
    ) => {
      setFpBusy(true);
      try {
        const res = await previewAntidetectFingerprint({
          os_type: nextOs,
          engine: nextEngine,
          proxy_id: nextProxyId,
        });
        if (res?.fingerprint) {
          setFpPreview(res.fingerprint);
          setRawFpJson(JSON.stringify(res.fingerprint, null, 2));
        }
        if (res?.validation) {
          setFpValidation(res.validation);
        }
      } catch (err: any) {
        showMessage("error", err?.message || "Lỗi sinh bộ Fingerprint mẫu");
      } finally {
        setFpBusy(false);
      }
    },
    [osType, engine, proxyId, showMessage]
  );

  // Initial load with AbortController cleanup
  useEffect(() => {
    const controller = new AbortController();
    let mounted = true;

    (async () => {
      try {
        const [presetData] = await Promise.all([
          fetchAntidetectPresets(controller.signal),
          refreshLiveState(controller.signal),
        ]);
        if (!mounted) return;
        if (presetData) {
          setPresets(presetData);
          const defaultProxy = presetData.proxies?.[0]?.id ?? null;
          setProxyId(defaultProxy);
          if (presetData.url_presets?.[0]?.url) {
            setInitialUrl(presetData.url_presets[0].url);
          }
          const fpRes = await previewAntidetectFingerprint({
            os_type: "windows",
            engine: "PATCHRIGHT",
            proxy_id: defaultProxy,
          });
          if (mounted && fpRes?.fingerprint) {
            setFpPreview(fpRes.fingerprint);
            setRawFpJson(JSON.stringify(fpRes.fingerprint, null, 2));
            setFpValidation(fpRes.validation || null);
          }
        }
      } catch (err: any) {
        if (mounted && err?.name !== "AbortError") {
          showMessage("error", err?.message || "Không thể khởi tạo dữ liệu Antidetect Studio");
        }
      } finally {
        if (mounted) setLoadingInit(false);
      }
    })();

    return () => {
      mounted = false;
      controller.abort();
    };
  }, [refreshLiveState, showMessage]);

  // Poll active sessions & sync state every 3.5s (auto-pauses when tab hidden)
  usePolling(
    async (signal) => {
      await refreshLiveState(signal);
    },
    3500,
    true,
    false
  );

  // Keep sync selection clean when sessions change
  useEffect(() => {
    if (syncActive) return;
    const validIds = new Set(sessions.map((s) => s.session_id));
    if (syncMasterId && !validIds.has(syncMasterId)) {
      setSyncMasterId(sessions[0]?.session_id || "");
    } else if (!syncMasterId && sessions.length > 0) {
      setSyncMasterId(sessions[0].session_id);
    }
    setSyncSlaveIds((prev) => prev.filter((id) => validIds.has(id) && id !== syncMasterId));
  }, [sessions, syncActive, syncMasterId]);

  const handleEngineOrOsChange = async (
    nextEngine: "PATCHRIGHT" | "CAMOUFOX_CPP",
    nextOs: "windows" | "macos" | "linux",
    nextProxyId: number | null
  ) => {
    setEngine(nextEngine);
    setOsType(nextOs);
    setProxyId(nextProxyId);
    await generatePreview(nextOs, nextEngine, nextProxyId);
  };

  const handleValidateRawOrCurrent = async () => {
    setFpBusy(true);
    try {
      let targetFp = fpPreview;
      if (showRawJsonEditor) {
        if (RESTRICTED_INPUT_REGEX.test(rawFpJson)) {
          throw new Error("Phát hiện dữ liệu nhạy cảm (Cookie/Key/Thẻ) trong JSON — đã chặn bảo vệ!");
        }
        targetFp = JSON.parse(rawFpJson);
        setFpPreview(targetFp);
      }
      if (!targetFp) return;
      const val = await validateAntidetectFingerprint({
        fingerprint: targetFp,
        proxy_id: proxyId,
      });
      setFpValidation({
        risk_score: val.risk_score ?? 0,
        status: val.status ?? "clean",
        issues: Array.isArray(val.issues) ? val.issues : [],
      });
      showMessage("info", `Đã chấm điểm vân tay: Risk Score = ${val.risk_score ?? 0}/100`);
    } catch (err: any) {
      showMessage("error", err?.message || "JSON Fingerprint không hợp lệ");
    } finally {
      setFpBusy(false);
    }
  };

  const handleAutofixFp = async () => {
    setFpBusy(true);
    try {
      let targetFp = fpPreview;
      if (showRawJsonEditor) {
        targetFp = JSON.parse(rawFpJson);
      }
      if (!targetFp) return;
      const res = await autofixAntidetectFingerprint({
        fingerprint: targetFp,
        proxy_id: proxyId,
      });
      if (res?.fingerprint) {
        setFpPreview(res.fingerprint);
        setRawFpJson(JSON.stringify(res.fingerprint, null, 2));
      }
      if (res?.validation) {
        setFpValidation(res.validation);
      }
      showMessage("success", "Đã tự động đồng bộ phần cứng, WebRTC & Timezone về mức 0/100 Risk!");
    } catch (err: any) {
      showMessage("error", err?.message || "Không thể Auto-Fix Fingerprint");
    } finally {
      setFpBusy(false);
    }
  };

  const handleLaunch = async () => {
    if (RESTRICTED_INPUT_REGEX.test(customName) || RESTRICTED_INPUT_REGEX.test(initialUrl)) {
      showMessage(
        "error",
        "Chặn bảo mật UI: Không nhập Cookie thô, Private Key hoặc số thẻ vào tên phiên / URL!"
      );
      return;
    }

    setLaunching(true);
    try {
      let overridePayload: Record<string, any> | null = null;
      if (usePreviewFpOnLaunch && batchCount === 1 && fpPreview) {
        if (showRawJsonEditor) {
          overridePayload = JSON.parse(rawFpJson);
          setFpPreview(overridePayload);
        } else {
          overridePayload = fpPreview;
        }
      }

      const launchedLabels: string[] = [];
      for (let i = 0; i < batchCount; i++) {
        const nameForWindow = customName.trim()
          ? batchCount > 1
            ? `${customName.trim()} #${i + 1}`
            : customName.trim()
          : undefined;

        const res = await launchAntidetectBrowser({
          initial_url: initialUrl.trim() || "https://browserleaks.com/webgl",
          proxy_id: proxyId,
          is_disposable: isDisposable,
          custom_name: nameForWindow,
          auto_tile: autoTile,
          headless: false,
          engine,
          os_type: osType,
          auto_match_proxy_geo: autoMatchProxyGeo,
          fingerprint_override: i === 0 ? overridePayload : null,
        });
        launchedLabels.push(`${res.label} (${res.real_ip})`);
      }

      showMessage(
        "success",
        `Đã mở ${launchedLabels.length} cửa sổ Antidetect sạch: ${launchedLabels.join(", ")}`
      );
      await refreshLiveState();
      if (usePreviewFpOnLaunch) {
        await generatePreview(osType, engine, proxyId);
      }
    } catch (err: any) {
      showMessage("error", err?.message || "Lỗi khởi chạy trình duyệt Antidetect");
    } finally {
      setLaunching(false);
    }
  };

  const handleCloseOne = async (sessionId: string) => {
    setClosingId(sessionId);
    try {
      await closeAntidetectSession(sessionId);
      showMessage("info", `Đã đóng phiên trình duyệt #${sessionId}`);
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || `Không thể đóng phiên #${sessionId}`);
    } finally {
      setClosingId(null);
    }
  };

  const handleCloseAll = async () => {
    if (sessions.length === 0) return;
    setClosingAll(true);
    try {
      const res = await closeAllAntidetectSessions();
      showMessage("info", `Đã đóng toàn bộ ${res.closed_count ?? sessions.length} trình duyệt đang mở`);
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || "Lỗi đóng toàn bộ phiên");
    } finally {
      setClosingAll(false);
    }
  };

  const handleReopenSavedProfile = async (prof: AntidetectSavedProfile) => {
    setReopeningProfileId(prof.profile_id);
    try {
      const res = await launchSavedAntidetectProfile(prof.profile_id, {
        use_saved_proxy: true,
        auto_tile: autoTile,
        auto_match_proxy_geo: autoMatchProxyGeo,
      });
      showMessage(
        "success",
        `Đã mở lại Profile "${prof.name}" (#${prof.profile_id}) với IP ${res.real_ip} — giữ nguyên toàn bộ Cookie & dữ liệu cũ!`
      );
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || `Không thể mở lại Profile #${prof.profile_id}`);
    } finally {
      setReopeningProfileId(null);
    }
  };

  const handleOpenEditProfile = (prof: AntidetectSavedProfile) => {
    setEditProfileModal(prof);
    setEditProfileName(prof.name);
    setEditProfileProxyId(prof.proxy_id ?? null);
    setEditProfileUrl(prof.initial_url || "https://browserleaks.com/webgl");
    setEditProfileNotes(prof.notes || "");
  };

  const handleSaveEditProfile = async () => {
    if (!editProfileModal) return;
    const cleanName = editProfileName.trim();
    if (!cleanName) {
      showMessage("error", "Tên Profile không được để trống");
      return;
    }
    if (
      RESTRICTED_INPUT_REGEX.test(cleanName) ||
      RESTRICTED_INPUT_REGEX.test(editProfileUrl) ||
      RESTRICTED_INPUT_REGEX.test(editProfileNotes)
    ) {
      showMessage("error", "Chặn bảo mật UI: Không nhập Cookie thô, Private Key hoặc số thẻ!");
      return;
    }
    setSavingEditProfile(true);
    try {
      await updateSavedAntidetectProfile(editProfileModal.profile_id, {
        name: cleanName,
        proxy_id: editProfileProxyId,
        clear_proxy: editProfileProxyId === null,
        initial_url: editProfileUrl.trim() || undefined,
        notes: editProfileNotes.trim(),
      });
      showMessage("success", `Đã cập nhật Profile "${cleanName}" (#${editProfileModal.profile_id})`);
      setEditProfileModal(null);
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || "Lỗi cập nhật thông tin Profile");
    } finally {
      setSavingEditProfile(false);
    }
  };

  const handleDeleteSavedProfile = async (prof: AntidetectSavedProfile) => {
    const ok = window.confirm(
      `Xóa vĩnh viễn Profile "${prof.name}" (#${prof.profile_id}) khỏi ổ cứng? Mọi Cookie và dữ liệu trình duyệt của Profile này sẽ bị xóa.`
    );
    if (!ok) return;
    setDeletingProfileId(prof.profile_id);
    try {
      await deleteSavedAntidetectProfile(prof.profile_id);
      showMessage("info", `Đã xóa vĩnh viễn Profile "${prof.name}" (#${prof.profile_id})`);
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || `Không thể xóa Profile #${prof.profile_id}`);
    } finally {
      setDeletingProfileId(null);
    }
  };

  const filteredSavedProfiles = useMemo(() => {
    const q = profileSearch.trim().toLowerCase();
    if (!q) return savedProfiles;
    return savedProfiles.filter(
      (p) =>
        p.name.toLowerCase().includes(q) ||
        p.profile_id.toLowerCase().includes(q) ||
        (p.last_ip || "").toLowerCase().includes(q) ||
        (p.notes || "").toLowerCase().includes(q)
    );
  }, [savedProfiles, profileSearch]);

  const handleTile = async (monitor: "primary" | "secondary") => {
    setTilingMonitor(monitor);
    try {
      const res = await tileAntidetectSessions(monitor);
      if (res.success === false) {
        showMessage("info", res.message || "Chưa có cửa sổ nào đang mở để chia lưới");
      } else {
        showMessage(
          "success",
          `${res.message} trên ${monitor === "primary" ? "Màn hình chính" : "Màn hình phụ"}`
        );
      }
    } catch (err: any) {
      showMessage("error", err?.message || "Không thể chia lưới cửa sổ");
    } finally {
      setTilingMonitor(null);
    }
  };

  const handleSaveAsProfile = async () => {
    if (!saveModalSession) return;
    const cleanName = saveProfileName.trim();
    if (!cleanName) {
      showMessage("error", "Vui lòng nhập tên Hồ sơ / Kênh cần lưu");
      return;
    }
    if (RESTRICTED_INPUT_REGEX.test(cleanName)) {
      showMessage("error", "Tên hồ sơ không được chứa dữ liệu nhạy cảm!");
      return;
    }
    setSavingProfile(true);
    try {
      const res = await saveAntidetectSessionAsProfile(saveModalSession.session_id, cleanName);
      showMessage(
        "success",
        `${res.message} — Hồ sơ đã có mặt trong mục Tài khoản (/accounts) kèm Cookie mã hóa & Vân tay cố định!`
      );
      setSaveModalSession(null);
      setSaveProfileName("");
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || "Không thể lưu phiên thành Hồ sơ");
    } finally {
      setSavingProfile(false);
    }
  };

  const toggleSlaveSelection = (sid: string) => {
    if (sid === syncMasterId) return;
    setSyncSlaveIds((prev) =>
      prev.includes(sid) ? prev.filter((x) => x !== sid) : [...prev, sid]
    );
  };

  const selectAllOtherSlaves = () => {
    const others = sessions
      .map((s) => s.session_id)
      .filter((sid) => sid !== syncMasterId);
    setSyncSlaveIds(others);
  };

  const handleStartSync = async () => {
    if (!syncMasterId) {
      showMessage("error", "Vui lòng chọn cửa sổ Master điều khiển chính");
      return;
    }
    const validSlaves = syncSlaveIds.filter((s) => s !== syncMasterId);
    if (validSlaves.length === 0) {
      showMessage("error", "Vui lòng chọn ít nhất 1 cửa sổ Slave để đồng bộ thao tác");
      return;
    }
    setSyncBusy(true);
    try {
      await startWindowSync({
        master_id: syncMasterId,
        slave_ids: validSlaves,
        mode: syncMode,
        delay_min_ms: Math.max(0, delayMinMs),
        delay_max_ms: Math.max(delayMinMs, delayMaxMs),
        sync_click: syncClick,
        sync_scroll: syncScroll,
        sync_keyboard: syncKeyboard,
        sync_navigation: syncNavigation,
      });
      showMessage(
        "success",
        `Đã bật Multi-Window Sync (${syncMode === "cdp_dom" ? "CDP DOM + Spintax" : "Win32 OS"}): Master #${syncMasterId} -> ${validSlaves.length} cửa sổ Slave`
      );
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || "Không thể khởi động Multi-Window Sync");
    } finally {
      setSyncBusy(false);
    }
  };

  const handleStopSync = async () => {
    setSyncBusy(true);
    try {
      await stopWindowSync();
      showMessage("info", "Đã dừng đồng bộ thao tác đa cửa sổ");
      await refreshLiveState();
    } catch (err: any) {
      showMessage("error", err?.message || "Không thể dừng Window Sync");
    } finally {
      setSyncBusy(false);
    }
  };

  const handleBroadcastUrl = async () => {
    if (!broadcastUrlInput.trim()) return;
    if (RESTRICTED_INPUT_REGEX.test(broadcastUrlInput)) {
      showMessage("error", "Chặn bảo mật UI: URL chứa chuỗi nhạy cảm không hợp lệ");
      return;
    }
    setSyncBusy(true);
    try {
      const res = await syncBroadcastUrl(broadcastUrlInput.trim());
      showMessage("success", `Đã điều hướng đồng loạt ${res.navigated ?? 0} cửa sổ tới ${broadcastUrlInput.trim()}`);
    } catch (err: any) {
      showMessage("error", err?.message || "Lỗi Broadcast URL");
    } finally {
      setSyncBusy(false);
    }
  };

  const handleBroadcastReload = async () => {
    setSyncBusy(true);
    try {
      const res = await syncBroadcastReload();
      showMessage("info", `Đã tải lại đồng loạt ${res.reloaded ?? 0} cửa sổ đang đồng bộ`);
    } catch (err: any) {
      showMessage("error", err?.message || "Lỗi Reload đồng loạt");
    } finally {
      setSyncBusy(false);
    }
  };

  const stats = useMemo(() => {
    const patchrightCount = sessions.filter((s) => s.engine !== "CAMOUFOX_CPP").length;
    const camoufoxCount = sessions.filter((s) => s.engine === "CAMOUFOX_CPP").length;
    const avgRisk =
      sessions.length > 0
        ? Math.round(sessions.reduce((acc, s) => acc + (s.risk_score || 0), 0) / sessions.length)
        : fpValidation?.risk_score ?? 0;
    return { patchrightCount, camoufoxCount, avgRisk };
  }, [sessions, fpValidation]);

  const riskScoreVal = fpValidation?.risk_score ?? 0;

  return (
    <div className="space-y-6 pb-12">
      {/* Top Header */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2.5">
            <span className="p-2 rounded-xl bg-pink-500/15 border border-pink-500/30 text-pink-400">
              <Fingerprint className="w-6 h-6" />
            </span>
            Antidetect Browser Studio
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Khởi chạy trình duyệt độc lập (Patchright Chromium 156 &amp; Camoufox C++), kiểm định vân tay phần cứng Bayesian, khóa Proxy Kill-Switch và lưu thẳng thành Hồ sơ TikTok.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => handleTile("primary")}
            disabled={sessions.length === 0 || tilingMonitor !== null}
            className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-medium border border-slate-700 flex items-center gap-1.5 transition"
          >
            <LayoutGrid className="w-3.5 h-3.5 text-cyan-400" />
            Chia lưới (Màn chính)
          </button>
          <button
            type="button"
            onClick={() => handleTile("secondary")}
            disabled={sessions.length === 0 || tilingMonitor !== null}
            className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-medium border border-slate-700 flex items-center gap-1.5 transition"
          >
            <Monitor className="w-3.5 h-3.5 text-violet-400" />
            Chia lưới (Màn phụ)
          </button>
          <button
            type="button"
            onClick={() => refreshLiveState()}
            className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 flex items-center gap-1.5 transition"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Làm mới
          </button>
          <button
            type="button"
            onClick={handleCloseAll}
            disabled={sessions.length === 0 || closingAll}
            className="px-3.5 py-2 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 disabled:opacity-40 text-rose-300 text-xs font-semibold border border-rose-500/30 flex items-center gap-1.5 transition"
          >
            <Trash2 className="w-3.5 h-3.5" />
            {closingAll ? "Đang đóng..." : `Đóng tất cả (${sessions.length})`}
          </button>
        </div>
      </div>

      {/* Live Status Banner (A11Y) */}
      <div aria-live="polite" role="status">
        {banner && (
          <div
            className={`p-3.5 rounded-xl border flex items-center justify-between gap-3 text-sm ${
              banner.type === "success"
                ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                : banner.type === "error"
                ? "bg-rose-500/10 border-rose-500/30 text-rose-300"
                : "bg-sky-500/10 border-sky-500/30 text-sky-300"
            }`}
          >
            <div className="flex items-center gap-2.5">
              {banner.type === "success" ? (
                <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400" />
              ) : banner.type === "error" ? (
                <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400" />
              ) : (
                <ShieldCheck className="w-4 h-4 shrink-0 text-sky-400" />
              )}
              <span>{banner.text}</span>
            </div>
            <button
              type="button"
              onClick={() => setBanner(null)}
              className="text-slate-400 hover:text-white p-1"
              aria-label="Đóng thông báo"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        )}
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <div className="text-xs text-slate-400">Phiên đang mở trực tiếp</div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-bold text-white">{sessions.length}</span>
            <span className="text-[11px] font-mono text-slate-400">
              {stats.patchrightCount} Chromium · {stats.camoufoxCount} Camoufox
            </span>
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <div className="text-xs text-slate-400">Kho Proxy VN sẵn sàng</div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-bold text-emerald-400">{presets.proxies.length}</span>
            <span className="text-[11px] text-emerald-400/80 font-mono">Kill-Switch ON</span>
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <div className="text-xs text-slate-400">Điểm rủi ro vân tay (Risk Score)</div>
          <div className="mt-1 flex items-baseline justify-between">
            <span
              className={`text-2xl font-bold ${
                stats.avgRisk === 0
                  ? "text-emerald-400"
                  : stats.avgRisk < 40
                  ? "text-amber-400"
                  : "text-rose-400"
              }`}
            >
              {stats.avgRisk}/100
            </span>
            <span className="text-[11px] text-slate-400 font-mono">W3C + Native Noise</span>
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <div className="text-xs text-slate-400">Multi-Window Synchronizer</div>
          <div className="mt-1 flex items-center justify-between">
            <span
              className={`text-sm font-semibold px-2.5 py-0.5 rounded-full border ${
                syncActive
                  ? "bg-pink-500/15 border-pink-500/40 text-pink-300"
                  : "bg-slate-800 border-slate-700 text-slate-400"
              }`}
            >
              {syncActive ? `ĐANG SYNC (${syncSlaveIds.length} Slave)` : "Đang tắt"}
            </span>
            <span className="text-[11px] font-mono text-slate-500">
              {syncMode === "cdp_dom" ? "CDP+Spintax" : "Win32 OS"}
            </span>
          </div>
        </div>
      </div>

      {/* Main 2-Column Studio: Launcher + Fingerprint Inspector */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* Left: Browser Launcher (7 cols) */}
        <div className="xl:col-span-7 bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div>
              <h2 className="text-base font-semibold text-white flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-pink-400" />
                Khởi tạo Phiên Trình Duyệt Sạch
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Mỗi cửa sổ được cấp thư mục cô lập riêng, cổng CDP ngẫu nhiên và HUD hiển thị IP thực tế trên góc màn hình.
              </p>
            </div>
            <span className="text-[11px] font-mono px-2.5 py-1 rounded bg-slate-800 text-slate-300 border border-slate-700">
              {loadingInit ? "Đang tải..." : "Sẵn sàng"}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5">
            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Tên gợi nhớ cửa sổ (tùy chọn)
              </label>
              <input
                type="text"
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="VD: Reg TikTok VN #01, Test Pixelscan..."
                className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-pink-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Số cửa sổ mở cùng lúc
              </label>
              <select
                value={batchCount}
                onChange={(e) => setBatchCount(Number(e.target.value))}
                className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-pink-500"
              >
                <option value={1}>1 cửa sổ (Chuẩn)</option>
                <option value={2}>2 cửa sổ song song</option>
                <option value={3}>3 cửa sổ song song</option>
                <option value={5}>5 cửa sổ song song</option>
              </select>
            </div>
          </div>

          {/* Engine & OS */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Nhân trình duyệt (Hybrid Stealth Core)
              </label>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => handleEngineOrOsChange("PATCHRIGHT", osType, proxyId)}
                  className={`p-2.5 rounded-xl border text-left transition ${
                    engine === "PATCHRIGHT"
                      ? "bg-pink-600/15 border-pink-500 text-white"
                      : "bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700"
                  }`}
                >
                  <div className="text-xs font-bold flex items-center justify-between">
                    <span>PATCHRIGHT</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-pink-500/20 text-pink-300 font-mono">
                      v156
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Chromium Stealth (Chuẩn TikTok)
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => handleEngineOrOsChange("CAMOUFOX_CPP", osType, proxyId)}
                  className={`p-2.5 rounded-xl border text-left transition ${
                    engine === "CAMOUFOX_CPP"
                      ? "bg-violet-600/15 border-violet-500 text-white"
                      : "bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700"
                  }`}
                >
                  <div className="text-xs font-bold flex items-center justify-between">
                    <span>CAMOUFOX</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-violet-500/20 text-violet-300 font-mono">
                      C++
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Firefox C++ Hook độc lập
                  </div>
                </button>
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Hệ điều hành phần cứng giả lập
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "windows", label: "Windows 11", sub: "RTX / DirectX" },
                    { id: "macos", label: "macOS", sub: "Apple M-Series" },
                    { id: "linux", label: "Linux", sub: "Mesa / Desktop" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handleEngineOrOsChange(engine, item.id, proxyId)}
                    className={`p-2.5 rounded-xl border text-left transition ${
                      osType === item.id
                        ? "bg-cyan-600/15 border-cyan-500 text-white"
                        : "bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    <div className="text-xs font-semibold">{item.label}</div>
                    <div className="text-[10px] text-slate-400 mt-0.5 truncate">{item.sub}</div>
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Proxy Selector */}
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1 flex items-center gap-1.5">
              <Globe2 className="w-3.5 h-3.5 text-emerald-400" />
              Gắn Proxy thoát mạng (Tích hợp Proxy Kill-Switch chống lộ IP gốc)
            </label>
            <select
              value={proxyId ?? ""}
              onChange={(e) => {
                const next = e.target.value ? Number(e.target.value) : null;
                handleEngineOrOsChange(engine, osType, next);
              }}
              className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-pink-500"
            >
              <option value="">🌐 Direct — Dùng mạng gốc (Chỉ dùng khi kiểm thử Fingerprint local)</option>
              {presets.proxies.map((p) => (
                <option key={p.id} value={p.id}>
                  🛡️ {p.tag} {p.status ? `[${p.status}]` : ""}
                </option>
              ))}
            </select>
          </div>

          {/* Initial URL + Quick Presets */}
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">
              Trang mở khởi đầu (URL công khai hoặc about:blank)
            </label>
            <input
              type="text"
              value={initialUrl}
              onChange={(e) => setInitialUrl(e.target.value)}
              placeholder="https://browserleaks.com/webgl"
              className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-pink-500"
            />
            <div className="flex flex-wrap gap-1.5 mt-2">
              {presets.url_presets.map((u) => (
                <button
                  key={u.url}
                  type="button"
                  onClick={() => setInitialUrl(u.url)}
                  className={`text-[11px] px-2.5 py-1 rounded-md border transition ${
                    initialUrl === u.url
                      ? "bg-pink-600/20 border-pink-500/50 text-pink-300"
                      : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700"
                  }`}
                >
                  {u.name}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setInitialUrl("about:blank")}
                className={`text-[11px] px-2.5 py-1 rounded-md border transition ${
                  initialUrl === "about:blank"
                    ? "bg-pink-600/20 border-pink-500/50 text-pink-300"
                    : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700"
                }`}
              >
                Trang trắng (about:blank)
              </button>
            </div>
          </div>

          {/* Toggles */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-1">
            <label className="flex items-center gap-2.5 p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 cursor-pointer">
              <input
                type="checkbox"
                checked={isDisposable}
                onChange={(e) => setIsDisposable(e.target.checked)}
                className="rounded border-slate-700 text-pink-600 focus:ring-pink-500"
              />
              <div>
                <div className="text-xs font-medium text-slate-200">
                  {isDisposable
                    ? "Chế độ Dùng 1 lần (Disposable)"
                    : "Lưu cố định vào Kho Profile (Mặc định)"}
                </div>
                <div className="text-[11px] text-slate-500">
                  {isDisposable
                    ? "Tự xóa sạch toàn bộ dữ liệu ngay khi đóng cửa sổ"
                    : "Tắt trình duyệt không mất — mở lại bất cứ lúc nào ở bảng Kho Profile bên dưới"}
                </div>
              </div>
            </label>

            <label className="flex items-center gap-2.5 p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 cursor-pointer">
              <input
                type="checkbox"
                checked={autoMatchProxyGeo}
                onChange={(e) => setAutoMatchProxyGeo(e.target.checked)}
                className="rounded border-slate-700 text-pink-600 focus:ring-pink-500"
              />
              <div>
                <div className="text-xs font-medium text-slate-200">
                  Khớp Timezone / WebRTC theo Proxy
                </div>
                <div className="text-[11px] text-slate-500">
                  Tự đồng bộ múi giờ &amp; IP WebRTC trùng khít Proxy
                </div>
              </div>
            </label>

            <label className="flex items-center gap-2.5 p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 cursor-pointer">
              <input
                type="checkbox"
                checked={autoTile}
                onChange={(e) => setAutoTile(e.target.checked)}
                className="rounded border-slate-700 text-pink-600 focus:ring-pink-500"
              />
              <div>
                <div className="text-xs font-medium text-slate-200">
                  Tự động căn lưới cửa sổ (Auto-Tile)
                </div>
                <div className="text-[11px] text-slate-500">
                  Xếp gọn theo ô lưới 10 cửa sổ khi mở nhiều phiên
                </div>
              </div>
            </label>

            <label className="flex items-center gap-2.5 p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 cursor-pointer">
              <input
                type="checkbox"
                checked={usePreviewFpOnLaunch && batchCount === 1}
                disabled={batchCount > 1}
                onChange={(e) => setUsePreviewFpOnLaunch(e.target.checked)}
                className="rounded border-slate-700 text-pink-600 focus:ring-pink-500 disabled:opacity-40"
              />
              <div>
                <div className="text-xs font-medium text-slate-200">
                  Áp dụng bộ Fingerprint đang xem trước
                </div>
                <div className="text-[11px] text-slate-500">
                  {batchCount > 1
                    ? "Mở nhiều cửa sổ sẽ tự sinh vân tay riêng cho từng phiên"
                    : "Khởi chạy đúng thông số phần cứng ở khung bên phải"}
                </div>
              </div>
            </label>
          </div>

          {/* Launch CTA */}
          <button
            type="button"
            onClick={handleLaunch}
            disabled={launching}
            className="w-full py-3 rounded-xl bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 hover:from-pink-500 hover:to-amber-500 disabled:opacity-50 text-white font-semibold text-sm shadow-lg shadow-pink-600/20 flex items-center justify-center gap-2 transition"
          >
            <Play className="w-4 h-4 fill-current" />
            {launching
              ? "Đang kiểm tra Proxy & khởi tạo trình duyệt..."
              : batchCount > 1
              ? `Khởi chạy ngay ${batchCount} Trình duyệt Antidetect (${engine})`
              : `Khởi chạy Trình duyệt Antidetect (${engine})`}
          </button>
        </div>

        {/* Right: Fingerprint Preview & Risk Score Inspector (5 cols) */}
        <div className="xl:col-span-5 bg-slate-900 border border-slate-800 rounded-2xl p-5 flex flex-col justify-between space-y-4">
          <div className="space-y-3.5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div>
                <h2 className="text-base font-semibold text-white flex items-center gap-2">
                  <Cpu className="w-4 h-4 text-cyan-400" />
                  Kiểm Định Vân Tay Phần Cứng
                </h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  Bayesian Hardware Graph + W3C Spec Guard
                </p>
              </div>
              <span
                className={`text-xs font-mono font-bold px-2.5 py-1 rounded-full border ${
                  riskScoreVal === 0
                    ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
                    : riskScoreVal < 40
                    ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
                    : "bg-rose-500/15 border-rose-500/40 text-rose-300"
                }`}
              >
                Risk: {riskScoreVal}/100 ({fpValidation?.status || "clean"})
              </span>
            </div>

            {fpValidation && fpValidation.issues && fpValidation.issues.length > 0 && (
              <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 space-y-1">
                <div className="font-semibold flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
                  Phát hiện điểm lệch vân tay cần lưu ý:
                </div>
                <ul className="list-disc list-inside text-[11px] text-amber-300/90 space-y-0.5">
                  {fpValidation.issues.map((iss, idx) => (
                    <li key={idx}>{iss}</li>
                  ))}
                </ul>
              </div>
            )}

            {showRawJsonEditor ? (
              <div>
                <label className="block text-xs text-slate-400 mb-1">
                  Chỉnh sửa trực tiếp JSON Fingerprint trước khi mở:
                </label>
                <textarea
                  value={rawFpJson}
                  onChange={(e) => setRawFpJson(e.target.value)}
                  rows={12}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-[11px] font-mono text-emerald-300 focus:outline-none focus:border-cyan-500"
                />
              </div>
            ) : fpPreview ? (
              <div className="space-y-2.5 text-xs">
                <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500">
                    User-Agent
                  </div>
                  <div className="text-[11px] font-mono text-slate-200 break-all mt-0.5">
                    {fpPreview.userAgent}
                  </div>
                </div>

                <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500">
                    WebGL Renderer (GPU)
                  </div>
                  <div className="text-[11px] font-mono text-cyan-300 break-all mt-0.5">
                    {fpPreview.webgl?.renderer || "N/A"}
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                    <div className="text-[10px] text-slate-500">CPU / W3C Memory</div>
                    <div className="font-mono text-slate-200 mt-0.5">
                      {fpPreview.hardwareConcurrency} Cores · {fpPreview.deviceMemory} GB
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                    <div className="text-[10px] text-slate-500">Screen / DPR</div>
                    <div className="font-mono text-slate-200 mt-0.5">
                      {fpPreview.screen?.width}x{fpPreview.screen?.height} (x
                      {fpPreview.screen?.devicePixelRatio ?? 1})
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                    <div className="text-[10px] text-slate-500">Timezone &amp; Locale</div>
                    <div className="font-mono text-slate-200 mt-0.5 truncate">
                      {fpPreview.timezone} · {fpPreview.locale || "vi-VN"}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                    <div className="text-[10px] text-slate-500">WebRTC Leak Shield</div>
                    <div className="font-mono text-emerald-400 mt-0.5 truncate">
                      {fpPreview.webrtc?.publicIp
                        ? `IP: ${fpPreview.webrtc.publicIp}`
                        : "Blocked Local Leak"}
                    </div>
                  </div>
                </div>

                <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-slate-400">
                  <span>Canvas: {Number(fpPreview.canvasNoiseSeed || 0).toFixed(6)}</span>
                  <span>Audio: {Number(fpPreview.audioNoiseSeed || 0).toFixed(6)}</span>
                  <span>MAC: {fpPreview.macAddress || "Auto"}</span>
                </div>
              </div>
            ) : (
              <div className="text-xs text-slate-500 py-8 text-center">
                Đang tạo bộ vân tay phần cứng mẫu...
              </div>
            )}
          </div>

          {/* Inspector Action Bar */}
          <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-800">
            <button
              type="button"
              onClick={() => generatePreview(osType, engine, proxyId)}
              disabled={fpBusy}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 flex items-center gap-1.5 transition"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${fpBusy ? "animate-spin" : ""}`} />
              Random mới
            </button>
            <button
              type="button"
              onClick={handleAutofixFp}
              disabled={fpBusy || !fpPreview}
              className="px-3 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 text-xs font-medium border border-emerald-500/30 flex items-center gap-1.5 transition"
            >
              <Wrench className="w-3.5 h-3.5" />
              Auto-Fix (0 Risk)
            </button>
            <button
              type="button"
              onClick={handleValidateRawOrCurrent}
              disabled={fpBusy || !fpPreview}
              className="px-3 py-1.5 rounded-lg bg-cyan-600/20 hover:bg-cyan-600/30 text-cyan-300 text-xs font-medium border border-cyan-500/30 flex items-center gap-1.5 transition"
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              Chấm điểm
            </button>
            <button
              type="button"
              onClick={() => setShowRawJsonEditor((v) => !v)}
              className="ml-auto px-2.5 py-1.5 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-400 hover:text-white text-xs border border-slate-800 flex items-center gap-1 transition"
            >
              <Code2 className="w-3.5 h-3.5" />
              {showRawJsonEditor ? "Xem gọn" : "Sửa JSON"}
            </button>
          </div>
        </div>
      </div>

      {/* Active Sessions Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold text-white">
              Danh sách Cửa Sổ Trình Duyệt Đang Hoạt Động ({sessions.length})
            </h2>
            <p className="text-xs text-slate-400">
              Đăng nhập TikTok trực tiếp trên cửa sổ Antidetect, sau đó bấm &ldquo;Lưu thành Kênh&rdquo; để trích xuất Cookie mã hóa &amp; đưa thẳng vào hệ thống TikTok Auto.
            </p>
          </div>
        </div>

        {sessions.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-500">
            Chưa có cửa sổ Antidetect độc lập nào đang mở. Hãy cấu hình và bấm{" "}
            <span className="text-pink-400 font-medium">Khởi chạy Trình duyệt Antidetect</span> ở trên.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/70 text-slate-400 uppercase text-[11px] border-b border-slate-800">
                <tr>
                  <th className="py-3 px-4">Phiên / Engine</th>
                  <th className="py-3 px-4">IP Thực tế &amp; Proxy</th>
                  <th className="py-3 px-4">Vân tay Phần cứng</th>
                  <th className="py-3 px-4">Risk Score</th>
                  <th className="py-3 px-4">Cổng CDP / Uptime</th>
                  <th className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {sessions.map((s) => (
                  <tr key={s.session_id} className="hover:bg-slate-800/30 transition">
                    <td className="py-3 px-4">
                      <div className="font-semibold text-white flex items-center gap-2">
                        <span>{s.label}</span>
                        <span className="text-[10px] font-mono text-slate-500">
                          #{s.session_id}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center gap-1.5">
                        <span
                          className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${
                            s.engine === "CAMOUFOX_CPP"
                              ? "bg-violet-500/15 border-violet-500/30 text-violet-300"
                              : "bg-pink-500/15 border-pink-500/30 text-pink-300"
                          }`}
                        >
                          {s.engine}
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                          {s.is_disposable ? "Dùng 1 lần" : "Đã lưu hồ sơ"}
                        </span>
                      </div>
                    </td>

                    <td className="py-3 px-4">
                      <div className="font-mono text-emerald-400 font-medium">
                        {s.real_ip} ({s.country})
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">
                        {s.proxy_id ? `Proxy #${s.proxy_id}` : "Direct Mạng gốc"}
                      </div>
                    </td>

                    <td className="py-3 px-4 max-w-xs">
                      <div className="text-slate-200 truncate" title={s.fingerprint.gpu}>
                        {s.fingerprint.gpu}
                      </div>
                      <div className="text-[11px] text-slate-400 font-mono mt-0.5">
                        {s.fingerprint.os.toUpperCase()} · {s.fingerprint.screen} ·{" "}
                        {s.fingerprint.cpu_cores}C/{s.fingerprint.ram_gb}GB
                      </div>
                    </td>

                    <td className="py-3 px-4">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-mono font-semibold border ${
                          s.risk_score === 0
                            ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-300"
                            : s.risk_score < 40
                            ? "bg-amber-500/15 border-amber-500/30 text-amber-300"
                            : "bg-rose-500/15 border-rose-500/30 text-rose-300"
                        }`}
                      >
                        {s.risk_score}/100
                      </span>
                    </td>

                    <td className="py-3 px-4 font-mono text-slate-300">
                      <div>:{s.debug_port || "—"}</div>
                      <div className="text-[11px] text-slate-500">
                        {formatUptime(s.uptime_seconds)}
                      </div>
                    </td>

                    <td className="py-3 px-4 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setInspectSession(s)}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 flex items-center gap-1 transition"
                          title="Xem chi tiết vân tay phiên này"
                        >
                          <Eye className="w-3.5 h-3.5" />
                          Chi tiết
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setSaveModalSession(s);
                            setSaveProfileName(s.label);
                          }}
                          className="px-2.5 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/30 font-medium flex items-center gap-1 transition"
                        >
                          <Save className="w-3.5 h-3.5" />
                          Lưu thành Kênh
                        </button>
                        <button
                          type="button"
                          onClick={() => handleCloseOne(s.session_id)}
                          disabled={closingId === s.session_id}
                          className="px-2.5 py-1.5 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 disabled:opacity-40 text-rose-300 border border-rose-500/30 flex items-center gap-1 transition"
                        >
                          <X className="w-3.5 h-3.5" />
                          Đóng
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Persistent Saved Profiles Vault */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
        <div className="p-4 border-b border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <FolderArchive className="w-4 h-4 text-emerald-400" />
              Kho Profile Antidetect Cố Định ({savedProfiles.length})
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Tất cả trình duyệt mở ở chế độ Lưu cố định đều nằm tại đây. Tắt đi vẫn giữ nguyên Cookie, đăng nhập, Proxy &amp; Vân tay để bấm{" "}
              <strong className="text-emerald-300">Mở lại</strong> bất cứ lúc nào.
            </p>
          </div>
          <div className="relative w-full sm:w-64">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={profileSearch}
              onChange={(e) => setProfileSearch(e.target.value)}
              placeholder="Tìm tên, mã ID, IP..."
              className="w-full bg-slate-950 border border-slate-800 rounded-lg pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
          </div>
        </div>

        {filteredSavedProfiles.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            {savedProfiles.length === 0
              ? "Chưa có Profile cố định nào. Hãy giữ nguyên chế độ Lưu cố định và bấm Khởi chạy ở trên để tạo Profile đầu tiên."
              : "Không tìm thấy Profile nào khớp từ khóa tìm kiếm."}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/70 text-slate-400 uppercase text-[11px] border-b border-slate-800">
                <tr>
                  <th className="py-3 px-4">Tên Profile / Engine</th>
                  <th className="py-3 px-4">Trạng thái</th>
                  <th className="py-3 px-4">Proxy &amp; IP gần nhất</th>
                  <th className="py-3 px-4">Lần dùng cuối</th>
                  <th className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {filteredSavedProfiles.map((prof) => (
                  <tr key={prof.profile_id} className="hover:bg-slate-800/30 transition">
                    <td className="py-3 px-4">
                      <div className="font-semibold text-white flex items-center gap-2">
                        <span>{prof.name}</span>
                        <span className="text-[10px] font-mono text-slate-500">
                          #{prof.profile_id}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center gap-1.5">
                        <span
                          className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${
                            prof.engine === "CAMOUFOX_CPP"
                              ? "bg-violet-500/15 border-violet-500/30 text-violet-300"
                              : "bg-pink-500/15 border-pink-500/30 text-pink-300"
                          }`}
                        >
                          {prof.engine}
                        </span>
                        <span className="text-[10px] text-slate-400 font-mono uppercase">
                          {prof.os_type}
                        </span>
                        {prof.notes && (
                          <span className="text-[11px] text-slate-500 truncate max-w-[200px]">
                            · {prof.notes}
                          </span>
                        )}
                      </div>
                    </td>

                    <td className="py-3 px-4">
                      {prof.is_running ? (
                        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                          Đang mở
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-800 border border-slate-700 text-slate-400">
                          Đang tắt
                        </span>
                      )}
                    </td>

                    <td className="py-3 px-4">
                      <div className="font-mono text-slate-200">
                        {prof.last_ip} ({prof.last_country})
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">
                        {prof.proxy_id ? `Proxy #${prof.proxy_id}` : "Direct (chưa gắn Proxy)"}
                      </div>
                    </td>

                    <td className="py-3 px-4 font-mono text-slate-400">
                      {formatTimestamp(prof.last_used_at)}
                    </td>

                    <td className="py-3 px-4 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        {prof.is_running ? (
                          <button
                            type="button"
                            onClick={() => handleCloseOne(prof.profile_id)}
                            disabled={closingId === prof.profile_id}
                            className="px-3 py-1.5 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 border border-rose-500/30 font-medium flex items-center gap-1 transition"
                          >
                            <X className="w-3.5 h-3.5" />
                            Đóng
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => handleReopenSavedProfile(prof)}
                            disabled={reopeningProfileId === prof.profile_id}
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-semibold flex items-center gap-1 transition"
                          >
                            <Play className="w-3.5 h-3.5 fill-current" />
                            {reopeningProfileId === prof.profile_id ? "Đang mở..." : "Mở lại"}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => handleOpenEditProfile(prof)}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 flex items-center gap-1 transition"
                          title="Đổi tên / gắn Proxy mặc định"
                        >
                          <Pencil className="w-3.5 h-3.5" />
                          Sửa
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteSavedProfile(prof)}
                          disabled={deletingProfileId === prof.profile_id}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-950 hover:bg-rose-600/20 text-slate-400 hover:text-rose-300 border border-slate-800 hover:border-rose-500/30 flex items-center gap-1 transition"
                          title="Xóa vĩnh viễn Profile khỏi ổ cứng"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Multi-Window Synchronizer Panel */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 border-b border-slate-800 pb-3">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Layers className="w-4 h-4 text-violet-400" />
              Multi-Window Synchronizer (Đồng bộ Thao tác Đa Cửa Sổ)
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Thao tác trên 1 cửa sổ Master sẽ tự động nhân bản sang các cửa sổ Slave với độ trễ ngẫu nhiên giống người thật (hỗ trợ Spintax{" "}
              <code className="text-pink-300 bg-slate-950 px-1 rounded">
                {"{Xin chào|Chào bạn|Hello}"}
              </code>{" "}
              khi gõ văn bản).
            </p>
          </div>
          {syncActive ? (
            <button
              type="button"
              onClick={handleStopSync}
              disabled={syncBusy}
              className="px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold flex items-center gap-1.5 transition shrink-0"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
              Dừng Đồng Bộ Ngay
            </button>
          ) : (
            <button
              type="button"
              onClick={handleStartSync}
              disabled={syncBusy || sessions.length < 2}
              className="px-4 py-2 rounded-lg bg-violet-600 hover:bg-violet-500 disabled:opacity-40 text-white text-xs font-semibold flex items-center gap-1.5 transition shrink-0"
            >
              <Play className="w-3.5 h-3.5 fill-current" />
              Bật Đồng Bộ ({syncSlaveIds.length} Slave)
            </button>
          )}
        </div>

        {sessions.length < 2 ? (
          <div className="text-xs text-slate-500 py-3">
            Cần mở tối thiểu <strong className="text-slate-300">2 cửa sổ Antidetect</strong> để kích hoạt đồng bộ Master → Slave.
          </div>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Cửa sổ Master (Điều khiển chính)
                </label>
                <select
                  value={syncMasterId}
                  disabled={syncActive}
                  onChange={(e) => {
                    const nextMaster = e.target.value;
                    setSyncMasterId(nextMaster);
                    setSyncSlaveIds((prev) => prev.filter((x) => x !== nextMaster));
                  }}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white disabled:opacity-50"
                >
                  <option value="">-- Chọn Master --</option>
                  {sessions.map((s) => (
                    <option key={s.session_id} value={s.session_id}>
                      {s.label} (#{s.session_id}) - {s.real_ip}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Cơ chế truyền lệnh
                </label>
                <select
                  value={syncMode}
                  disabled={syncActive}
                  onChange={(e) => setSyncMode(e.target.value as "cdp_dom" | "win32_os")}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white disabled:opacity-50"
                >
                  <option value="cdp_dom">CDP DOM + Spintax (Chuẩn &amp; mượt nhất)</option>
                  <option value="win32_os">Win32 OS Message (Tọa độ cửa sổ vật lý)</option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Độ trễ ngẫu nhiên mỗi Slave (ms)
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="number"
                    min={0}
                    max={5000}
                    disabled={syncActive}
                    value={delayMinMs}
                    onChange={(e) => setDelayMinMs(Number(e.target.value))}
                    className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono"
                    placeholder="Min ms"
                  />
                  <input
                    type="number"
                    min={0}
                    max={5000}
                    disabled={syncActive}
                    value={delayMaxMs}
                    onChange={(e) => setDelayMaxMs(Number(e.target.value))}
                    className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white font-mono"
                    placeholder="Max ms"
                  />
                </div>
              </div>
            </div>

            {/* Slave Selection Pills */}
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <span className="text-xs font-medium text-slate-300">
                  Chọn các cửa sổ Slave nhận thao tác:
                </span>
                {!syncActive && (
                  <button
                    type="button"
                    onClick={selectAllOtherSlaves}
                    className="text-[11px] text-violet-400 hover:text-violet-300"
                  >
                    Chọn tất cả cửa sổ còn lại
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {sessions
                  .filter((s) => s.session_id !== syncMasterId)
                  .map((s) => {
                    const checked = syncSlaveIds.includes(s.session_id);
                    return (
                      <button
                        key={s.session_id}
                        type="button"
                        disabled={syncActive}
                        onClick={() => toggleSlaveSelection(s.session_id)}
                        className={`px-3 py-1.5 rounded-lg border text-xs flex items-center gap-1.5 transition ${
                          checked
                            ? "bg-violet-600/20 border-violet-500 text-violet-200"
                            : "bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700"
                        }`}
                      >
                        <input
                          type="checkbox"
                          readOnly
                          checked={checked}
                          className="rounded border-slate-700 text-violet-600 pointer-events-none"
                        />
                        <span>{s.label}</span>
                        <span className="text-[10px] font-mono text-slate-500">
                          #{s.session_id}
                        </span>
                      </button>
                    );
                  })}
              </div>
            </div>

            {/* Event filters + Broadcast bar */}
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 pt-2 border-t border-slate-800">
              <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={syncActive}
                    checked={syncClick}
                    onChange={(e) => setSyncClick(e.target.checked)}
                  />
                  Click chuột
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={syncActive}
                    checked={syncScroll}
                    onChange={(e) => setSyncScroll(e.target.checked)}
                  />
                  Cuộn trang
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={syncActive}
                    checked={syncKeyboard}
                    onChange={(e) => setSyncKeyboard(e.target.checked)}
                  />
                  Bàn phím &amp; Spintax
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={syncActive}
                    checked={syncNavigation}
                    onChange={(e) => setSyncNavigation(e.target.checked)}
                  />
                  Điều hướng URL
                </label>
              </div>

              {syncActive && (
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={broadcastUrlInput}
                    onChange={(e) => setBroadcastUrlInput(e.target.value)}
                    placeholder="https://www.tiktok.com"
                    className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-white font-mono w-60"
                  />
                  <button
                    type="button"
                    onClick={handleBroadcastUrl}
                    disabled={syncBusy}
                    className="px-3 py-1.5 rounded-lg bg-cyan-600/20 hover:bg-cyan-600/30 text-cyan-300 border border-cyan-500/30 text-xs flex items-center gap-1"
                  >
                    <Send className="w-3.5 h-3.5" />
                    Mở đồng loạt
                  </button>
                  <button
                    type="button"
                    onClick={handleBroadcastReload}
                    disabled={syncBusy}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs flex items-center gap-1"
                  >
                    <RotateCw className="w-3.5 h-3.5" />
                    Reload tất cả
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Modal: Edit Saved Profile */}
      {editProfileModal && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <h3 className="text-base font-bold text-white flex items-center gap-2">
                <Pencil className="w-4 h-4 text-cyan-400" />
                Chỉnh sửa Profile #{editProfileModal.profile_id}
              </h3>
              <button
                type="button"
                onClick={() => setEditProfileModal(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Tên Profile
                </label>
                <input
                  type="text"
                  value={editProfileName}
                  onChange={(e) => setEditProfileName(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Proxy mặc định khi mở lại
                </label>
                <select
                  value={editProfileProxyId ?? ""}
                  onChange={(e) =>
                    setEditProfileProxyId(e.target.value ? Number(e.target.value) : null)
                  }
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                >
                  <option value="">🌐 Direct — Dùng mạng gốc</option>
                  {presets.proxies.map((p) => (
                    <option key={p.id} value={p.id}>
                      🛡️ {p.tag}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  URL mặc định khi mở lại
                </label>
                <input
                  type="text"
                  value={editProfileUrl}
                  onChange={(e) => setEditProfileUrl(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Ghi chú
                </label>
                <input
                  type="text"
                  value={editProfileNotes}
                  onChange={(e) => setEditProfileNotes(e.target.value)}
                  placeholder="VD: Acc nuôi via, key API, tài khoản quảng cáo..."
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditProfileModal(null)}
                className="px-3.5 py-2 rounded-lg bg-slate-800 text-slate-300 text-xs font-medium"
              >
                Hủy
              </button>
              <button
                type="button"
                onClick={handleSaveEditProfile}
                disabled={savingEditProfile}
                className="px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white text-xs font-semibold"
              >
                {savingEditProfile ? "Đang lưu..." : "Lưu thay đổi"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Save Session as Persistent TikTok Account */}
      {saveModalSession && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-white flex items-center gap-2">
                <Save className="w-4 h-4 text-emerald-400" />
                Lưu Phiên #{saveModalSession.session_id} Thành Tài Khoản
              </h3>
              <button
                type="button"
                onClick={() => setSaveModalSession(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-400">
              Hệ thống sẽ trích xuất toàn bộ Cookie hiện có (mã hóa Fernet), sao chép thư mục Profile và giữ nguyên 100% bộ Fingerprint + Proxy để quản lý lâu dài trong mục{" "}
              <strong className="text-white">Tài khoản (/accounts)</strong>.
            </p>
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Tên tài khoản / Username gợi nhớ
              </label>
              <input
                type="text"
                value={saveProfileName}
                onChange={(e) => setSaveProfileName(e.target.value)}
                placeholder="VD: tiktok_vn_shop_31"
                className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                autoFocus
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setSaveModalSession(null)}
                className="px-3.5 py-2 rounded-lg bg-slate-800 text-slate-300 text-xs font-medium"
              >
                Hủy
              </button>
              <button
                type="button"
                onClick={handleSaveAsProfile}
                disabled={savingProfile}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-semibold flex items-center gap-1.5"
              >
                <Save className="w-3.5 h-3.5" />
                {savingProfile ? "Đang trích xuất & lưu..." : "Xác nhận Lưu Hồ Sơ"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Inspect Active Session Fingerprint */}
      {inspectSession && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-2xl w-full p-5 space-y-4 shadow-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-base font-bold text-white">
                  Thông số Vân tay Phiên: {inspectSession.label} (#{inspectSession.session_id})
                </h3>
                <p className="text-xs text-slate-400 font-mono mt-0.5">
                  Engine: {inspectSession.engine} · Exit IP: {inspectSession.real_ip} (
                  {inspectSession.country}) · CDP Port: {inspectSession.debug_port || "N/A"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setInspectSession(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <pre className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 text-xs font-mono text-cyan-300 overflow-x-auto">
              {JSON.stringify(
                {
                  session_id: inspectSession.session_id,
                  engine: inspectSession.engine,
                  real_ip: inspectSession.real_ip,
                  country: inspectSession.country,
                  risk_score: inspectSession.risk_score,
                  validation: inspectSession.validation,
                  fingerprint: inspectSession.fingerprint,
                },
                null,
                2
              )}
            </pre>

            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setInspectSession(null)}
                className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-white text-xs font-medium"
              >
                Đóng
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
