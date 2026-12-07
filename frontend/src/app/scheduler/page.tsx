"use client";

import { useEffect, useRef, useState } from "react";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { ProxyRhythmWidget } from "@/components/ProxyRhythmWidget";
import { DiagnosticScreenshotsModal } from "@/components/DiagnosticScreenshotsModal";
import { usePolling } from "@/hooks/usePolling";
import {
  cancelScheduledJob,
  fetchSchedulerStatus,
  scheduleUploadShift,
  toggleDailyAutoSchedule,
} from "@/lib/api";
import { CalendarClock, Camera, Clock, Globe, Lock, Play, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";

export default function SchedulerPage() {
  const toast = useToast();
  const [statusData, setStatusData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [creating, setCreating] = useState<boolean>(false);
  const [showScreenshots, setShowScreenshots] = useState<boolean>(false);
  const initializedPrivacyRef = useRef<boolean>(false);

  const [shift, setShift] = useState<"lunch" | "evening" | "custom" | "immediate_test">("lunch");
  const [startTime, setStartTime] = useState<string>("11:15");
  const [endTime, setEndTime] = useState<string>("13:15");
  const [jitterMinutes, setJitterMinutes] = useState<number>(15);
  const [privacyMode, setPrivacyMode] = useState<"PUBLIC" | "PRIVATE">("PUBLIC");
  const [onlyReady, setOnlyReady] = useState<boolean>(true);
  const [staggerMinutes, setStaggerMinutes] = useState<number>(90);
  const [skipCooldown, setSkipCooldown] = useState<boolean>(false);

  const loadStatus = async (silent: boolean = false) => {
    if (!silent) setLoading(true);
    try {
      const data = await fetchSchedulerStatus();
      setStatusData(data);
      if (!initializedPrivacyRef.current && data?.auto_upload_privacy_mode) {
        const mode = String(data.auto_upload_privacy_mode).toUpperCase();
        if (mode === "PUBLIC" || mode === "PRIVATE") {
          setPrivacyMode(mode);
        }
        initializedPrivacyRef.current = true;
      }
    } catch (e: any) {
      if (!silent) toast.error(e?.message || "Không thể tải trạng thái lịch đăng");
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadStatus(false);
  }, []);

  usePolling(() => loadStatus(true), 8000, true, false);

  const handleCreateSchedule = async () => {
    setCreating(true);
    try {
      const res = await scheduleUploadShift({
        shift,
        start_time: shift === "custom" ? startTime : undefined,
        end_time: shift === "custom" ? endTime : undefined,
        jitter_minutes: jitterMinutes,
        privacy_mode: privacyMode,
        skip_cooldown: skipCooldown,
        only_ready: onlyReady,
        stagger_proxy_groups_minutes: staggerMinutes,
      });
      toast.success(
        `Đã lập lịch ${res.scheduled_count} kênh (${res.privacy_mode}, ${res.window}, giãn đợt Proxy ${staggerMinutes}p)!`
      );
      await loadStatus();
    } catch (e: any) {
      toast.error(`Lỗi khi lên lịch: ${e.message}`);
    } finally {
      setCreating(false);
    }
  };

  const handleToggleDaily = async () => {
    const next = !statusData?.daily_auto_enabled;
    try {
      await toggleDailyAutoSchedule(next, privacyMode);
      toast.success(next ? `Đã BẬT tự động lập lịch 00:05 hằng ngày (${privacyMode})` : "Đã TẮT tự động lập lịch hằng ngày");
      await loadStatus();
    } catch (e: any) {
      toast.error(`Lỗi bật/tắt tự động hằng ngày: ${e.message}`);
    }
  };

  const handleCancelJob = async (jobId: number) => {
    if (!confirm(`Hủy job #${jobId}?`)) return;
    try {
      await cancelScheduledJob(jobId);
      toast.info(`Đã hủy job #${jobId}`);
      await loadStatus();
    } catch (e: any) {
      toast.error(e?.message || `Không thể hủy job #${jobId}`);
    }
  };

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Lịch Tự Động & Hàng đợi Job (Auto-Scheduler v2.0)"
        description="Tự động lập lịch cho nhóm READY, giãn đợt 90 phút giữa các kênh trùng Proxy, đăng 100% không cần can thiệp + Hạ nhiệt FYP & tự khôi phục sau khi restart"
        onRefresh={loadStatus}
      />

      <div className="p-6 space-y-6">
        <div
          className={`p-4 rounded-xl border flex flex-wrap items-center justify-between gap-3 text-xs ${
            privacyMode === "PUBLIC"
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
              : "border-amber-500/30 bg-amber-500/10 text-amber-200"
          }`}
        >
          <div className="flex items-center gap-2.5">
            {privacyMode === "PUBLIC" ? (
              <Globe className="w-5 h-5 text-emerald-400 shrink-0" />
            ) : (
              <Lock className="w-5 h-5 text-amber-400 shrink-0" />
            )}
            <span>
              Auto-Scheduler v2.0 đang chạy chế độ{" "}
              <strong className={privacyMode === "PUBLIC" ? "text-emerald-300" : "text-amber-300"}>
                {privacyMode === "PUBLIC" ? "CÔNG KHAI (PUBLIC)" : "RIÊNG TƯ (PRIVATE)"}
              </strong>{" "}
              • Tự động bấm Đăng 100% + Lướt FYP hạ nhiệt • Chống đụng Proxy cùng lúc (lệch {staggerMinutes} phút/đợt) • Tự khôi phục Job <code>PENDING</code> khi restart Backend.
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-slate-300">Tự động lên lịch 00:05 hằng ngày:</span>
            <button
              onClick={handleToggleDaily}
              className={`px-3 py-1.5 rounded-lg font-bold transition ${
                statusData?.daily_auto_enabled
                  ? "bg-emerald-600 hover:bg-emerald-500 text-white"
                  : "bg-slate-800 hover:bg-slate-700 text-slate-400"
              }`}
            >
              {statusData?.daily_auto_enabled ? "ĐANG BẬT (AUTO)" : "ĐANG TẮT"}
            </button>
          </div>
        </div>

        {/* Realtime Proxy Rhythm Widget */}
        <ProxyRhythmWidget />

        {/* Create Schedule Card */}
        <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-sm font-semibold text-white flex items-center gap-2">
              <CalendarClock className="w-4 h-4 text-pink-500" />
              Lên Lịch Đăng Clip Tự Động Theo Ca (Rải Giờ + Chia Đợt Proxy)
            </h3>
            <div className="flex items-center gap-2">
              <div className="flex items-center bg-slate-950 border border-slate-700 rounded-lg p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setPrivacyMode("PUBLIC")}
                  className={`px-3 py-1 rounded-md font-semibold transition ${
                    privacyMode === "PUBLIC"
                      ? "bg-emerald-600 text-white shadow"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🌐 Công khai (PUBLIC)
                </button>
                <button
                  type="button"
                  onClick={() => setPrivacyMode("PRIVATE")}
                  className={`px-3 py-1 rounded-md font-semibold transition ${
                    privacyMode === "PRIVATE"
                      ? "bg-amber-600 text-white shadow"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🔒 Riêng tư (PRIVATE)
                </button>
              </div>
              <button
                type="button"
                onClick={() => setShowScreenshots(true)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-pink-300 flex items-center gap-1.5"
                title="Xem ảnh chụp chẩn đoán khi Upload Studio gặp lỗi"
              >
                <Camera className="w-3.5 h-3.5" />
                Ảnh chụp lỗi
              </button>
              <button
                onClick={() => loadStatus(false)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
                Làm mới
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-4 gap-4 text-xs">
            <div>
              <label className="text-slate-300 block mb-1">Chọn Ca Đăng:</label>
              <select
                value={shift}
                onChange={(e) => setShift(e.target.value as any)}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white"
              >
                <option value="lunch">Ca Trưa ({statusData?.default_shifts?.lunch || "11:15 - 13:15"})</option>
                <option value="evening">Ca Tối ({statusData?.default_shifts?.evening || "18:30 - 21:30"})</option>
                <option value="custom">Khung giờ tùy chỉnh</option>
                <option value="immediate_test">Hẹn Test ngay (sau 15s–2p)</option>
              </select>
            </div>

            {shift === "custom" && (
              <>
                <div>
                  <label className="text-slate-300 block mb-1">Từ giờ:</label>
                  <input
                    type="time"
                    value={startTime}
                    onChange={(e) => setStartTime(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white"
                  />
                </div>
                <div>
                  <label className="text-slate-300 block mb-1">Đến giờ:</label>
                  <input
                    type="time"
                    value={endTime}
                    onChange={(e) => setEndTime(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white"
                  />
                </div>
              </>
            )}

            <div>
              <label className="text-slate-300 block mb-1">Random Jitter (± phút):</label>
              <input
                type="number"
                min={0}
                max={60}
                value={jitterMinutes}
                onChange={(e) => setJitterMinutes(Math.max(0, Number(e.target.value) || 0))}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white font-mono"
              />
            </div>

            <div>
              <label className="text-slate-300 block mb-1">Giãn đợt trùng Proxy (phút):</label>
              <input
                type="number"
                min={0}
                max={240}
                value={staggerMinutes}
                onChange={(e) => setStaggerMinutes(Math.max(0, Number(e.target.value) || 0))}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white font-mono"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-slate-800/80 text-xs">
            <div className="flex flex-wrap items-center gap-6">
              <label className="flex items-center gap-2 text-emerald-300 font-medium cursor-pointer">
                <input
                  type="checkbox"
                  checked={onlyReady}
                  onChange={(e) => setOnlyReady(e.target.checked)}
                  className="accent-emerald-500 w-4 h-4 rounded"
                />
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <span>Chỉ lập lịch nhóm Sẵn sàng (READY)</span>
              </label>

              <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={skipCooldown}
                  onChange={(e) => setSkipCooldown(e.target.checked)}
                  className="accent-cyan-500 w-4 h-4 rounded"
                />
                <span>Bỏ qua lướt FYP hạ nhiệt 3–5p sau đăng</span>
              </label>
            </div>

            <button
              onClick={handleCreateSchedule}
              disabled={creating}
              className="px-5 py-2.5 rounded-lg bg-gradient-to-r from-pink-600 to-rose-600 hover:from-pink-500 hover:to-rose-500 text-white text-xs font-bold flex items-center gap-2 disabled:opacity-50 shadow-md shadow-pink-600/20"
            >
              <Play className="w-4 h-4" />
              {creating ? "Đang nạp vào APScheduler..." : `Tạo Lịch Đăng Tự Động (${privacyMode})`}
            </button>
          </div>
        </div>

        {/* Jobs Table */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
          <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2">
              <Clock className="w-4 h-4 text-cyan-400" />
              Hàng đợi &amp; Nhật ký Job Tự động ({statusData?.jobs?.length || 0})
            </h3>
            <span className="text-[11px] text-slate-400 font-mono">
              APScheduler Active Jobs: {statusData?.apscheduler_jobs?.length || 0}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-[11px] text-slate-400 uppercase">
                  <th className="p-3">Job</th>
                  <th className="p-3">Kênh &amp; Đợt Proxy</th>
                  <th className="p-3">Giờ hẹn</th>
                  <th className="p-3">Trạng thái</th>
                  <th className="p-3">Chi tiết (.txt / Nguồn / Lỗi)</th>
                  <th className="p-3 text-right">Hành động</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {(statusData?.jobs || []).map((j: any) => (
                  <tr key={j.id} className="hover:bg-slate-800/30">
                    <td className="p-3 font-mono text-slate-300">#{j.id}</td>
                    <td className="p-3">
                      <span className="font-semibold text-white">Acc #{j.account_id}</span>
                      {typeof j.payload?.proxy_wave === "number" && (
                        <span
                          className={`ml-2 px-1.5 py-0.5 rounded text-[10px] font-mono font-bold ${
                            j.payload.proxy_wave <= 1
                              ? "bg-sky-950 text-sky-300 border border-sky-800/60"
                              : "bg-violet-950 text-violet-300 border border-violet-800/60"
                          }`}
                        >
                          Đợt {j.payload.proxy_wave}
                        </span>
                      )}
                    </td>
                    <td className="p-3 text-slate-300 font-mono">
                      {j.scheduled_at ? new Date(j.scheduled_at).toLocaleString("vi-VN") : "-"}
                    </td>
                    <td className="p-3">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          j.status === "SUCCESS"
                            ? "bg-emerald-500/15 text-emerald-400"
                            : j.status === "PENDING"
                            ? "bg-cyan-500/15 text-cyan-300"
                            : j.status === "RUNNING"
                            ? "bg-amber-500/15 text-amber-300"
                            : "bg-rose-500/15 text-rose-400"
                        }`}
                      >
                        {j.status}
                      </span>
                    </td>
                    <td className="p-3 max-w-md text-slate-300">
                      {j.error_message ? (
                        <span className="text-rose-400">{j.error_message}</span>
                      ) : (
                        <span>
                          <span
                            className={`px-1.5 py-0.5 mr-1.5 rounded text-[10px] font-mono font-bold ${
                              (j.payload?.privacy_mode || "PUBLIC") === "PUBLIC"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-amber-500/15 text-amber-300"
                            }`}
                          >
                            {j.payload?.privacy_mode || "PUBLIC"}
                          </span>
                          {j.payload?.caption_used || j.payload?.shift || "Đang chờ tới giờ..."}
                        </span>
                      )}
                    </td>
                    <td className="p-3 text-right">
                      {j.status === "PENDING" && (
                        <button
                          onClick={() => handleCancelJob(j.id)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 text-[11px]"
                        >
                          <Trash2 className="w-3 h-3" />
                          Hủy
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
                {(statusData?.jobs || []).length === 0 && (
                  <tr>
                    <td colSpan={6} className="p-8 text-center text-slate-500">
                      Chưa có job đăng bài nào được lên lịch.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <DiagnosticScreenshotsModal open={showScreenshots} onClose={() => setShowScreenshots(false)} />
    </div>
  );
}
