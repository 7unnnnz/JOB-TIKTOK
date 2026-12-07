"use client";

import { useEffect, useRef, useState } from "react";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { DiagnosticScreenshotsModal } from "@/components/DiagnosticScreenshotsModal";
import { usePolling } from "@/hooks/usePolling";
import {
  fetchPublishChannels,
  fetchPublishHistory,
  triggerPublishSingle,
  triggerDeepAudit,
  setAccountReadinessGroup,
  fetchLiveAccountStatuses,
  confirmManualPost,
  skipPublishCooldown,
  syncPostedFromHistory,
  fetchPublishDedupeMode,
  setPublishDedupeMode,
  startAsyncBatchPublish,
  fetchAsyncBatchPublishStatus,
  stopAsyncBatchPublish,
} from "@/lib/api";
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  Clock,
  ExternalLink,
  Eye,
  Folder,
  FolderOpen,
  Lock,
  Play,
  RefreshCw,
  Rocket,
  ShieldCheck,
  Video,
  XCircle,
} from "lucide-react";

type RunLogStatus = "pending" | "running" | "success" | "failed";

function mapBatchItemStatus(raw: string): RunLogStatus {
  const s = String(raw || "").toUpperCase();
  if (s === "RUNNING" || s === "WAITING_COOLDOWN") return "running";
  if (s === "SUCCESS") return "success";
  if (s === "FAILED" || s === "CANCELLED") return "failed";
  return "pending";
}

export default function PublishPage() {
  const toast = useToast();
  const [channels, setChannels] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [privacyMode, setPrivacyMode] = useState<string>("PUBLIC");
  const [headless, setHeadless] = useState<boolean>(false);
  const [monitor, setMonitor] = useState<"secondary" | "primary">("secondary");

  // Ưu tiên Tự động đăng 100% + Hạ nhiệt FYP (3-5p) + Chạy 2 luồng chống trùng Proxy
  const [manualPost, setManualPost] = useState<boolean>(false);
  const [enableCooldown, setEnableCooldown] = useState<boolean>(true);
  const [cooldownMinMinutes, setCooldownMinMinutes] = useState<number>(3);
  const [cooldownMaxMinutes, setCooldownMaxMinutes] = useState<number>(5);

  // Live polling & Async Backend Batch state
  const [liveStatuses, setLiveStatuses] = useState<Record<string, any>>({});
  const [activeRunningAccountIds, setActiveRunningAccountIds] = useState<number[]>([]);
  const [batchMeta, setBatchMeta] = useState<{ batch_id?: string | null; proxy_tiers?: number; stop_requested?: boolean }>({});
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [completedCount, setCompletedCount] = useState<number>(0);
  const [runLogs, setRunLogs] = useState<{ id: number; username: string; status: RunLogStatus; message: string }[]>([]);
  const [showRunModal, setShowRunModal] = useState<boolean>(false);
  const [showScreenshots, setShowScreenshots] = useState<boolean>(false);

  // Single publish loading state
  const [singlePublishingId, setSinglePublishingId] = useState<number | null>(null);
  const [readinessTab, setReadinessTab] = useState<"READY" | "WARMUP" | "ALL">("READY");
  const readinessTabRef = useRef<"READY" | "WARMUP" | "ALL">("READY");
  const hasInitializedSelectionRef = useRef<boolean>(false);
  const wasBatchRunningRef = useRef<boolean>(false);
  const [isAuditing, setIsAuditing] = useState<boolean>(false);
  const [globalDedupe, setGlobalDedupe] = useState<boolean>(false);
  const [syncingPosted, setSyncingPosted] = useState<boolean>(false);
  const [historyAccountFilter, setHistoryAccountFilter] = useState<string>("ALL");
  const [historyVisibilityFilter, setHistoryVisibilityFilter] = useState<string>("ALL");
  const [historySearch, setHistorySearch] = useState<string>("");

  useEffect(() => {
    readinessTabRef.current = readinessTab;
  }, [readinessTab]);

  const applyBatchStatusSnapshot = (st: any) => {
    if (!st || !st.batch_id) return;
    const runningNow = Boolean(st.running);
    setBatchMeta({
      batch_id: st.batch_id,
      proxy_tiers: st.proxy_tiers || 1,
      stop_requested: Boolean(st.stop_requested),
    });
    setIsRunning(runningNow);
    setCompletedCount(Number(st.completed || 0));
    const items = Array.isArray(st.items) ? st.items : [];
    setRunLogs(
      items.map((it: any) => ({
        id: it.account_id,
        username: it.username || `acc_${it.account_id}`,
        status: mapBatchItemStatus(it.status),
        message: it.error ? `Thất bại: ${it.error}` : it.message || it.status,
      }))
    );
    const activeIds = items
      .filter((it: any) => it.status === "RUNNING" || it.status === "WAITING_COOLDOWN")
      .map((it: any) => Number(it.account_id));
    setActiveRunningAccountIds(activeIds);

    if (wasBatchRunningRef.current && !runningNow) {
      loadData(true);
    }
    wasBatchRunningRef.current = runningNow;
  };

  const syncBatchStatus = async () => {
    try {
      const st = await fetchAsyncBatchPublishStatus();
      if (st && (st.running || wasBatchRunningRef.current)) {
        applyBatchStatusSnapshot(st);
      }
    } catch {
      // ignore transient error
    }
  };

  const readyChannels = channels.filter((c) => (c.readiness_group || "WARMUP") === "READY");
  const warmupChannels = channels.filter((c) => (c.readiness_group || "WARMUP") !== "READY");
  const visibleChannels =
    readinessTab === "READY"
      ? readyChannels
      : readinessTab === "WARMUP"
      ? warmupChannels
      : channels;

  const loadHistoryOnly = async (accF = historyAccountFilter, visF = historyVisibilityFilter, q = historySearch) => {
    try {
      const res = await fetchPublishHistory({
        account_id: accF !== "ALL" ? Number(accF) : undefined,
        visibility: visF,
        search: q,
        limit: 200,
      });
      setHistory(res.history || []);
    } catch {
      // ignore
    }
  };

  const loadData = async (preserveSelection: boolean = true) => {
    setLoading(true);
    try {
      const [chanRes, histRes, dedupeRes] = await Promise.allSettled([
        fetchPublishChannels(),
        fetchPublishHistory({
          account_id: historyAccountFilter !== "ALL" ? Number(historyAccountFilter) : undefined,
          visibility: historyVisibilityFilter,
          search: historySearch,
          limit: 200,
        }),
        fetchPublishDedupeMode(),
      ]);

      if (dedupeRes.status === "fulfilled") {
        setGlobalDedupe(Boolean(dedupeRes.value?.global_dedupe));
      }

      if (chanRes.status === "fulfilled") {
        const list = chanRes.value.channels || [];
        setChannels(list);
        const validIdSet = new Set(list.map((c: any) => c.id));
        if (!preserveSelection && !hasInitializedSelectionRef.current) {
          const tab = readinessTabRef.current;
          const pool =
            tab === "READY"
              ? list.filter((c: any) => (c.readiness_group || "WARMUP") === "READY")
              : tab === "WARMUP"
              ? []
              : list;
          const availableIds = pool
            .filter((c: any) => c.has_folder && c.available_videos > 0)
            .map((c: any) => c.id);
          setSelectedIds(availableIds);
          hasInitializedSelectionRef.current = true;
        } else {
          setSelectedIds((prev) => prev.filter((id) => validIdSet.has(id)));
        }
      } else {
        toast.error("Không thể tải danh sách kênh đăng bài");
      }

      if (histRes.status === "fulfilled") {
        setHistory(histRes.value.history || []);
      }
    } catch (e: any) {
      toast.error(e?.message || "Lỗi tải dữ liệu đăng bài");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData(false);
    syncBatchStatus();
  }, []);

  // Poll trạng thái live & tiến độ batch backend (tự pause khi ẩn tab, có inFlight guard)
  usePolling(
    async () => {
      const [liveData] = await Promise.all([
        fetchLiveAccountStatuses(),
        isRunning ? syncBatchStatus() : Promise.resolve(),
      ]);
      if (liveData) setLiveStatuses(liveData);
    },
    1500,
    isRunning || Boolean(singlePublishingId),
    true
  );

  const formatMMSS = (sec: number) => {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  };

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const selectAll = () => {
    setSelectedIds(visibleChannels.map((c) => c.id));
  };

  const deselectAll = () => {
    setSelectedIds([]);
  };

  // --- THỰC THI ĐĂNG 1 KÊNH LẺ ---
  const handlePublishSingle = async (accountId: number, username: string) => {
    if (isRunning || singlePublishingId) return;
    if (!confirm(
      `Xác nhận đăng 1 clip ngay cho Kênh #${accountId} (${username})?\n` +
      `• Kiểu đăng: ${manualPost ? "Option 1 — Thủ công bấm nút Đăng" : "Option 2 — Tự động đăng hoàn toàn"}\n` +
      `• Quyền riêng tư: ${privacyMode === "PRIVATE" ? "RIÊNG TƯ" : "CÔNG KHAI"}\n` +
      `• Hạ nhiệt FYP sau đăng: ${enableCooldown ? `Bật (${cooldownMinMinutes}–${cooldownMaxMinutes} phút rồi tự đóng browser)` : "Tắt"}`
    )) {
      return;
    }

    setSinglePublishingId(accountId);
    setActiveRunningAccountIds([accountId]);
    setCompletedCount(0);
    setRunLogs([{ id: accountId, username, status: "running", message: "Đang render & mở trình duyệt tải video..." }]);
    setShowRunModal(true);
    try {
      const res = await triggerPublishSingle(accountId, privacyMode, headless, monitor, {
        manual_post: manualPost,
        enable_cooldown: enableCooldown,
        cooldown_min_minutes: cooldownMinMinutes,
        cooldown_max_minutes: Math.max(cooldownMinMinutes, cooldownMaxMinutes),
        close_browser_after: enableCooldown || !manualPost,
      });
      setCompletedCount(1);
      setRunLogs([{
        id: accountId,
        username,
        status: res.success ? "success" : "failed",
        message: res.success
          ? `Hoàn tất! ${res.caption_used?.slice(0, 45) || ""}${res.cooldown_seconds ? ` (Hạ nhiệt ${res.cooldown_seconds}s)` : ""}`
          : `Thất bại: ${res.error || "Lỗi không xác định"}`,
      }]);
      await loadData(true);
    } catch (e: any) {
      setRunLogs([{ id: accountId, username, status: "failed", message: `Lỗi: ${e.message}` }]);
    } finally {
      setSinglePublishingId(null);
      setActiveRunningAccountIds([]);
    }
  };

  // --- THỰC THI ĐĂNG 2 LUỒNG BẤT ĐỒNG BỘ Ở BACKEND (GIỮ TIẾN ĐỘ KHI ĐỔI TAB) ---
  const handlePublishBatchSequential = async () => {
    if (selectedIds.length === 0) {
      toast.warning("Vui lòng chọn ít nhất 1 kênh để đăng!");
      return;
    }

    const selectedChannels = channels.filter((c) => selectedIds.includes(c.id));
    const workerCount = Math.min(2, selectedChannels.length);
    if (!confirm(
      `Xác nhận BẮT ĐẦU ĐĂNG NỀN (${workerCount} LUỒNG BACKEND) cho ${selectedChannels.length} kênh đã chọn?\n` +
      `• Kiểu đăng: ${manualPost ? "Thủ công bấm nút Đăng" : "Tự động đăng 100%"}\n` +
      `• Quyền riêng tư: ${privacyMode === "PRIVATE" ? "RIÊNG TƯ" : "CÔNG KHAI"}\n` +
      `• Hạ nhiệt FYP sau đăng: ${enableCooldown ? `${cooldownMinMinutes}–${cooldownMaxMinutes} phút rồi tự đóng browser` : "Tắt"}\n` +
      `• Phân tầng chống trùng Proxy đa tầng — chuyển tab không bị mất tiến độ!`
    )) {
      return;
    }

    try {
      const res = await startAsyncBatchPublish({
        account_ids: selectedChannels.map((c) => c.id),
        privacy_mode: privacyMode,
        headless,
        monitor,
        manual_post: manualPost,
        enable_cooldown: enableCooldown,
        cooldown_min_minutes: cooldownMinMinutes,
        cooldown_max_minutes: Math.max(cooldownMinMinutes, cooldownMaxMinutes),
        close_browser_after: true,
        concurrency: workerCount,
      });
      wasBatchRunningRef.current = true;
      applyBatchStatusSnapshot(res);
      setShowRunModal(true);
      toast.success(`Đã khởi chạy đăng nền ${res.total || selectedChannels.length} kênh (${res.proxy_tiers || 1} tầng Proxy)!`);
    } catch (err: any) {
      toast.error(err?.message || "Không thể khởi chạy hàng đợi đăng bài hàng loạt");
    }
  };

  const handleStopBackendBatch = async () => {
    try {
      const res = await stopAsyncBatchPublish();
      applyBatchStatusSnapshot(res);
      activeRunningAccountIds.forEach((aid) => {
        skipPublishCooldown(aid).catch(() => {});
      });
      toast.warning(res?.message || "Đã gửi lệnh dừng hàng đợi đăng bài.");
    } catch (err: any) {
      toast.error(err?.message || "Lỗi dừng hàng đợi");
    }
  };

  const totalAvailableClips = channels.reduce((sum, c) => sum + (c.available_videos || 0), 0);
  const totalChannelsWithFolder = channels.filter((c) => c.has_folder).length;

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Trung tâm Đăng Bài (Local Engine)"
        description="Đăng video trực tiếp lên TikTok Studio theo thứ tự từng kênh. Tự động lấy clip mới nhất từ thư mục và file tiêu đề .txt."
      />

      <div className="p-6 space-y-6">
        {/* Banner tiến độ chạy nền Backend khi người dùng thu gọn modal hoặc quay lại từ tab khác */}
        {isRunning && !showRunModal && (
          <div className="p-3.5 rounded-xl border border-pink-500/50 bg-pink-950/30 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2.5 text-pink-200">
              <RefreshCw className="w-4 h-4 text-pink-400 animate-spin shrink-0" />
              <span>
                Đang chạy đăng bài nền Backend (<code>{batchMeta.batch_id}</code>):{" "}
                <strong>{completedCount} / {Math.max(1, runLogs.length)}</strong> kênh •{" "}
                {batchMeta.proxy_tiers || 1} tầng Proxy
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setShowRunModal(true)}
                className="px-3 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-500 text-white font-bold"
              >
                Xem tiến trình
              </button>
              <button
                type="button"
                onClick={handleStopBackendBatch}
                className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-bold"
              >
                Dừng hàng đợi
              </button>
            </div>
          </div>
        )}

        {/* Banner Lưu ý thử nghiệm */}
        <div className="p-4 rounded-xl border border-pink-500/30 bg-gradient-to-r from-pink-500/10 via-purple-500/10 to-indigo-500/10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-pink-500/20 text-pink-400 flex items-center justify-center shrink-0">
              <Lock className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                {privacyMode === "PUBLIC"
                  ? "Chế độ mặc định: CÔNG KHAI (Public - Mọi người)"
                  : "Chế độ thử nghiệm: RIÊNG TƯ (Private - Chỉ mình bạn)"}
                <span className={`text-[10px] px-2 py-0.5 rounded-full font-mono border ${
                  privacyMode === "PUBLIC"
                    ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/30"
                    : "bg-amber-500/20 text-amber-300 border-amber-500/30"
                }`}>
                  {privacyMode === "PUBLIC" ? "Xuất bản trực tiếp" : "An Toàn Thử Nghiệm"}
                </span>
              </h3>
              <p className="text-xs text-slate-400 mt-0.5">
                Mỗi kênh tự động quét thư mục riêng → lấy clip mới nhất theo ngày & nguồn → đăng <strong>{privacyMode === "PUBLIC" ? "Công khai" : "Riêng tư"}</strong> và đánh dấu <code>[POSTED]_</code>.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-300 font-medium">Chế độ:</span>
              <div className="flex items-center bg-slate-900 border border-slate-700 rounded-lg p-0.5 text-xs">
                <button
                  onClick={() => setHeadless(false)}
                  className={`px-2.5 py-1.5 rounded-md font-medium transition ${
                    !headless ? "bg-emerald-600 text-white shadow" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  👁️ Trực tiếp
                </button>
                <button
                  onClick={() => setHeadless(true)}
                  className={`px-2.5 py-1.5 rounded-md font-medium transition ${
                    headless ? "bg-slate-700 text-white shadow" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🕶️ Ngầm
                </button>
              </div>
            </div>

            {!headless && (
              <div className="flex items-center gap-2">
                <span className="text-xs text-slate-300 font-medium">Màn hình:</span>
                <select
                  value={monitor}
                  onChange={(e) => setMonitor(e.target.value as "secondary" | "primary")}
                  className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-pink-500"
                >
                  <option value="secondary">🖥️ Màn hình phụ</option>
                  <option value="primary">💻 Màn hình chính</option>
                </select>
              </div>
            )}

            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-300 font-medium">Quyền riêng tư:</span>
              <div className="flex items-center bg-slate-900 border border-slate-700 rounded-lg p-0.5 text-xs">
                <button
                  onClick={() => setPrivacyMode("PRIVATE")}
                  className={`px-3 py-1.5 rounded-md font-medium transition ${
                    privacyMode === "PRIVATE"
                      ? "bg-pink-600 text-white shadow"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🔒 Riêng tư (Private)
                </button>
                <button
                  onClick={() => setPrivacyMode("PUBLIC")}
                  className={`px-3 py-1.5 rounded-md font-medium transition ${
                    privacyMode === "PUBLIC"
                      ? "bg-amber-600 text-white shadow"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🌐 Công khai (Public)
                </button>
              </div>
            </div>
          </div>

          {/* Thanh cấu hình Kiểu Đăng Bài (Ưu tiên Tự động 100%) + Hạ nhiệt FYP 3-5p */}
          <div className="w-full pt-3 mt-1 border-t border-slate-800/80 grid grid-cols-1 lg:grid-cols-2 gap-3 text-xs">
            {/* Tự động 100% (Ưu tiên) vs Thủ công */}
            <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-3 space-y-2">
              <div className="font-semibold text-slate-200 flex items-center justify-between">
                <span>Kiểu bấm nút Đăng bài:</span>
                <span className="text-[11px] text-emerald-400 font-mono">Chạy 2 luồng • Không giãn cách</span>
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  onClick={() => setManualPost(false)}
                  className={`px-2.5 py-1.5 rounded-md font-semibold border transition text-left ${
                    !manualPost
                      ? "bg-emerald-600/90 text-white border-emerald-400"
                      : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
                  }`}
                >
                  1. Tự động đăng 100%
                </button>
                <button
                  onClick={() => setManualPost(true)}
                  className={`px-2.5 py-1.5 rounded-md font-semibold border transition text-left ${
                    manualPost
                      ? "bg-pink-600/90 text-white border-pink-400"
                      : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
                  }`}
                >
                  2. Thủ công bấm Đăng
                </button>
              </div>
            </div>

            {/* Hạ nhiệt FYP sau đăng */}
            <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-3 space-y-2">
              <label className="flex items-center justify-between cursor-pointer">
                <span className="font-semibold text-slate-200">Hạ nhiệt lướt FYP sau đăng (tự đóng browser):</span>
                <input
                  type="checkbox"
                  checked={enableCooldown}
                  onChange={(e) => setEnableCooldown(e.target.checked)}
                  className="w-4 h-4 rounded text-pink-500"
                />
              </label>
              <div className="flex items-center gap-2 text-slate-400">
                <span>Từ</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  disabled={!enableCooldown}
                  value={cooldownMinMinutes}
                  onChange={(e) => setCooldownMinMinutes(Math.max(1, Number(e.target.value) || 3))}
                  className="w-16 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-white font-mono disabled:opacity-40"
                />
                <span>đến</span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  disabled={!enableCooldown}
                  value={cooldownMaxMinutes}
                  onChange={(e) => setCooldownMaxMinutes(Math.max(1, Number(e.target.value) || 5))}
                  className="w-16 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-white font-mono disabled:opacity-40"
                />
                <span>phút</span>
              </div>
            </div>
          </div>
        </div>

        {/* Stats Row */}
        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium">Tổng số kênh</div>
            <div className="text-2xl font-bold text-white mt-1">{channels.length}</div>
            <div className="text-[11px] text-slate-500 mt-1">Đang hoạt động trên hệ thống</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium">Kênh đã gán Thư mục</div>
            <div className="text-2xl font-bold text-emerald-400 mt-1">{totalChannelsWithFolder} / {channels.length}</div>
            <div className="text-[11px] text-slate-500 mt-1">Đã cấu hình folder clip riêng</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium">Tổng clip đang chờ đăng</div>
            <div className="text-2xl font-bold text-pink-400 mt-1">{totalAvailableClips} clip</div>
            <div className="text-[11px] text-slate-500 mt-1">Chưa qua đăng tải (hợp lệ)</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium">Kênh được chọn</div>
            <div className="text-2xl font-bold text-amber-400 mt-1">{selectedIds.length} kênh</div>
            <div className="text-[11px] text-slate-500 mt-1">Sẵn sàng chạy lần lượt</div>
          </div>
        </div>

        {/* Action Header Bar */}
        <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-800">
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => {
                  setReadinessTab("READY");
                  setSelectedIds(readyChannels.filter((c) => c.has_folder && c.available_videos > 0).map((c) => c.id));
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
                  readinessTab === "READY"
                    ? "bg-emerald-600 text-white border-emerald-400 shadow-md shadow-emerald-600/20"
                    : "bg-emerald-950/40 text-emerald-300 border-emerald-800/60 hover:border-emerald-600"
                }`}
              >
                ✓ Sẵn sàng đăng ({readyChannels.length})
              </button>
              <button
                onClick={() => {
                  setReadinessTab("WARMUP");
                  setSelectedIds([]);
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
                  readinessTab === "WARMUP"
                    ? "bg-amber-600 text-white border-amber-400 shadow-md shadow-amber-600/20"
                    : "bg-amber-950/40 text-amber-300 border-amber-800/60 hover:border-amber-600"
                }`}
              >
                ⏳ Cần nuôi thêm ({warmupChannels.length})
              </button>
              <button
                onClick={() => setReadinessTab("ALL")}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
                  readinessTab === "ALL"
                    ? "bg-indigo-600 text-white border-indigo-400"
                    : "bg-slate-800 text-slate-300 border-slate-700"
                }`}
              >
                Tất cả ({channels.length})
              </button>
            </div>

            <button
              onClick={async () => {
                if (isAuditing) return;
                setIsAuditing(true);
                try {
                  const res = await triggerDeepAudit();
                  toast.success(res.message || "Đã kiểm tra chuyên sâu & phân nhóm xong!");
                  await loadData();
                } catch (err: any) {
                  toast.error(err?.message || "Lỗi Kiểm tra chuyên sâu!");
                } finally {
                  setIsAuditing(false);
                }
              }}
              disabled={isAuditing}
              className="px-3.5 py-1.5 rounded-lg bg-gradient-to-r from-violet-600 to-fuchsia-600 hover:from-violet-500 hover:to-fuchsia-500 disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 transition"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isAuditing ? "animate-spin" : ""}`} />
              {isAuditing ? "Đang kiểm tra chuyên sâu..." : "Kiểm tra chuyên sâu & Phân nhóm"}
            </button>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <button
              onClick={selectAll}
              className="px-3 py-1.5 text-xs bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg transition"
            >
              Chọn tất cả ({visibleChannels.length})
            </button>
            <button
              onClick={deselectAll}
              className="px-3 py-1.5 text-xs bg-slate-800 hover:bg-slate-700 text-slate-400 rounded-lg transition"
            >
              Bỏ chọn
            </button>
            <button
              onClick={() => loadData(true)}
              disabled={loading}
              className="p-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg transition ml-2"
              title="Làm mới (giữ nguyên danh sách kênh đã chọn)"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
            </button>
            <button
              type="button"
              onClick={() => setShowScreenshots(true)}
              className="px-3 py-1.5 text-xs bg-slate-800 hover:bg-slate-700 text-pink-300 rounded-lg transition inline-flex items-center gap-1.5"
              title="Xem ảnh chụp chẩn đoán lỗi nút Đăng Studio"
            >
              <Camera className="w-3.5 h-3.5" />
              <span>Ảnh chụp lỗi Studio</span>
            </button>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={handlePublishBatchSequential}
              disabled={isRunning || selectedIds.length === 0}
              className="px-6 py-2.5 bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 hover:from-pink-500 hover:to-amber-500 text-white font-bold text-sm rounded-xl shadow-lg shadow-pink-600/30 flex items-center gap-2 transition disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <Rocket className="w-4 h-4" />
              <span>ĐĂNG BÀI NGAY (2 LUỒNG • {selectedIds.length} KÊNH)</span>
            </button>
          </div>
          </div>
        </div>

        {/* Danh sách kênh */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-sm">
          <div className="p-4 border-b border-slate-800 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <Video className="w-4 h-4 text-pink-400" />
              Danh sách Kênh & Thư mục Clip
            </h2>
            <span className="text-xs text-slate-400">
              Đã chọn: <strong className="text-pink-400">{selectedIds.length}</strong> / {channels.length} kênh
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400 uppercase font-mono border-b border-slate-800">
                <tr>
                  <th className="p-3 w-10 text-center">
                    <input
                      type="checkbox"
                      checked={visibleChannels.length > 0 && visibleChannels.every((c) => selectedIds.includes(c.id))}
                      onChange={(e) => (e.target.checked ? selectAll() : deselectAll())}
                      className="rounded border-slate-700 text-pink-600 focus:ring-0"
                    />
                  </th>
                  <th className="p-3">Kênh & Username</th>
                  <th className="p-3">Thư mục Clip riêng</th>
                  <th className="p-3">Clip sẵn sàng</th>
                  <th className="p-3">Ngày clip mới nhất</th>
                  <th className="p-3">Cookie</th>
                  <th className="p-3">Proxy VN</th>
                  <th className="p-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {visibleChannels.map((c) => {
                  const isSelected = selectedIds.includes(c.id);
                  const isPublishingThis = singlePublishingId === c.id;

                  return (
                    <tr
                      key={c.id}
                      className={`hover:bg-slate-800/40 transition ${
                        isSelected ? "bg-pink-950/10" : ""
                      }`}
                    >
                      <td className="p-3 text-center">
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => toggleSelect(c.id)}
                          className="rounded border-slate-700 text-pink-600 focus:ring-0 cursor-pointer"
                        />
                      </td>
                      <td className="p-3">
                        {c.username ? (
                          <a
                            href={`https://www.tiktok.com/@${encodeURIComponent(String(c.username).replace(/^@/, ""))}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={`Mở kênh trên TikTok: https://www.tiktok.com/@${String(c.username).replace(/^@/, "")}`}
                            className="group/link block w-fit"
                          >
                            <div className="font-semibold text-white group-hover/link:text-pink-400 transition flex items-center gap-1.5">
                              <span>#{c.id}</span>
                              <span className="text-slate-300 group-hover/link:text-pink-400">{c.display_name}</span>
                              <ExternalLink className="w-3 h-3 opacity-0 group-hover/link:opacity-100 text-pink-400 transition-opacity" />
                            </div>
                            <div className="text-[11px] text-pink-400/90 group-hover/link:underline font-mono">
                              @{c.username.replace(/^@/, "")}
                            </div>
                          </a>
                        ) : (
                          <>
                            <div className="font-semibold text-white flex items-center gap-1.5">
                              <span>#{c.id}</span>
                              <span className="text-slate-300">{c.display_name}</span>
                            </div>
                            <div className="text-[11px] text-slate-500 font-mono">Chưa đặt ID TikTok</div>
                          </>
                        )}
                        <div className="mt-1 flex items-center gap-1.5">
                          <button
                            onClick={async () => {
                              try {
                                const nextGroup = (c.readiness_group || "WARMUP") === "READY" ? "WARMUP" : "READY";
                                await setAccountReadinessGroup(c.id, nextGroup);
                                toast.success(`Đã chuyển Kênh #${c.id} sang nhóm ${nextGroup}`);
                                await loadData();
                              } catch (err: any) {
                                toast.error(err?.message || "Lỗi chuyển nhóm tài khoản");
                              }
                            }}
                            title="Bấm để chuyển nhóm READY / WARMUP"
                            className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                              (c.readiness_group || "WARMUP") === "READY"
                                ? "bg-emerald-950 text-emerald-400 border-emerald-700/60"
                                : "bg-amber-950 text-amber-400 border-amber-700/60"
                            }`}
                          >
                            {(c.readiness_group || "WARMUP") === "READY" ? "✓ READY" : "⏳ WARMUP"}
                          </button>
                          {c.readiness_reason && (
                            <span className="text-[10px] text-slate-400 truncate max-w-[200px]" title={c.readiness_reason}>
                              {c.readiness_reason}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="p-3 max-w-[260px]">
                        {c.has_folder ? (
                          <div className="flex items-center gap-1.5 text-slate-300 truncate" title={c.dedicated_video_folder}>
                            <Folder className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                            <span className="font-mono text-[11px] truncate">{c.dedicated_video_folder}</span>
                          </div>
                        ) : (
                          <span className="text-rose-400 text-[11px] italic">Chưa gán thư mục</span>
                        )}
                        {c.sources && c.sources.length > 0 && (
                          <div className="text-[10px] text-slate-500 mt-0.5">
                            Nguồn: {c.sources.join(", ")}
                          </div>
                        )}
                      </td>
                      <td className="p-3">
                        {c.available_videos > 0 ? (
                          <span className="px-2 py-0.5 bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded-md font-mono font-bold">
                            {c.available_videos} clip
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 bg-rose-500/10 text-rose-400 border border-rose-500/20 rounded-md font-mono">
                            0 clip
                          </span>
                        )}
                      </td>
                      <td className="p-3">
                        {c.latest_clip_date ? (
                          <span className="font-mono text-slate-300 bg-slate-800/80 px-2 py-0.5 rounded">
                            {c.latest_clip_date}
                          </span>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td className="p-3">
                        <span
                          className={`px-2 py-0.5 rounded-full font-mono text-[10px] font-semibold ${
                            c.cookie_status === "VALID" || c.cookie_status === "LIVE"
                              ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                              : "bg-rose-500/10 text-rose-400 border border-rose-500/20"
                          }`}
                        >
                          {c.cookie_status || "UNKNOWN"}
                        </span>
                      </td>
                      <td className="p-3 font-mono text-[11px] text-slate-400">
                        {c.proxy || <span className="text-slate-600">Chưa gán</span>}
                      </td>
                      <td className="p-3 text-right">
                        <button
                          onClick={() => handlePublishSingle(c.id, c.username)}
                          disabled={isRunning || isPublishingThis || !c.has_folder || c.available_videos === 0}
                          className="px-3 py-1 bg-slate-800 hover:bg-pink-600 text-slate-300 hover:text-white rounded-lg text-xs font-medium transition disabled:opacity-40 disabled:cursor-not-allowed inline-flex items-center gap-1"
                        >
                          <Play className="w-3 h-3" />
                          <span>{isPublishingThis ? "Đang đăng..." : "Đăng ngay"}</span>
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Lịch sử bài đăng gần đây */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-sm">
          <div className="p-4 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                <Clock className="w-4 h-4 text-amber-400" />
                Lịch sử Đăng Bài (Chữ ký chống trùng vĩnh viễn)
              </h2>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Lưu vĩnh viễn tên file <code>.mp4</code>, dung lượng, thời lượng &amp; MD5 — giữ nguyên kể cả khi Xóa hết Map.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-slate-300 cursor-pointer" title="Nếu bật: clip đã đăng ở 1 kênh sẽ bị chặn không cho đăng lại ở mọi kênh khác">
                <input
                  type="checkbox"
                  checked={globalDedupe}
                  onChange={async (e) => {
                    const nextVal = e.target.checked;
                    setGlobalDedupe(nextVal);
                    try {
                      const res = await setPublishDedupeMode(nextVal);
                      toast.info(res.message);
                      await loadData();
                    } catch (err: any) {
                      setGlobalDedupe(!nextVal);
                      toast.error(err?.message || "Lỗi cập nhật chế độ chống trùng");
                    }
                  }}
                  className="rounded text-pink-500"
                />
                <span>Chống trùng chéo toàn hệ thống</span>
              </label>

              <button
                onClick={async () => {
                  setSyncingPosted(true);
                  try {
                    const res = await syncPostedFromHistory();
                    toast.success(res.message || "Đã đồng bộ lại [POSTED]_ từ Lịch sử!");
                    await loadData();
                  } catch (err: any) {
                    toast.error(err?.message || "Lỗi đồng bộ [POSTED]_");
                  } finally {
                    setSyncingPosted(false);
                  }
                }}
                disabled={syncingPosted}
                className="px-3 py-1.5 rounded-lg bg-emerald-950/70 hover:bg-emerald-900/80 text-emerald-300 border border-emerald-700/60 font-semibold flex items-center gap-1.5 disabled:opacity-50 transition"
                title="Đối chiếu Lịch sử DB với thư mục đang map và gắn lại [POSTED]_ cho file bị mất dấu"
              >
                <ShieldCheck className={`w-3.5 h-3.5 ${syncingPosted ? "animate-spin" : ""}`} />
                {syncingPosted ? "Đang đồng bộ..." : "Đồng bộ [POSTED]_"}
              </button>
            </div>
          </div>

          <div className="px-4 py-2.5 bg-slate-950/50 border-b border-slate-800 flex flex-wrap items-center gap-2 text-xs">
            <select
              value={historyAccountFilter}
              onChange={(e) => {
                const v = e.target.value;
                setHistoryAccountFilter(v);
                loadHistoryOnly(v, historyVisibilityFilter, historySearch);
              }}
              className="bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-pink-500"
            >
              <option value="ALL">Tất cả kênh</option>
              {channels.map((c) => (
                <option key={c.id} value={String(c.id)}>
                  #{c.slot_number || c.id} @{c.username || c.id}
                </option>
              ))}
            </select>

            <select
              value={historyVisibilityFilter}
              onChange={(e) => {
                const v = e.target.value;
                setHistoryVisibilityFilter(v);
                loadHistoryOnly(historyAccountFilter, v, historySearch);
              }}
              className="bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-pink-500"
            >
              <option value="ALL">Mọi chế độ</option>
              <option value="PUBLIC">Công khai (PUBLIC)</option>
              <option value="PRIVATE">Riêng tư (PRIVATE)</option>
            </select>

            <input
              type="text"
              value={historySearch}
              onChange={(e) => setHistorySearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") loadHistoryOnly(historyAccountFilter, historyVisibilityFilter, historySearch);
              }}
              placeholder="Tìm tên file .mp4 hoặc caption..."
              className="flex-1 min-w-[200px] bg-slate-900 border border-slate-800 rounded-lg px-3 py-1.5 text-slate-200 focus:outline-none focus:border-pink-500"
            />
            <button
              onClick={() => loadHistoryOnly(historyAccountFilter, historyVisibilityFilter, historySearch)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 font-medium transition"
            >
              Lọc ({history.length})
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400 uppercase font-mono border-b border-slate-800">
                <tr>
                  <th className="p-3 w-16">ID</th>
                  <th className="p-3">Kênh</th>
                  <th className="p-3">File .mp4 &amp; Chữ ký</th>
                  <th className="p-3">Tiêu đề (Caption)</th>
                  <th className="p-3">Nguồn / Ngày</th>
                  <th className="p-3">Chế độ</th>
                  <th className="p-3">Thời gian đăng</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-sans">
                {history.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="p-8 text-center text-slate-500">
                      Chưa có lịch sử bài đăng nào phù hợp bộ lọc.
                    </td>
                  </tr>
                ) : (
                  history.map((h) => (
                    <tr key={h.id} className="hover:bg-slate-800/40 transition">
                      <td className="p-3 font-mono text-slate-500">#{h.id}</td>
                      <td className="p-3">
                        <div className="font-semibold text-white">
                          #{h.slot_number || h.account_id} {h.display_name || h.username}
                        </div>
                        <div className="text-[11px] text-slate-500 font-mono">@{h.username}</div>
                      </td>
                      <td className="p-3 max-w-[230px]">
                        <div className="font-mono text-[11px] text-cyan-300 truncate" title={h.mp4_name || ""}>
                          {h.mp4_name || "(Chưa rõ file)"}
                        </div>
                        <div className="text-[10px] text-slate-500 font-mono mt-0.5">
                          {h.file_size_bytes ? `${(h.file_size_bytes / (1024 * 1024)).toFixed(1)}MB` : "-"}
                          {h.duration_sec ? ` • ${h.duration_sec}s` : ""}
                          {h.original_md5 ? ` • ${String(h.original_md5).slice(0, 8)}` : ""}
                        </div>
                      </td>
                      <td className="p-3 max-w-[280px]">
                        <p className="truncate text-slate-200" title={h.caption}>
                          {h.caption || "(Trống)"}
                        </p>
                      </td>
                      <td className="p-3 font-mono text-[11px] text-slate-400">
                        {h.source_channel ? (
                          <span>{h.source_channel} [{h.clip_date || ""}]</span>
                        ) : (
                          <span>-</span>
                        )}
                      </td>
                      <td className="p-3">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                            h.visibility === "PRIVATE"
                              ? "bg-amber-500/10 text-amber-300 border border-amber-500/20"
                              : "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                          }`}
                        >
                          {h.visibility || "PRIVATE"}
                        </span>
                      </td>
                      <td className="p-3 font-mono text-[11px] text-slate-400">
                        {h.published_at ? new Date(h.published_at).toLocaleString("vi-VN") : "-"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Modal Tiến trình chạy LẦN LƯỢT */}
      {showRunModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-xl overflow-hidden shadow-2xl animate-in fade-in zoom-in-95">
            <div className="p-5 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-pink-500/20 text-pink-400 flex items-center justify-center">
                  <Rocket className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="font-bold text-white text-sm">Tiến trình Đăng Bài (2 Luồng)</h3>
                  <p className="text-xs text-slate-400">
                    {isRunning || !!singlePublishingId
                      ? `Đã xong ${completedCount} / ${Math.max(1, runLogs.length)} kênh (Đang chạy ${activeRunningAccountIds.length} luồng)...`
                      : "Đã hoàn thành toàn bộ hàng đợi!"}
                  </p>
                </div>
              </div>
              {!(isRunning || !!singlePublishingId) && (
                <button
                  onClick={() => setShowRunModal(false)}
                  className="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs"
                >
                  Đóng
                </button>
              )}
            </div>

            {/* Banner Countdown trực tiếp cho từng luồng đang chạy */}
            {activeRunningAccountIds.map((accId) => {
              const st = liveStatuses[String(accId)];
              if (!st) return null;
              const phase = st.extra?.phase ?? st.phase;
              const remainingSec = st.extra?.remaining_seconds ?? st.remaining_seconds;
              const totalSec = st.extra?.total_seconds ?? st.total_seconds;
              const isManualWait = st.state === "AWAITING_MANUAL_POST" || phase === "awaiting_manual_post";
              const isCooldown = st.state === "COOLDOWN_FYP" || phase === "cooldown_fyp";
              if (!isManualWait && !isCooldown) return null;
              return (
                <div key={accId} className={`mx-5 mt-4 p-3.5 rounded-xl border text-xs space-y-2 ${
                  isManualWait
                    ? "bg-amber-950/40 border-amber-500/60 text-amber-100"
                    : "bg-cyan-950/40 border-cyan-500/60 text-cyan-100"
                }`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold">
                      {isManualWait
                        ? `✋ Kênh #${accId}: Đang chờ bạn bấm nút Đăng trên trình duyệt!`
                        : `🧊 Kênh #${accId}: Đang hạ nhiệt lướt FYP (tự đóng browser khi hết)`}
                    </span>
                    {isCooldown && typeof remainingSec === "number" && (
                      <span className="px-2.5 py-0.5 rounded bg-cyan-900 font-mono text-sm font-bold text-cyan-200">
                        ⏱ {formatMMSS(remainingSec)}
                      </span>
                    )}
                  </div>
                  {isCooldown && typeof remainingSec === "number" && typeof totalSec === "number" && totalSec > 0 && (
                    <div className="w-full h-1.5 bg-cyan-950 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-cyan-400 transition-all duration-1000"
                        style={{ width: `${Math.min(100, Math.max(0, ((totalSec - remainingSec) / totalSec) * 100))}%` }}
                      />
                    </div>
                  )}
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] opacity-85">{st.message}</span>
                    {isManualWait ? (
                      <button
                        onClick={async () => {
                          try {
                            await confirmManualPost(accId);
                            toast.info(`Đã xác nhận bấm Đăng cho Kênh #${accId}`);
                          } catch (err: any) {
                            toast.error(err?.message || "Lỗi xác nhận bấm Đăng");
                          }
                        }}
                        className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold shrink-0 transition"
                      >
                        ✓ Tôi đã bấm Đăng xong → Hạ nhiệt FYP
                      </button>
                    ) : (
                      <button
                        onClick={async () => {
                          try {
                            await skipPublishCooldown(accId);
                            toast.info(`Đang bỏ qua hạ nhiệt và đóng trình duyệt Kênh #${accId}`);
                          } catch (err: any) {
                            toast.error(err?.message || "Lỗi bỏ qua hạ nhiệt");
                          }
                        }}
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-cyan-200 border border-cyan-700/60 font-semibold shrink-0 transition"
                      >
                        Đóng browser ngay (Bỏ qua hạ nhiệt)
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            <div className="p-5 space-y-3 max-h-[380px] overflow-y-auto">
              {runLogs.map((log, idx) => (
                <div
                  key={log.id}
                  className={`p-3 rounded-xl border flex items-center justify-between text-xs transition ${
                    log.status === "running"
                      ? "border-pink-500/40 bg-pink-950/20 shadow-md shadow-pink-500/10"
                      : log.status === "success"
                      ? "border-emerald-500/30 bg-emerald-950/10"
                      : log.status === "failed"
                      ? "border-rose-500/30 bg-rose-950/10"
                      : "border-slate-800 bg-slate-950/40 text-slate-500"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-slate-400 w-6">#{idx + 1}</span>
                    <div>
                      <div className="font-semibold text-white">
                        Kênh #{log.id} (@{log.username})
                      </div>
                      <div
                        className={`text-[11px] mt-0.5 ${
                          log.status === "running"
                            ? "text-pink-300"
                            : log.status === "success"
                            ? "text-emerald-300"
                            : log.status === "failed"
                            ? "text-rose-300"
                            : "text-slate-500"
                        }`}
                      >
                        {log.message}
                      </div>
                    </div>
                  </div>

                  <div>
                    {log.status === "running" && (
                      <RefreshCw className="w-4 h-4 text-pink-400 animate-spin" />
                    )}
                    {log.status === "success" && (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                    )}
                    {log.status === "failed" && (
                      <XCircle className="w-4 h-4 text-rose-400" />
                    )}
                    {log.status === "pending" && (
                      <Clock className="w-4 h-4 text-slate-600" />
                    )}
                  </div>
                </div>
              ))}
            </div>

            <div className="p-4 border-t border-slate-800 bg-slate-950/40 flex items-center justify-between text-xs">
              <span className="text-slate-400">
                {isRunning || !!singlePublishingId ? (
                  <span className="flex items-center gap-1.5 text-pink-400">
                    <span className="w-2 h-2 rounded-full bg-pink-500 animate-pulse"></span>
                    Đang thực thi trình duyệt đăng bài...
                  </span>
                ) : (
                  <span className="text-emerald-400 font-medium">Hoàn tất kiểm tra và đăng tải.</span>
                )}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowScreenshots(true)}
                  className="px-3 py-2 bg-slate-800 hover:bg-slate-700 text-pink-300 rounded-lg transition inline-flex items-center gap-1"
                >
                  <Camera className="w-3.5 h-3.5" />
                  Ảnh lỗi
                </button>
                {isRunning && (
                  <button
                    onClick={handleStopBackendBatch}
                    disabled={Boolean(batchMeta.stop_requested)}
                    className="px-3.5 py-2 bg-rose-600 hover:bg-rose-500 disabled:opacity-50 text-white font-bold rounded-lg transition"
                  >
                    {batchMeta.stop_requested ? "Đang dừng..." : "Dừng hàng đợi"}
                  </button>
                )}
                <button
                  onClick={() => setShowRunModal(false)}
                  disabled={Boolean(singlePublishingId)}
                  className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-white rounded-lg transition disabled:opacity-50"
                >
                  {singlePublishingId ? "Vui lòng đợi..." : isRunning ? "Thu gọn chạy nền" : "Đóng cửa sổ"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
      <DiagnosticScreenshotsModal open={showScreenshots} onClose={() => setShowScreenshots(false)} />
    </div>
  );
}
