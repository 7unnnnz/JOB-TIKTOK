"use client";

import { useEffect, useState, useRef } from "react";
import Link from "next/link";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import {
  fetchAnalyticsReport,
  fetchHidePrivateStatus,
  scanChannelAnalytics,
  setAccountReadinessGroup,
  stopHideVideosPrivate,
  triggerHideVideosPrivate,
} from "@/lib/api";
import { usePolling } from "@/hooks/usePolling";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  Flame,
  Heart,
  ListVideo,
  RefreshCw,
  Search,
  ShieldAlert,
  Square,
  TrendingUp,
  Users,
  X,
} from "lucide-react";

export default function AnalyticsPage() {
  const toast = useToast();
  const [report, setReport] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [headless, setHeadless] = useState<boolean>(true); // Mặc định chạy Ngầm cho nhanh
  const [monitor, setMonitor] = useState<"secondary" | "primary">("secondary");

  // Scan progress state
  const [isScanningAll, setIsScanningAll] = useState<boolean>(false);
  const [scanningId, setScanningId] = useState<number | null>(null);
  const [scanProgress, setScanProgress] = useState<{ current: number; total: number }>({ current: 0, total: 0 });
  const stopScanRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);

  // Modal chi tiết video của 1 kênh + chọn clip ẩn riêng tư thủ công
  const [selectedChannel, setSelectedChannel] = useState<any | null>(null);
  const [selectedVideoTitles, setSelectedVideoTitles] = useState<string[]>([]);
  const [hideStatus, setHideStatus] = useState<any>(null);
  const [startingHide, setStartingHide] = useState<boolean>(false);

  const loadReport = async () => {
    setLoading(true);
    try {
      const data = await fetchAnalyticsReport();
      if (!mountedRef.current) return;
      setReport(data);
      setSelectedChannel((prev: any) =>
        prev ? (data?.channels || []).find((c: any) => c.id === prev.id) || prev : null
      );
    } catch (e) {
      console.error(e);
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  };

  const pollHideStatus = async () => {
    try {
      const st = await fetchHidePrivateStatus();
      if (mountedRef.current) setHideStatus(st);
    } catch {
      // ignore transient error
    }
  };

  usePolling(pollHideStatus, 3000, Boolean(hideStatus?.running), false);

  useEffect(() => {
    mountedRef.current = true;
    loadReport();
    pollHideStatus();
    return () => {
      mountedRef.current = false;
      stopScanRef.current = true;
    };
  }, []);

  const openChannelModal = (channel: any) => {
    setSelectedChannel(channel);
    setSelectedVideoTitles([]);
  };

  const toggleVideoTitle = (title: string) => {
    if (!title) return;
    setSelectedVideoTitles((prev) =>
      prev.includes(title) ? prev.filter((t) => t !== title) : [...prev, title]
    );
  };

  const handleHideSelectedManual = async () => {
    if (!selectedChannel || selectedVideoTitles.length === 0) {
      toast.warning("Vui lòng tích chọn ít nhất 1 video công khai cần ẩn riêng tư.");
      return;
    }
    if (
      !confirm(
        `Chuyển ${selectedVideoTitles.length} video đã chọn của Kênh #${selectedChannel.slot_number || selectedChannel.id} sang chế độ Riêng tư (Private)?`
      )
    ) {
      return;
    }
    setStartingHide(true);
    try {
      const res = await triggerHideVideosPrivate({
        account_id: selectedChannel.id,
        mode: "manual",
        selected_titles: selectedVideoTitles,
        monitor,
      });
      toast.success(res?.message || `Đã khởi chạy ẩn ${selectedVideoTitles.length} clip sang Private!`);
      setSelectedVideoTitles([]);
      await pollHideStatus();
    } catch (err: any) {
      toast.error(err?.message || "Không thể kích hoạt ẩn clip riêng tư");
    } finally {
      if (mountedRef.current) setStartingHide(false);
    }
  };

  const handleStopHide = async () => {
    try {
      await stopHideVideosPrivate();
      toast.info("Đã gửi lệnh dừng tiến trình ẩn clip riêng tư.");
      await pollHideStatus();
    } catch (err: any) {
      toast.error(err?.message || "Không thể dừng tiến trình ẩn clip");
    }
  };

  const handleScanSingle = async (accountId: number) => {
    if (isScanningAll || scanningId) return;
    setScanningId(accountId);
    try {
      await scanChannelAnalytics(accountId, headless, monitor);
      toast.success(`Đã quét xong dữ liệu view live Kênh #${accountId}`);
      await loadReport();
    } catch (e: any) {
      toast.error(`Lỗi quét Kênh #${accountId}: ${e.message}`);
    } finally {
      setScanningId(null);
    }
  };

  const handleMoveToWarmup = async (accountId: number) => {
    try {
      await setAccountReadinessGroup(accountId, "WARMUP");
      toast.warning(`Đã chuyển Kênh #${accountId} về nhóm WARMUP để nuôi lại!`);
      await loadReport();
    } catch (e: any) {
      toast.error(e?.message || `Không thể chuyển nhóm Kênh #${accountId}`);
    }
  };

  const handleScanAll = async () => {
    const channels = report?.channels || [];
    if (channels.length === 0) return;

    setIsScanningAll(true);
    stopScanRef.current = false;
    setScanProgress({ current: 0, total: channels.length });

    for (let i = 0; i < channels.length; i++) {
      if (stopScanRef.current || !mountedRef.current) break;
      const ch = channels[i];
      setScanningId(ch.id);
      setScanProgress({ current: i + 1, total: channels.length });

      try {
        await scanChannelAnalytics(ch.id, headless, monitor);
        if (mountedRef.current) await loadReport();
      } catch (e) {
        console.error(`Error scanning #${ch.id}:`, e);
      }
    }

    if (mountedRef.current) {
      setScanningId(null);
      setIsScanningAll(false);
    }
  };

  const handleStopScan = () => {
    stopScanRef.current = true;
  };

  const channels = report?.channels || [];
  const summary = report?.summary || {};
  const diagnostics = report?.diagnostics || [];

  const renderStatusBadge = (code: string, label: string) => {
    switch (code) {
      case "VIRAL":
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 inline-flex items-center gap-1">
            <Flame className="w-3.5 h-3.5" /> {label}
          </span>
        );
      case "GOOD":
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-sky-500/15 text-sky-400 border border-sky-500/30 inline-flex items-center gap-1">
            <TrendingUp className="w-3.5 h-3.5" /> {label}
          </span>
        );
      case "LOW":
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30 inline-flex items-center gap-1">
            <Eye className="w-3.5 h-3.5" /> {label}
          </span>
        );
      case "ZERO_VIEW":
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-rose-500/15 text-rose-400 border border-rose-500/30 inline-flex items-center gap-1">
            <AlertTriangle className="w-3.5 h-3.5" /> 0 view
          </span>
        );
      case "ERROR":
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-rose-950/60 text-rose-300 border border-rose-700/40">
            Lỗi quét
          </span>
        );
      default:
        return (
          <span className="px-2.5 py-1 rounded-full text-[11px] font-mono bg-slate-800 text-slate-400">
            {label || "Chưa quét"}
          </span>
        );
    }
  };

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Thống kê & Check View Live (TikTok Studio)"
        description="Quét trực tiếp lượt xem thực tế từng video từ TikTok Studio, tự động chẩn đoán nguyên nhân 0 view và cảnh báo Proxy bẩn"
        onRefresh={loadReport}
      />

      <div className="p-6 space-y-6">
        {/* Summary Cards */}
        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium flex items-center justify-between">
              <span>Kênh đã có View</span>
              <TrendingUp className="w-4 h-4 text-emerald-400" />
            </div>
            <div className="text-2xl font-bold text-emerald-400 mt-1">
              {summary.channels_with_views ?? 0} / {summary.total_channels ?? 0}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">Đang phân phối đề xuất</div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium flex items-center justify-between">
              <span>Kênh bị 0 View</span>
              <AlertTriangle className="w-4 h-4 text-rose-400" />
            </div>
            <div className="text-2xl font-bold text-rose-400 mt-1">
              {summary.channels_zero_views ?? 0} kênh
            </div>
            <div className="text-[11px] text-slate-500 mt-1">Cần kiểm tra Proxy / Render / FYP</div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium flex items-center justify-between">
              <span>Tổng Lượt Xem Quét Được</span>
              <Eye className="w-4 h-4 text-sky-400" />
            </div>
            <div className="text-2xl font-bold text-white mt-1">
              {(summary.total_views ?? 0).toLocaleString("vi-VN")}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">Tính trên các bài Công khai</div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl">
            <div className="text-xs text-slate-400 font-medium flex items-center justify-between">
              <span>Tổng Tim Toàn Dàn Kênh</span>
              <Heart className="w-4 h-4 text-pink-400" />
            </div>
            <div className="text-2xl font-bold text-pink-400 mt-1">
              {(summary.total_likes ?? 0).toLocaleString("vi-VN")}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">Cập nhật từ Profile & Studio</div>
          </div>
        </div>

        {/* Control Toolbar */}
        <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-300 font-medium">Chế độ quét:</span>
              <div className="flex items-center bg-slate-950 border border-slate-700 rounded-lg p-0.5 text-xs">
                <button
                  onClick={() => setHeadless(true)}
                  className={`px-3 py-1.5 rounded-md font-medium transition ${
                    headless ? "bg-indigo-600 text-white shadow" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  🕶️ Ngầm (Nhanh)
                </button>
                <button
                  onClick={() => setHeadless(false)}
                  className={`px-3 py-1.5 rounded-md font-medium transition ${
                    !headless ? "bg-emerald-600 text-white shadow" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  👁️ Trực tiếp
                </button>
              </div>
            </div>

            {!headless && (
              <select
                value={monitor}
                onChange={(e) => setMonitor(e.target.value as "secondary" | "primary")}
                className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none"
              >
                <option value="secondary">🖥️ Màn hình phụ</option>
                <option value="primary">💻 Màn hình chính</option>
              </select>
            )}

            {isScanningAll && (
              <div className="flex items-center gap-2 text-xs text-pink-400 font-mono bg-pink-500/10 px-3 py-1.5 rounded-lg border border-pink-500/20">
                <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                <span>
                  Đang quét Kênh {scanProgress.current}/{scanProgress.total} (Acc #{scanningId})...
                </span>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2">
            {isScanningAll && (
              <button
                onClick={handleStopScan}
                className="px-4 py-2 bg-amber-600 hover:bg-amber-500 text-white font-bold text-xs rounded-xl flex items-center gap-1.5 transition"
              >
                <Square className="w-3.5 h-3.5 fill-current" />
                <span>Dừng quét</span>
              </button>
            )}
            <button
              onClick={handleScanAll}
              disabled={isScanningAll || channels.length === 0}
              className="px-5 py-2.5 bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 hover:from-pink-500 hover:to-amber-500 text-white font-bold text-xs rounded-xl shadow-lg shadow-pink-600/25 flex items-center gap-2 transition disabled:opacity-50"
            >
              <Search className="w-4 h-4" />
              <span>📊 QUÉT VIEW LIVE TẤT CẢ ({channels.length} KÊNH)</span>
            </button>
          </div>
        </div>

        {/* Chẩn đoán & Cảnh báo Tự động */}
        {diagnostics.length > 0 && (
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2.5">
            <h2 className="text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2 mb-1">
              <ShieldAlert className="w-4 h-4 text-amber-400" />
              Phân tích & Chẩn đoán Tự động (Proxy / Shadowban)
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {diagnostics.map((d: any, idx: number) => (
                <div
                  key={idx}
                  className={`p-3 rounded-xl border text-xs flex items-start gap-2.5 ${
                    d.level === "danger"
                      ? "border-rose-500/30 bg-rose-950/20 text-rose-200"
                      : d.level === "warning"
                      ? "border-amber-500/30 bg-amber-950/20 text-amber-200"
                      : "border-emerald-500/30 bg-emerald-950/20 text-emerald-200"
                  }`}
                >
                  {d.level === "danger" ? (
                    <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                  ) : d.level === "warning" ? (
                    <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                  )}
                  <div className="flex-1">
                    <div className="font-bold">{d.title}</div>
                    <div className="text-[11px] opacity-85 mt-0.5">{d.detail}</div>
                    {d.level !== "success" && (
                      <div className="mt-2 flex items-center gap-2">
                        <Link
                          href="/proxies"
                          className="px-2 py-0.5 rounded bg-slate-900/80 hover:bg-slate-800 border border-slate-700 text-[10px] font-semibold text-sky-300 transition"
                        >
                          Kiểm tra Proxy →
                        </Link>
                        <Link
                          href="/accounts"
                          className="px-2 py-0.5 rounded bg-slate-900/80 hover:bg-slate-800 border border-slate-700 text-[10px] font-semibold text-amber-300 transition"
                        >
                          Mở Quản lý Kênh →
                        </Link>
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Bảng Báo cáo 10 Kênh */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-sm">
          <div className="p-4 border-b border-slate-800 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-pink-400" />
              Báo cáo View Live Từng Kênh (TikTok Studio)
            </h2>
            <span className="text-xs text-slate-400">
              Bấm vào nút <strong>Chi tiết</strong> để xem danh sách toàn bộ video của kênh
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400 uppercase font-mono border-b border-slate-800">
                <tr>
                  <th className="p-3">Kênh</th>
                  <th className="p-3">Proxy VN</th>
                  <th className="p-3">Video Mới Nhất</th>
                  <th className="p-3">Video Trước Đó</th>
                  <th className="p-3">Follow | Tim</th>
                  <th className="p-3">Đánh giá</th>
                  <th className="p-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {channels.map((c: any) => {
                  const isScanningThis = scanningId === c.id;
                  const latest = c.latest_video;
                  const prev = c.prev_video;

                  return (
                    <tr
                      key={c.id}
                      className={`hover:bg-slate-800/40 transition ${
                        isScanningThis ? "bg-pink-950/15" : ""
                      }`}
                    >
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
                              <span>#{c.slot_number || c.id} {c.display_name}</span>
                              <ExternalLink className="w-3 h-3 opacity-0 group-hover/link:opacity-100 text-pink-400 transition-opacity" />
                            </div>
                            <div className="text-[11px] text-pink-400/90 group-hover/link:underline font-mono">
                              @{String(c.username).replace(/^@/, "")}
                            </div>
                          </a>
                        ) : (
                          <>
                            <div className="font-semibold text-white">#{c.slot_number || c.id} {c.display_name}</div>
                            <div className="text-[11px] text-slate-500 font-mono">Chưa có username</div>
                          </>
                        )}
                        {c.scanned_at && (
                          <div className="text-[10px] text-slate-500 mt-0.5">
                            Quét: {new Date(c.scanned_at).toLocaleTimeString("vi-VN")}
                          </div>
                        )}
                      </td>
                      <td className="p-3 font-mono text-[11px] text-slate-300">
                        {c.proxy ? (
                          <span>#{c.proxy_id} ({c.proxy})</span>
                        ) : (
                          <span className="text-slate-500">Chưa gán</span>
                        )}
                      </td>
                      <td className="p-3 max-w-[240px]">
                        {latest ? (
                          <div>
                            <div className="font-bold text-white flex items-center gap-2">
                              <span className={(latest.views ?? 0) > 0 ? "text-emerald-400" : "text-slate-400"}>
                                {(latest.views ?? 0).toLocaleString("vi-VN")} view
                              </span>
                              <span className="text-pink-400 font-normal">({latest.likes ?? 0} tim)</span>
                            </div>
                            <div className="text-[11px] text-slate-400 truncate" title={latest.title}>
                              {latest.title}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {latest.created_at} • {latest.visibility}
                            </div>
                            {latest.is_restricted && (
                              <span className="inline-block mt-1 px-1.5 py-0.5 rounded bg-rose-950 text-rose-300 border border-rose-700/70 text-[10px] font-bold">
                                ⚠️ {latest.restriction_reason || "Hạn chế hiển thị"}
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td className="p-3 max-w-[240px]">
                        {prev ? (
                          <div>
                            <div className="font-bold text-white flex items-center gap-2">
                              <span className={(prev.views ?? 0) > 0 ? "text-emerald-400" : "text-slate-400"}>
                                {(prev.views ?? 0).toLocaleString("vi-VN")} view
                              </span>
                              <span className="text-pink-400 font-normal">({prev.likes ?? 0} tim)</span>
                            </div>
                            <div className="text-[11px] text-slate-400 truncate" title={prev.title}>
                              {prev.title}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {prev.created_at} • {prev.visibility}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td className="p-3 font-mono">
                        <div className="flex items-center gap-3">
                          <span className="text-sky-400 flex items-center gap-1">
                            <Users className="w-3 h-3" /> {(c.followers ?? 0).toLocaleString("vi-VN")}
                          </span>
                          <span className="text-pink-400 flex items-center gap-1">
                            <Heart className="w-3 h-3" /> {(c.likes ?? 0).toLocaleString("vi-VN")}
                          </span>
                        </div>
                      </td>
                      <td className="p-3">
                        {isScanningThis ? (
                          <span className="text-pink-400 flex items-center gap-1 font-mono">
                            <RefreshCw className="w-3.5 h-3.5 animate-spin" /> Đang quét...
                          </span>
                        ) : c.error ? (
                          <span className="text-rose-400 text-[11px]" title={c.error}>
                            {c.error.slice(0, 40)}...
                          </span>
                        ) : (
                          <div className="space-y-1">
                            {renderStatusBadge(c.status_code, c.status_label)}
                            {(c.restricted_count || 0) > 0 && (
                              <div className="text-[10px] font-bold text-rose-300 bg-rose-950/70 border border-rose-800/60 px-2 py-0.5 rounded w-fit">
                                ⚠️ {(c.unoriginal_count || 0) > 0 ? "Dính Nguyên Tác" : "Hạn chế hiển thị"} ({c.restricted_count})
                              </div>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="p-3 text-right space-x-2 whitespace-nowrap">
                        {c.status_code === "ZERO_VIEW" && (
                          <button
                            onClick={() => handleMoveToWarmup(c.id)}
                            className="px-2.5 py-1 bg-amber-950/70 hover:bg-amber-900 text-amber-300 border border-amber-700/60 rounded-lg text-xs transition"
                            title="Chuyển kênh 0 view này về nhóm WARMUP để nuôi lại"
                          >
                            Về WARMUP
                          </button>
                        )}
                        <button
                          onClick={() => openChannelModal(c)}
                          disabled={!c.videos || c.videos.length === 0}
                          className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg text-xs transition disabled:opacity-40 inline-flex items-center gap-1"
                        >
                          <ListVideo className="w-3 h-3" /> Chi tiết ({c.videos?.length || 0})
                        </button>
                        <button
                          onClick={() => handleScanSingle(c.id)}
                          disabled={isScanningAll || isScanningThis}
                          className="px-2.5 py-1 bg-indigo-600/80 hover:bg-indigo-500 text-white rounded-lg text-xs transition disabled:opacity-40"
                        >
                          {isScanningThis ? "..." : "Quét lại"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Modal Chi tiết Video của 1 Kênh */}
      {selectedChannel && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-3xl overflow-hidden shadow-2xl">
            <div className="p-4 border-b border-slate-800 flex items-center justify-between">
              <div>
                <h3 className="font-bold text-white text-sm flex items-center gap-1.5 flex-wrap">
                  <span>
                    Danh sách Video trên TikTok Studio — Kênh #{selectedChannel.slot_number || selectedChannel.id}
                  </span>
                  {selectedChannel.username && (
                    <a
                      href={`https://www.tiktok.com/@${encodeURIComponent(String(selectedChannel.username).replace(/^@/, ""))}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-pink-400 hover:underline inline-flex items-center gap-1 font-mono"
                      title="Mở kênh trên TikTok"
                    >
                      (@{String(selectedChannel.username).replace(/^@/, "")})
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Proxy: {selectedChannel.proxy || "Chưa gán"} • Tổng views public: {(selectedChannel.total_views || 0).toLocaleString("vi-VN")}
                </p>
              </div>
              <button
                onClick={() => setSelectedChannel(null)}
                className="p-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="px-4 py-2.5 border-b border-slate-800 bg-slate-950/60 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const pubTitles = (selectedChannel.videos || [])
                      .filter((v: any) => v.is_public && v.title)
                      .map((v: any) => String(v.title));
                    setSelectedVideoTitles(pubTitles);
                  }}
                  className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200"
                >
                  Chọn tất cả bài Công khai
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedVideoTitles([])}
                  className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-400"
                >
                  Bỏ chọn
                </button>
                {hideStatus?.running && (
                  <span className="inline-flex items-center gap-1.5 text-amber-300 font-mono">
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    {hideStatus.current_message || "Đang ẩn clip riêng tư..."}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                {hideStatus?.running && (
                  <button
                    type="button"
                    onClick={handleStopHide}
                    className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-bold"
                  >
                    Dừng ẩn
                  </button>
                )}
                <button
                  type="button"
                  onClick={handleHideSelectedManual}
                  disabled={startingHide || Boolean(hideStatus?.running) || selectedVideoTitles.length === 0}
                  className="px-3.5 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 disabled:opacity-40 text-white font-bold inline-flex items-center gap-1.5"
                >
                  <EyeOff className="w-3.5 h-3.5" />
                  <span>Ẩn {selectedVideoTitles.length} clip đã chọn (Private)</span>
                </button>
              </div>
            </div>

            <div className="p-4 max-h-[450px] overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-950/60 text-slate-400 uppercase font-mono border-b border-slate-800">
                  <tr>
                    <th className="p-2.5 w-8 text-center">Chọn</th>
                    <th className="p-2.5">Thời lượng</th>
                    <th className="p-2.5">Tiêu đề</th>
                    <th className="p-2.5">Ngày đăng</th>
                    <th className="p-2.5">Quyền xem</th>
                    <th className="p-2.5 text-right">View</th>
                    <th className="p-2.5 text-right">Tim</th>
                    <th className="p-2.5 text-right">Cmt</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {(selectedChannel.videos || []).map((v: any, idx: number) => {
                    const titleStr = String(v.title || "");
                    const checked = Boolean(titleStr) && selectedVideoTitles.includes(titleStr);
                    return (
                      <tr key={idx} className={`hover:bg-slate-800/40 ${checked ? "bg-amber-950/20" : ""}`}>
                        <td className="p-2.5 text-center">
                          <input
                            type="checkbox"
                            disabled={!v.is_public || !titleStr}
                            checked={checked}
                            onChange={() => toggleVideoTitle(titleStr)}
                            className="rounded border-slate-700 accent-amber-500 cursor-pointer disabled:opacity-30"
                          />
                        </td>
                        <td className="p-2.5 font-mono text-slate-400">{v.duration || "-"}</td>
                        <td className="p-2.5 max-w-[260px]">
                          <p className="truncate text-slate-200" title={v.title}>{v.title}</p>
                        </td>
                        <td className="p-2.5 text-slate-400">{v.created_at}</td>
                        <td className="p-2.5">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-mono ${
                              v.is_public
                                ? "bg-emerald-500/10 text-emerald-400"
                                : "bg-amber-500/10 text-amber-300"
                            }`}
                          >
                            {v.visibility}
                          </span>
                        </td>
                        <td className="p-2.5 text-right font-bold text-white">{(v.views ?? 0).toLocaleString("vi-VN")}</td>
                        <td className="p-2.5 text-right text-pink-400">{(v.likes ?? 0).toLocaleString("vi-VN")}</td>
                        <td className="p-2.5 text-right text-slate-400">{v.comments ?? 0}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
