"use client";

import { useEffect, useRef, useState } from "react";
import { Header } from "@/components/Header";
import { NichesManager } from "@/components/NichesManager";
import { useToast } from "@/components/ToastContext";
import {
  autoMapRootVideoFolder,
  bulkPublishTestVideos,
  clearAccountPosted,
  clearVideoFolderMaps,
  fetchAccountQueuePreview,
  fetchContentOverview,
  publishAccountVideoNow,
  syncPostedFromHistory,
  updateAccountVideoFolder,
} from "@/lib/api";
import {
  CheckCircle2,
  Eye,
  FolderOpen,
  FolderSync,
  ListVideo,
  Lock,
  Pencil,
  Play,
  RefreshCw,
  Rocket,
  RotateCcw,
  Tag,
  Trash2,
  X,
} from "lucide-react";

export default function ContentPage() {
  const toast = useToast();
  const [activeTab, setActiveTab] = useState<"videos" | "niches">("videos");
  const [groupFolderMap, setGroupFolderMap] = useState<Record<number, string>>({
    1: "F:\\Youtube Shorts\\Tiktok_#1",
    2: "F:\\Youtube Shorts\\Tiktok_#2",
  });
  const [activeChannelGroup, setActiveChannelGroup] = useState<number | "ALL">("ALL");
  const [mappingGroup, setMappingGroup] = useState<number | "ALL" | null>(null);
  const [clearingMaps, setClearingMaps] = useState<boolean>(false);
  const [syncingPosted, setSyncingPosted] = useState<boolean>(false);
  const [channels, setChannels] = useState<any[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [mappingLoading, setMappingLoading] = useState<boolean>(false);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [showBrowser, setShowBrowser] = useState<boolean>(true);
  const [skipCooldown, setSkipCooldown] = useState<boolean>(true);
  const [monitor, setMonitor] = useState<"primary" | "secondary">("secondary");
  const [publishingId, setPublishingId] = useState<number | null>(null);
  const [clearingPostedId, setClearingPostedId] = useState<number | null>(null);
  const [bulkPublishing, setBulkPublishing] = useState<boolean>(false);

  // Queue preview modal
  const [previewData, setPreviewData] = useState<any | null>(null);
  const [previewLoading, setPreviewLoading] = useState<boolean>(false);
  const [keepDbHistoryOnClear, setKeepDbHistoryOnClear] = useState<boolean>(true);
  const previewReqIdRef = useRef<number>(0);

  const loadOverview = async () => {
    setLoading(true);
    try {
      const data = await fetchContentOverview();
      setChannels(data.channels || []);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOverview();
  }, []);

  const maxGroupNum = Math.max(
    3,
    ...channels.map((c) => Math.ceil((Number(c.slot_number || c.account_id) || 1) / 10))
  );
  const groupNumbers = Array.from({ length: maxGroupNum }, (_, i) => i + 1);
  const visibleChannels =
    activeChannelGroup === "ALL"
      ? channels
      : channels.filter(
          (c) => Math.ceil((Number(c.slot_number || c.account_id) || 1) / 10) === activeChannelGroup
        );

  const getGroupFolder = (grp: number) =>
    groupFolderMap[grp] ?? `F:\\Youtube Shorts\\Tiktok_#${grp}`;

  const handleMapSingleGroup = async (grp: number) => {
    const path = getGroupFolder(grp).trim();
    if (!path) {
      toast.warning(`Vui lòng nhập đường dẫn thư mục gốc cho Nhóm ${grp}!`);
      return;
    }
    setMappingGroup(grp);
    setMappingLoading(true);
    try {
      const res = await autoMapRootVideoFolder(path, undefined, { group_index: grp });
      toast.success(`Đã Map thành công ${res.mapped_count} kênh cho Nhóm ${grp} từ ${path}`);
      await loadOverview();
    } catch (e: any) {
      toast.error(`Lỗi Map Nhóm ${grp}: ${e.message}`);
    } finally {
      setMappingGroup(null);
      setMappingLoading(false);
    }
  };

  const handleClearAllMaps = async () => {
    const mappedCount = channels.filter((c) => Boolean(c.folder)).length;
    if (mappedCount === 0) {
      toast.info("Hiện chưa có kênh nào đang được map thư mục.");
      return;
    }
    if (
      !confirm(
        `Xác nhận XÓA HẾT MAP thư mục hiện tại của ${mappedCount} kênh?\n\n` +
          `• Chỉ xóa đường dẫn liên kết trong phần mềm để bạn map lại từ đầu.\n` +
          `• KHÔNG xóa bất kỳ file video hay .txt nào trên ổ đĩa của bạn.`
      )
    ) {
      return;
    }
    setClearingMaps(true);
    try {
      const res = await clearVideoFolderMaps();
      toast.success(res.message || `Đã xóa map của ${res.cleared_count} kênh!`);
      await loadOverview();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi khi xóa map hiện tại");
    } finally {
      setClearingMaps(false);
    }
  };

  const handleSyncPostedFromHistory = async () => {
    setSyncingPosted(true);
    try {
      const res = await syncPostedFromHistory();
      toast.success(res.message || `Đã đồng bộ lại ${res.total_marked || 0} clip [POSTED]_ từ Lịch sử!`);
      await loadOverview();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi đồng bộ lại [POSTED]_ từ lịch sử");
    } finally {
      setSyncingPosted(false);
    }
  };

  const handleAutoMap = async () => {
    const payloadFolders: Record<number, string> = {};
    for (const grp of groupNumbers) {
      const p = getGroupFolder(grp).trim();
      if (p) payloadFolders[grp] = p;
    }
    if (Object.keys(payloadFolders).length === 0) {
      toast.warning("Vui lòng nhập ít nhất 1 đường dẫn thư mục gốc!");
      return;
    }
    setMappingGroup("ALL");
    setMappingLoading(true);
    try {
      const res = await autoMapRootVideoFolder(undefined, undefined, { group_folders: payloadFolders });
      toast.success(`Đã Auto-Map thành công ${res.mapped_count} kênh cho ${res.mapped_groups?.length || Object.keys(payloadFolders).length} nhóm!`);
      await loadOverview();
    } catch (e: any) {
      toast.error(`Lỗi Auto-Map: ${e.message}`);
    } finally {
      setMappingGroup(null);
      setMappingLoading(false);
    }
  };

  const handleEditFolder = async (accId: number, currentFolder: string | null) => {
    const nextPath = prompt(`Nhập đường dẫn thư mục chứa clip riêng cho Acc #${accId}:`, currentFolder || "");
    if (!nextPath || !nextPath.trim()) return;
    try {
      await updateAccountVideoFolder(accId, nextPath.trim());
      toast.success(`Đã cập nhật thư mục cho Acc #${accId}`);
      await loadOverview();
    } catch (e: any) {
      toast.error(`Lỗi cập nhật thư mục: ${e.message}`);
    }
  };

  const handleClearAccountPosted = async (accId: number, postedCount: number) => {
    if (
      !confirm(
        `⚠️ Xác nhận GỠ TIỀN TỐ [POSTED]_ cho Acc #${accId}?\n\n` +
          `• Gỡ tiền tố [POSTED]_ của ${postedCount} clip (và .txt) trong thư mục kênh.\n` +
          (keepDbHistoryOnClear
            ? `• Chế độ AN TOÀN: GIỮ NGUYÊN lịch sử chống trùng trong DB (chỉ đổi tên file).\n`
            : `• ⚠️ CẢNH BÁO: XÓA CẢ LỊCH SỬ ĐÃ ĐĂNG TRONG DB (có thể đăng trùng lại clip cũ!).\n`) +
          `• KHÔNG xóa file video gốc trên ổ đĩa.`
      )
    ) {
      return;
    }
    setClearingPostedId(accId);
    try {
      const res = await clearAccountPosted(accId, keepDbHistoryOnClear);
      toast.success(res.message || `Đã xử lý trạng thái Posted cho Acc #${accId}`);
      await loadOverview();
    } catch (e: any) {
      toast.error(e?.message || `Lỗi khi xóa Posted cho Acc #${accId}`);
    } finally {
      setClearingPostedId(null);
    }
  };

  const handleOpenPreview = async (accId: number) => {
    const reqId = ++previewReqIdRef.current;
    setPreviewLoading(true);
    try {
      const data = await fetchAccountQueuePreview(accId, 30);
      if (previewReqIdRef.current === reqId) {
        setPreviewData(data);
      }
    } catch (e: any) {
      if (previewReqIdRef.current === reqId) {
        toast.error(`Lỗi tải hàng đợi: ${e.message}`);
      }
    } finally {
      if (previewReqIdRef.current === reqId) {
        setPreviewLoading(false);
      }
    }
  };

  const handlePublishSingleTest = async (accId: number) => {
    if (!confirm(`Xác nhận đăng TEST 1 clip mới nhất cho Acc #${accId} ở chế độ RIÊNG TƯ (Chỉ mình tôi)?`)) {
      return;
    }
    setPublishingId(accId);
    try {
      const res = await publishAccountVideoNow(accId, {
        privacy_mode: "PRIVATE",
        skip_cooldown: skipCooldown,
        headless: !showBrowser,
        monitor,
      });
      alert(
        `✅ ĐĂNG TEST PRIVATE THÀNH CÔNG CHO ACC #${accId}!\n\n` +
          `• Quyền xem: ${res.visibility}\n` +
          `• Nguồn kênh: ${res.source_channel || "-"}\n` +
          `• Ngày clip: ${res.clip_date || "-"}\n` +
          `• Caption (.txt): ${res.caption_used}\n` +
          `• Đã đánh dấu [POSTED]_: ${res.marked_files?.mp4_path || "OK"}`
      );
      await loadOverview();
    } catch (e: any) {
      alert(`❌ Lỗi đăng clip Acc #${accId}: ${e.message}`);
    } finally {
      setPublishingId(null);
    }
  };

  const handleBulkPublishTest = async () => {
    const targetIds = selectedIds.length > 0 ? selectedIds : channels.filter((c) => c.available_count > 0).map((c) => c.account_id);
    if (targetIds.length === 0) {
      alert("Không có kênh nào có clip khả dụng để chạy test!");
      return;
    }
    if (!confirm(`Chạy ĐĂNG TEST (Chế độ RIÊNG TƯ) 1 clip mới nhất cho ${targetIds.length} kênh đã chọn?`)) {
      return;
    }
    setBulkPublishing(true);
    try {
      const res = await bulkPublishTestVideos({
        account_ids: targetIds,
        privacy_mode: "PRIVATE",
        skip_cooldown: skipCooldown,
        headless: !showBrowser,
        monitor,
        concurrency: 2,
      });
      const failed = (res.results || [])
        .filter((r: any) => !r.success)
        .map((r: any) => `• Acc #${r.account_id}: ${r.error}`)
        .join("\n");
      alert(
        `KẾT QUẢ ĐĂNG TEST HÀNG LOẠT (PRIVATE):\n\n` +
          `• Thành công: ${res.completed}/${res.total}\n` +
          `• Thất bại: ${res.failed}/${res.total}` +
          (failed ? `\n\nChi tiết lỗi:\n${failed}` : "")
      );
      await loadOverview();
    } catch (e: any) {
      alert(`Lỗi đăng hàng loạt: ${e.message}`);
    } finally {
      setBulkPublishing(false);
    }
  };

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const toggleSelectAll = () => {
    const visibleIds = visibleChannels.map((c) => c.account_id);
    const allVisibleSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));
    if (allVisibleSelected) {
      setSelectedIds((prev) => prev.filter((id) => !visibleIds.includes(id)));
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...visibleIds])));
    }
  };

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Kho Nội dung Đa Nguồn & Auto-Upload (Chế độ Riêng tư)"
        description="Tự động ghép cặp .mp4 ↔ .txt, ưu tiên ngày mới nhất qua nhiều nguồn kênh và đánh dấu [POSTED]_ chống trùng"
      />

      <div className="p-6 space-y-6">
        {/* Tabs switching: Kho Video vs Ngách (Niches CRUD) */}
        <div className="flex items-center gap-2 border-b border-slate-800 pb-3">
          <button
            onClick={() => setActiveTab("videos")}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 transition border ${
              activeTab === "videos"
                ? "bg-cyan-600 text-white border-cyan-400 shadow-md shadow-cyan-600/20"
                : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
            }`}
          >
            <FolderOpen className="w-4 h-4" />
            Kho Video theo Kênh ({channels.length})
          </button>
          <button
            onClick={() => setActiveTab("niches")}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 transition border ${
              activeTab === "niches"
                ? "bg-fuchsia-600 text-white border-fuchsia-400 shadow-md shadow-fuchsia-600/20"
                : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
            }`}
          >
            <Tag className="w-4 h-4" />
            Quản lý Ngách (Niches CRUD)
          </button>
        </div>

        {activeTab === "niches" ? (
          <NichesManager />
        ) : (
          <>
        {/* Safe Private Banner */}
        <div className="p-4 rounded-xl border border-amber-500/30 bg-amber-500/10 flex items-center gap-3 text-xs text-amber-200">
          <Lock className="w-5 h-5 text-amber-400 shrink-0" />
          <div>
            <span className="font-bold text-amber-300">CHẾ ĐỘ THỬ NGHIỆM AN TOÀN ĐANG BẬT:</span> Mọi lượt đăng tự động hoặc đăng test đều ép quyền xem về{" "}
            <span className="font-bold underline">Chỉ mình tôi (Private / Only you)</span>. Nếu không chuyển được sang Private, hệ thống sẽ dừng để không đăng Công khai nhầm.
          </div>
        </div>

        {/* Auto-Map & Test Options Bar */}
        <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/50 space-y-4">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 className="text-xs font-bold text-white uppercase tracking-wider flex items-center gap-1.5">
                <FolderOpen className="w-4 h-4 text-cyan-400" />
                Chọn đường dẫn &amp; Map riêng cho từng Nhóm (10 kênh / nhóm)
              </h3>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Bạn có thể bấm <b>Map riêng từng nhóm</b> bất kỳ hoặc bấm <b>Map Tất Cả Các Nhóm</b> cùng lúc.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={handleSyncPostedFromHistory}
                disabled={syncingPosted || mappingLoading}
                className="px-3.5 py-2 rounded-lg bg-emerald-950/70 hover:bg-emerald-900/80 text-emerald-300 border border-emerald-800/60 text-xs font-bold flex items-center justify-center gap-1.5 disabled:opacity-50 transition"
                title="Quét các thư mục đang map và tự động gắn lại [POSTED]_ cho những clip đã có trong Lịch sử đăng bài"
              >
                <CheckCircle2 className={`w-3.5 h-3.5 ${syncingPosted ? "animate-spin" : ""}`} />
                {syncingPosted ? "Đang đồng bộ..." : "Đồng bộ [POSTED]_ từ Lịch sử"}
              </button>
              <button
                onClick={handleClearAllMaps}
                disabled={clearingMaps || mappingLoading}
                className="px-3.5 py-2 rounded-lg bg-rose-950/70 hover:bg-rose-900/80 text-rose-300 border border-rose-800/60 text-xs font-bold flex items-center justify-center gap-1.5 disabled:opacity-50 transition"
                title="Xóa hết đường dẫn thư mục đã map để map lại từ đầu (không xóa file trên ổ đĩa)"
              >
                <Trash2 className="w-3.5 h-3.5" />
                {clearingMaps ? "Đang xóa Map..." : "Xóa hết Map hiện tại"}
              </button>
              <button
                onClick={handleAutoMap}
                disabled={mappingLoading || clearingMaps}
                className="px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-bold flex items-center justify-center gap-2 disabled:opacity-50 transition"
              >
                <FolderSync className={`w-4 h-4 ${mappingGroup === "ALL" ? "animate-spin" : ""}`} />
                {mappingGroup === "ALL" ? "Đang Map tất cả..." : `Map Tất Cả (${groupNumbers.length} Nhóm)`}
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {groupNumbers.map((grp) => {
              const startId = (grp - 1) * 10 + 1;
              const endId = grp * 10;
              const isMappingThis = mappingGroup === grp;
              return (
                <div
                  key={grp}
                  className="p-3 rounded-lg bg-slate-950/70 border border-slate-800 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-cyan-950 text-cyan-300 border border-cyan-800/60 font-mono text-[10px]">
                        Nhóm {grp}
                      </span>
                      <span>Acc #{startId} → #{endId}</span>
                    </label>
                    <button
                      type="button"
                      onClick={() => handleMapSingleGroup(grp)}
                      disabled={mappingLoading}
                      className="px-3 py-1 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-[11px] font-bold flex items-center gap-1 transition"
                    >
                      <FolderSync className={`w-3.5 h-3.5 ${isMappingThis ? "animate-spin" : ""}`} />
                      {isMappingThis ? "Đang Map..." : `Map Nhóm ${grp}`}
                    </button>
                  </div>
                  <input
                    type="text"
                    value={getGroupFolder(grp)}
                    onChange={(e) =>
                      setGroupFolderMap((prev) => ({ ...prev, [grp]: e.target.value }))
                    }
                    placeholder={`F:\\Youtube Shorts\\Tiktok_#${grp}`}
                    className="w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-700 text-white text-xs font-mono focus:outline-none focus:border-cyan-500"
                  />
                </div>
              );
            })}
          </div>

          <div className="flex flex-wrap gap-3 items-center justify-end">

            <button
              onClick={loadOverview}
              disabled={loading}
              className="px-3.5 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold flex items-center justify-center gap-2 transition"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
              Làm mới
            </button>

            <button
              onClick={handleBulkPublishTest}
              disabled={bulkPublishing}
              className="px-4 py-2.5 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-bold flex items-center justify-center gap-2 disabled:opacity-50 transition shadow-lg shadow-pink-600/20"
            >
              <Rocket className="w-4 h-4" />
              {bulkPublishing
                ? "Đang đăng Test..."
                : selectedIds.length > 0
                ? `Đăng Test ${selectedIds.length} Kênh (Private)`
                : "Đăng Test Tất Cả (Private)"}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-6 pt-2 border-t border-slate-800/70 text-xs text-slate-300">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={showBrowser}
                onChange={(e) => setShowBrowser(e.target.checked)}
                className="accent-cyan-500 w-4 h-4 rounded"
              />
              <span>Mở trình duyệt trực quan khi Test</span>
            </label>

            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={skipCooldown}
                onChange={(e) => setSkipCooldown(e.target.checked)}
                className="accent-cyan-500 w-4 h-4 rounded"
              />
              <span>Test nhanh (bỏ qua lướt FYP 3–5 phút sau khi đăng)</span>
            </label>

            <label
              className="flex items-center gap-2 cursor-pointer text-amber-300"
              title="Khi bật: bấm 'Xóa Posted' chỉ gỡ tiền tố [POSTED]_ ở tên file, giữ nguyên chữ ký chống trùng trong DB"
            >
              <input
                type="checkbox"
                checked={keepDbHistoryOnClear}
                onChange={(e) => setKeepDbHistoryOnClear(e.target.checked)}
                className="accent-amber-500 w-4 h-4 rounded"
              />
              <span>Giữ lịch sử chống trùng DB khi gỡ [POSTED]_</span>
            </label>

            <div className="flex items-center gap-2">
              <span className="text-slate-400">Màn hình:</span>
              <select
                value={monitor}
                onChange={(e) => setMonitor(e.target.value as "primary" | "secondary")}
                className="px-2.5 py-1 rounded bg-slate-950 border border-slate-700 text-white text-xs"
              >
                <option value="primary">Màn chính</option>
                <option value="secondary">Màn phụ</option>
              </select>
            </div>
          </div>
        </div>

        {/* Filter nhóm kênh trên bảng */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setActiveChannelGroup("ALL")}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
              activeChannelGroup === "ALL"
                ? "bg-indigo-600 text-white border-indigo-400"
                : "bg-slate-900 text-slate-300 border-slate-800 hover:text-white"
            }`}
          >
            Tất cả ({channels.length})
          </button>
          {groupNumbers.map((grp) => {
            const cnt = channels.filter(
              (c) => Math.ceil((Number(c.slot_number || c.account_id) || 1) / 10) === grp
            ).length;
            return (
              <button
                key={grp}
                onClick={() => setActiveChannelGroup(grp)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
                  activeChannelGroup === grp
                    ? "bg-cyan-600 text-white border-cyan-400"
                    : "bg-slate-900 text-slate-300 border-slate-800 hover:text-white"
                }`}
              >
                Nhóm {grp} (#{(grp - 1) * 10 + 1}–#{grp * 10}) ({cnt})
              </button>
            );
          })}
        </div>

        {/* Channels Table */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="p-3 w-10">
                    <input
                      type="checkbox"
                      checked={visibleChannels.length > 0 && visibleChannels.every((c) => selectedIds.includes(c.account_id))}
                      onChange={toggleSelectAll}
                      className="accent-cyan-500 w-4 h-4"
                    />
                  </th>
                  <th className="p-3">Kênh / Tài khoản</th>
                  <th className="p-3">Thư mục & Nguồn kênh</th>
                  <th className="p-3">Tồn kho / Đã đăng</th>
                  <th className="p-3">Clip tiếp theo (.mp4 ↔ .txt)</th>
                  <th className="p-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-xs">
                {visibleChannels.map((ch) => (
                  <tr key={ch.account_id} className="hover:bg-slate-800/30 transition">
                    <td className="p-3 align-top">
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(ch.account_id)}
                        onChange={() => toggleSelect(ch.account_id)}
                        className="accent-cyan-500 w-4 h-4 mt-1"
                      />
                    </td>
                    <td className="p-3 align-top">
                      <div className="font-semibold text-white">
                        Acc #{ch.account_id} {ch.username ? `(@${ch.username})` : ""}
                      </div>
                      <div className="mt-1 flex items-center gap-1.5">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                            ch.cookie_status === "LIVE" || ch.cookie_status === "VALID"
                              ? "bg-emerald-500/15 text-emerald-400"
                              : "bg-rose-500/15 text-rose-400"
                          }`}
                        >
                          {ch.cookie_status}
                        </span>
                        <span className="text-[10px] text-slate-500">{ch.status}</span>
                      </div>
                    </td>
                    <td className="p-3 align-top max-w-xs">
                      <div className="flex items-center gap-1.5 text-slate-300 font-mono text-[11px] break-all">
                        <span>{ch.folder || "Chưa gán thư mục"}</span>
                        <button
                          onClick={() => handleEditFolder(ch.account_id, ch.folder)}
                          title="Sửa đường dẫn thư mục"
                          className="p-1 text-slate-400 hover:text-cyan-400"
                        >
                          <Pencil className="w-3.5 h-3.5" />
                        </button>
                      </div>
                      {ch.sources?.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap gap-1">
                          {ch.sources.map((src: string, idx: number) => (
                            <span
                              key={src}
                              className="px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 text-[10px]"
                            >
                              {idx + 1}. {src}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="p-3 align-top whitespace-nowrap">
                      <div className="text-emerald-400 font-semibold">
                        Còn lại: {ch.available_count} clip
                      </div>
                      <div className="text-slate-400 text-[11px]">
                        Đã [POSTED]_: {ch.posted_count}
                      </div>
                      {ch.latest_date && (
                        <div className="text-amber-400 text-[10px] mt-0.5">
                          Ngày mới nhất: {ch.latest_date}
                        </div>
                      )}
                    </td>
                    <td className="p-3 align-top max-w-sm">
                      {ch.next_clip ? (
                        <div className="space-y-1">
                          <div className="text-[11px] text-cyan-300 font-semibold">
                            [{ch.next_clip.clip_date} • {ch.next_clip.source_channel}]
                          </div>
                          <div className="text-white text-[11px] line-clamp-1" title={ch.next_clip.mp4_name}>
                            🎬 {ch.next_clip.mp4_name}
                          </div>
                          <div className="text-slate-300 text-[11px] bg-slate-950/70 p-1.5 rounded border border-slate-800 line-clamp-2" title={ch.next_clip.caption_text}>
                            📝 {ch.next_clip.caption_text}
                          </div>
                        </div>
                      ) : (
                        <span className="text-slate-500 text-[11px]">Không có clip khả dụng</span>
                      )}
                    </td>
                    <td className="p-3 align-top text-right whitespace-nowrap space-x-1.5">
                      <button
                        onClick={() => handleClearAccountPosted(ch.account_id, ch.posted_count || 0)}
                        disabled={clearingPostedId === ch.account_id || (!ch.posted_count && !ch.folder)}
                        title="Gỡ tiền tố [POSTED]_ và reset trạng thái đã đăng cho tài khoản này"
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-amber-950/70 hover:bg-amber-900/80 text-amber-300 border border-amber-800/60 text-[11px] font-semibold disabled:opacity-40 transition"
                      >
                        <RotateCcw className={`w-3.5 h-3.5 ${clearingPostedId === ch.account_id ? "animate-spin" : ""}`} />
                        Xóa Posted ({ch.posted_count || 0})
                      </button>
                      <button
                        onClick={() => handleOpenPreview(ch.account_id)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px]"
                      >
                        <Eye className="w-3.5 h-3.5" />
                        Hàng đợi
                      </button>
                      <button
                        onClick={() => handlePublishSingleTest(ch.account_id)}
                        disabled={!ch.next_clip || publishingId === ch.account_id}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-[11px] font-semibold disabled:opacity-40"
                      >
                        <Play className="w-3.5 h-3.5" />
                        {publishingId === ch.account_id ? "Đang đăng..." : "Test Private"}
                      </button>
                    </td>
                  </tr>
                ))}
                {!loading && channels.length === 0 && (
                  <tr>
                    <td colSpan={6} className="p-8 text-center text-slate-500">
                      Chưa có tài khoản nào trong hệ thống.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
          </>
        )}
      </div>

      {/* Queue Preview Modal */}
      {(previewData || previewLoading) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4">
          <div className="w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden flex flex-col max-h-[88vh]">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ListVideo className="w-5 h-5 text-cyan-400" />
                <h3 className="text-sm font-bold text-white">
                  Hàng đợi Ưu tiên Clip {previewData ? `Acc #${previewData.account_id} (@${previewData.username || ""})` : ""}
                </h3>
              </div>
              <button
                onClick={() => {
                  setPreviewData(null);
                  setPreviewLoading(false);
                }}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-2.5 text-xs">
              {previewLoading ? (
                <div className="text-center py-8 text-slate-400">Đang quét hàng đợi...</div>
              ) : previewData?.queue?.length > 0 ? (
                previewData.queue.map((item: any, idx: number) => (
                  <div key={item.mp4_path} className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-cyan-400">
                        #{idx + 1} • Ngày {item.clip_date} • Nguồn: {item.source_channel}
                      </span>
                      <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 flex items-center gap-1">
                        <CheckCircle2 className="w-3 h-3" />
                        Match {item.match_score}
                      </span>
                    </div>
                    <div className="text-white font-medium">🎬 {item.mp4_name}</div>
                    <div className="text-slate-400 text-[11px]">📄 File txt: {item.txt_name || "(Không có .txt, dùng tên video)"}</div>
                    <div className="text-slate-200 bg-slate-900 p-2 rounded border border-slate-800/80">
                      {item.caption_text}
                    </div>
                  </div>
                ))
              ) : (
                <div className="text-center py-8 text-slate-500">Không còn clip nào chưa đăng trong thư mục.</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
