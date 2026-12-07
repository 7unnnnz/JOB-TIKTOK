"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { usePolling } from "@/hooks/usePolling";
import {
  fetchCheckerAccounts,
  createCheckerAccount,
  updateCheckerAccount,
  deleteCheckerAccount,
  openCheckerBrowser,
  saveCloseCheckerBrowser,
  autoLoginChecker,
  scanCheckerFolder,
  startVideoCheck,
  stopVideoCheck,
  fetchCheckerLiveStatus,
  hideAllCheckerVideosPrivate,
} from "@/lib/api";
import {
  ShieldCheck,
  Plus,
  Trash2,
  FolderSearch,
  Play,
  Square,
  KeyRound,
  ExternalLink,
  Save,
  RefreshCw,
  Wifi,
  Film,
  Pencil,
  Globe,
  EyeOff,
} from "lucide-react";

interface CheckerAccount {
  id: number;
  label: string;
  username?: string | null;
  email?: string | null;
  proxy_mode: "DIRECT" | "CUSTOM";
  custom_proxy_display?: string | null;
  cookie_status: string;
  status: string;
  total_checked_videos: number;
  last_checked_at?: string | null;
  notes?: string | null;
}

interface ScannedFile {
  filename: string;
  rel_path?: string;
  subfolder?: string;
  full_path: string;
  size_mb: number;
  has_txt: boolean;
}

export default function VideoCheckerPage() {
  const toast = useToast();
  const [checkers, setCheckers] = useState<CheckerAccount[]>([]);
  const [selectedCheckerId, setSelectedCheckerId] = useState<number | null>(null);
  const [liveStates, setLiveStates] = useState<Record<string, any>>({});
  const [activeManualIds, setActiveManualIds] = useState<number[]>([]);

  // Modal thêm Acc Clone
  const [showAddModal, setShowAddModal] = useState(false);
  const [newLabel, setNewLabel] = useState("Acc Clone 5-7 năm #1");
  const [rawLine, setRawLine] = useState("");
  const [proxyMode, setProxyMode] = useState<"DIRECT" | "CUSTOM">("DIRECT");
  const [customProxyRaw, setCustomProxyRaw] = useState("");
  const [newNotes, setNewNotes] = useState("");
  const [savingAccount, setSavingAccount] = useState(false);

  // Modal sửa Acc Clone
  const [editingChecker, setEditingChecker] = useState<CheckerAccount | null>(null);
  const [editLabel, setEditLabel] = useState("");
  const [editProxyMode, setEditProxyMode] = useState<"DIRECT" | "CUSTOM">("DIRECT");
  const [editCustomProxy, setEditCustomProxy] = useState("");
  const [editNotes, setEditNotes] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);

  // Quét thư mục & Bắt đầu CHECK tối giản
  const DEFAULT_CHECKER_FOLDER = "F:\\Youtube Shorts\\Tiktok_#TEST";
  const [sourceFolder, setSourceFolder] = useState(DEFAULT_CHECKER_FOLDER);
  const [scanning, setScanning] = useState(false);
  const [scannedInfo, setScannedInfo] = useState<{
    folder_path: string;
    pending_count: number;
    posted_count?: number;
    files: ScannedFile[];
  } | null>(null);
  const [selectedFiles, setSelectedFiles] = useState<string[]>([]);
  const [runMode, setRunMode] = useState<"direct_secondary" | "direct_primary" | "headless">("direct_secondary");
  const [startingCheck, setStartingCheck] = useState(false);
  const [busyActionId, setBusyActionId] = useState<number | null>(null);
  const prevLiveStatesRef = useRef<Record<string, any>>({});

  const loadCheckers = useCallback(async () => {
    try {
      const accs = await fetchCheckerAccounts();
      setCheckers(accs);
      if (accs.length > 0) {
        setSelectedCheckerId((prev) =>
          prev && accs.some((a: CheckerAccount) => a.id === prev) ? prev : accs[0].id
        );
      } else {
        setSelectedCheckerId(null);
      }
    } catch (e) {
      console.error("Failed loading checker accounts:", e);
    }
  }, []);

  const loadLiveStatus = useCallback(async () => {
    try {
      const live = await fetchCheckerLiveStatus();
      const nextStates = live.live_states || {};
      const prevStates = prevLiveStatesRef.current;
      const stoppedSome = Object.keys(prevStates).some(
        (k) => prevStates[k]?.state === "CHECKING" && nextStates[k]?.state !== "CHECKING"
      );
      prevLiveStatesRef.current = nextStates;
      setLiveStates(nextStates);
      setActiveManualIds(live.active_manual_ids || []);
      if (stoppedSome) {
        loadCheckers();
      }
    } catch {
      // ignore
    }
  }, [loadCheckers]);

  const scanFolderPath = useCallback(async (folderPath: string, silent: boolean = false) => {
    const clean = folderPath.trim();
    if (!clean) {
      if (!silent) toast.warning("Vui lòng nhập đường dẫn thư mục chứa clip cần CHECK!");
      return;
    }
    setScanning(true);
    try {
      const res = await scanCheckerFolder(clean);
      setScannedInfo(res);
      setSelectedFiles((res.files || []).map((f: ScannedFile) => f.rel_path || f.filename));
      if (!silent) {
        toast.info(`Đã quét thấy ${res.pending_count} clip chờ đăng trong thư mục.`);
      }
    } catch (err: any) {
      if (!silent) toast.error(err?.message || "Lỗi quét thư mục!");
    } finally {
      setScanning(false);
    }
  }, [toast]);

  useEffect(() => {
    loadCheckers();
    loadLiveStatus();
    scanFolderPath(DEFAULT_CHECKER_FOLDER, true);
  }, [loadCheckers, loadLiveStatus, scanFolderPath]);

  usePolling(loadLiveStatus, 2500, true);

  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingAccount(true);
    try {
      await createCheckerAccount({
        label: newLabel.trim() || "Acc Clone 5-7 năm",
        raw_account_line: rawLine.trim() || undefined,
        proxy_mode: proxyMode,
        custom_proxy_raw: proxyMode === "CUSTOM" ? customProxyRaw.trim() : undefined,
        notes: newNotes.trim() || undefined,
      });
      toast.success("Đã thêm tài khoản Clone CHECK!");
      setShowAddModal(false);
      setRawLine("");
      setCustomProxyRaw("");
      setNewNotes("");
      await loadCheckers();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi thêm tài khoản Clone!");
    } finally {
      setSavingAccount(false);
    }
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingChecker) return;
    setSavingEdit(true);
    try {
      await updateCheckerAccount(editingChecker.id, {
        label: editLabel.trim() || editingChecker.label,
        proxy_mode: editProxyMode,
        custom_proxy_raw:
          editProxyMode === "CUSTOM" && editCustomProxy.trim()
            ? editCustomProxy.trim()
            : undefined,
        notes: editNotes.trim(),
      });
      toast.success("Đã cập nhật Acc Clone!");
      setEditingChecker(null);
      await loadCheckers();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi cập nhật Acc Clone!");
    } finally {
      setSavingEdit(false);
    }
  };

  const handleScanFolder = async () => {
    await scanFolderPath(sourceFolder, false);
  };

  const handleStartCheck = async () => {
    if (!selectedCheckerId) {
      toast.warning("Vui lòng chọn hoặc thêm 1 Tài khoản Clone CHECK ở mục 1.");
      return;
    }
    if (!sourceFolder.trim()) {
      toast.warning("Vui lòng nhập đường dẫn thư mục video và bấm Quét Thư Mục.");
      return;
    }
    const allSelected =
      scannedInfo && scannedInfo.files.length > 0 && selectedFiles.length === scannedInfo.files.length;
    if (scannedInfo && scannedInfo.files.length > 0 && selectedFiles.length === 0) {
      toast.warning("Vui lòng tích chọn ít nhất 1 clip để đăng!");
      return;
    }
    const targetList = allSelected || !scannedInfo ? undefined : selectedFiles;

    setStartingCheck(true);
    try {
      const res = await startVideoCheck({
        checker_account_id: selectedCheckerId,
        source_folder: sourceFolder.trim(),
        selected_files: targetList,
        publish_only: true,
        interval_min_seconds: 60,
        interval_max_seconds: 120,
        use_ffmpeg_render: false,
        enable_stage1_checks: false,
        auto_delete_after_check: false,
        move_files_to_folders: false,
        headless: runMode === "headless",
        monitor: runMode === "direct_primary" ? "primary" : "secondary",
      });
      toast.success(res.message || "Đã bắt đầu đăng công khai các clip!");
      await loadCheckers();
      await loadLiveStatus();
    } catch (err: any) {
      toast.error(err?.message || "Không thể bắt đầu CHECK!");
    } finally {
      setStartingCheck(false);
    }
  };

  const activeMonitor = runMode === "direct_primary" ? "primary" : "secondary";
  const selectedLive = selectedCheckerId ? liveStates[String(selectedCheckerId)] : null;
  const selectedCheckerObj = checkers.find((c) => c.id === selectedCheckerId) || null;
  const isSelectedRunning = selectedLive
    ? selectedLive.state === "CHECKING"
    : selectedCheckerObj?.status === "CHECKING";

  return (
    <div className="min-h-screen bg-slate-950 text-slate-200">
      <Header title="CHECK Video Reup (Acc Clone)" />

      <div className="p-6 max-w-5xl mx-auto space-y-6">
        {/* 1. TÀI KHOẢN CLONE CHECK (5–7 NĂM TUỔI) */}
        <section className="rounded-xl bg-slate-900/90 border border-slate-800 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-white flex items-center gap-2">
                <ShieldCheck className="w-5 h-5 text-pink-500" />
                1. Tài khoản Clone CHECK (5–7 năm tuổi)
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Tách biệt hoàn toàn với 20 kênh chính — dùng IP mạng thật (DIRECT) hoặc Proxy riêng.
              </p>
            </div>
            <button
              onClick={() => setShowAddModal(true)}
              className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-bold shadow-md shadow-pink-600/20 transition"
            >
              <Plus className="w-4 h-4" /> Thêm Acc Clone CHECK
            </button>
          </div>

          {checkers.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
              Chưa có tài khoản Clone nào. Bấm <b>&quot;Thêm Acc Clone CHECK&quot;</b> để nạp nick.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {checkers.map((chk) => {
                const isSelected = selectedCheckerId === chk.id;
                const live = liveStates[String(chk.id)];
                const isRunning = live ? live.state === "CHECKING" : chk.status === "CHECKING";
                const isManualOpen = activeManualIds.includes(chk.id);

                return (
                  <div
                    key={chk.id}
                    onClick={() => setSelectedCheckerId(chk.id)}
                    className={`cursor-pointer rounded-xl border p-4 transition space-y-3 ${
                      isSelected
                        ? "border-pink-500/80 bg-pink-950/15 shadow-lg shadow-pink-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-bold text-white text-sm">{chk.label}</span>
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                              chk.cookie_status === "LIVE"
                                ? "bg-emerald-950 text-emerald-400 border border-emerald-800/60"
                                : chk.cookie_status === "EXPIRED"
                                ? "bg-rose-950 text-rose-400 border border-rose-800/60"
                                : "bg-slate-800 text-slate-400"
                            }`}
                          >
                            {chk.cookie_status}
                          </span>
                        </div>
                        <div className="text-xs text-slate-400 font-mono mt-1">
                          {chk.username ? `@${chk.username}` : "Chưa có @username"}{" "}
                          {chk.email ? `• ${chk.email}` : ""}
                        </div>
                      </div>

                      <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                        <button
                          onClick={() => {
                            setEditingChecker(chk);
                            setEditLabel(chk.label);
                            setEditProxyMode(chk.proxy_mode);
                            setEditCustomProxy("");
                            setEditNotes(chk.notes || "");
                          }}
                          className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-white"
                          title="Sửa cấu hình Proxy / Nhãn"
                        >
                          <Pencil className="w-3.5 h-3.5" />
                        </button>
                        <button
                          onClick={async () => {
                            if (!confirm(`Xóa tài khoản Clone "${chk.label}"?`)) return;
                            await deleteCheckerAccount(chk.id);
                            await loadCheckers();
                          }}
                          className="p-1.5 rounded-lg hover:bg-rose-950/70 text-slate-400 hover:text-rose-400"
                          title="Xóa Acc Clone"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-[11px]">
                      {chk.proxy_mode === "DIRECT" ? (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-sky-950/70 text-sky-300 border border-sky-800/50">
                          <Wifi className="w-3 h-3" /> Mạng Thật (Direct IP)
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-950/70 text-amber-300 border border-amber-800/50">
                          <Globe className="w-3 h-3" /> {chk.custom_proxy_display || "Custom Proxy"}
                        </span>
                      )}
                      <span className="text-slate-500">
                        Đã đăng test: <b className="text-slate-300">{chk.total_checked_videos}</b> clip
                      </span>
                    </div>

                    {live?.message && (
                      <div
                        className={`text-[11px] px-2.5 py-1.5 rounded-lg border ${
                          isRunning
                            ? "bg-amber-950/40 border-amber-800/60 text-amber-300"
                            : live.state === "ERROR"
                            ? "bg-rose-950/40 border-rose-800/60 text-rose-300"
                            : "bg-slate-900 border-slate-800 text-slate-400"
                        }`}
                      >
                        {live.message}
                      </div>
                    )}

                    <div className="flex flex-wrap gap-2 pt-1" onClick={(e) => e.stopPropagation()}>
                      <button
                        disabled={busyActionId === chk.id || isRunning}
                        onClick={async () => {
                          setBusyActionId(chk.id);
                          try {
                            const res = await autoLoginChecker(chk.id, runMode === "headless", activeMonitor);
                            toast.success(res.message || "Hoàn tất Auto Login");
                            await loadCheckers();
                          } catch (err: any) {
                            toast.error(err?.message || "Lỗi Auto Login!");
                          } finally {
                            setBusyActionId(null);
                          }
                        }}
                        className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-indigo-600/90 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold transition"
                      >
                        <KeyRound className="w-3.5 h-3.5" /> Auto Login
                      </button>

                      {!isManualOpen ? (
                        <button
                          disabled={busyActionId === chk.id || isRunning}
                          onClick={async () => {
                            setBusyActionId(chk.id);
                            try {
                              await openCheckerBrowser(chk.id, activeMonitor);
                              toast.info(`Đã mở trình duyệt Acc Clone #${chk.id}`);
                              await loadLiveStatus();
                            } catch (err: any) {
                              toast.error(err?.message || "Lỗi mở trình duyệt!");
                            } finally {
                              setBusyActionId(null);
                            }
                          }}
                          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 text-xs font-semibold border border-slate-700 transition"
                          title="Mở trình duyệt để đăng nhập thủ công bằng QR / SĐT rồi bấm Lưu Cookie"
                        >
                          <ExternalLink className="w-3.5 h-3.5" /> Mở trình duyệt (QR/Tay)
                        </button>
                      ) : (
                        <button
                          disabled={busyActionId === chk.id}
                          onClick={async () => {
                            setBusyActionId(chk.id);
                            try {
                              const res = await saveCloseCheckerBrowser(chk.id);
                              toast.success(res.message || "Đã lưu cookie!");
                              await loadCheckers();
                              await loadLiveStatus();
                            } catch (err: any) {
                              toast.error(err?.message || "Lỗi lưu cookie!");
                            } finally {
                              setBusyActionId(null);
                            }
                          }}
                          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition"
                        >
                          <Save className="w-3.5 h-3.5" /> Lưu Cookie & Đóng
                        </button>
                      )}

                      <button
                        disabled={busyActionId === chk.id || isRunning}
                        onClick={async () => {
                          if (
                            !confirm(
                              `Ẩn toàn bộ clip Công khai trên "${chk.label}" sang Riêng tư (Chỉ mình tôi)?`
                            )
                          ) {
                            return;
                          }
                          setBusyActionId(chk.id);
                          try {
                            const res = await hideAllCheckerVideosPrivate(
                              chk.id,
                              runMode === "headless",
                              activeMonitor
                            );
                            toast.info(res.message || "Đã bắt đầu ẩn riêng tư full clip!");
                            await loadCheckers();
                            await loadLiveStatus();
                          } catch (err: any) {
                            toast.error(err?.message || "Lỗi ẩn riêng tư full clip!");
                          } finally {
                            setBusyActionId(null);
                          }
                        }}
                        className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-amber-700/80 hover:bg-amber-600 disabled:opacity-50 text-white text-xs font-semibold transition"
                        title="Quét toàn bộ TikTok Studio Content của Acc Clone và chuyển tất cả clip Công khai sang Riêng tư"
                      >
                        <EyeOff className="w-3.5 h-3.5" /> Ẩn riêng tư full clip
                      </button>

                      {isRunning && (
                        <button
                          onClick={async () => {
                            await stopVideoCheck(chk.id);
                            await loadCheckers();
                            await loadLiveStatus();
                          }}
                          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold transition"
                        >
                          <Square className="w-3 h-3 fill-current" /> Dừng CHECK
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* 2. QUÉT THƯ MỤC & BẮT ĐẦU CHECK (ĐĂNG CÔNG KHAI, GIÃN CÁCH 1–2 PHÚT) */}
        <section className="rounded-xl bg-slate-900/90 border border-slate-800 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-white flex items-center gap-2">
                <FolderSearch className="w-5 h-5 text-cyan-400" />
                2. Quét Thư Mục & Bắt Đầu CHECK
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Tự động đăng <b>Công khai</b> toàn bộ clip trong thư mục lên Acc Clone đang chọn (giãn cách <b>1–2 phút/clip</b>, tự đánh dấu <code>[POSTED]_</code>).
              </p>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">Hiển thị:</span>
              <select
                value={runMode}
                onChange={(e) => setRunMode(e.target.value as any)}
                className="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-white text-xs focus:outline-none focus:border-pink-500"
              >
                <option value="direct_secondary">Màn hình phụ</option>
                <option value="direct_primary">Màn hình chính</option>
                <option value="headless">Chạy ngầm</option>
              </select>
            </div>
          </div>

          <div className="flex flex-col md:flex-row gap-3">
            <input
              type="text"
              value={sourceFolder}
              onChange={(e) => setSourceFolder(e.target.value)}
              placeholder="F:\Youtube Shorts\Tiktok_#TEST"
              className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3.5 py-2.5 text-sm text-white font-mono focus:outline-none focus:border-pink-500"
            />
            <button
              onClick={handleScanFolder}
              disabled={scanning}
              className="flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white text-xs font-bold transition"
            >
              <RefreshCw className={`w-4 h-4 ${scanning ? "animate-spin" : ""}`} />
              Quét Thư Mục
            </button>
          </div>

          {/* Tiến độ đăng trực tiếp: Thư mục nào • Tổng clip • Progress */}
          {selectedLive && (isSelectedRunning || selectedLive.total > 0) && (
            <div
              className={`rounded-xl border p-4 space-y-2.5 ${
                isSelectedRunning
                  ? "bg-amber-950/25 border-amber-500/40"
                  : selectedLive.state === "ERROR"
                  ? "bg-rose-950/25 border-rose-500/40"
                  : "bg-emerald-950/25 border-emerald-500/40"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="space-y-0.5">
                  <div className="font-bold text-white flex items-center gap-2">
                    {isSelectedRunning && <RefreshCw className="w-3.5 h-3.5 text-amber-400 animate-spin" />}
                    <span>
                      Tiến độ đăng:{" "}
                      <span className="font-mono text-amber-300">
                        {selectedLive.current_index ?? 0}/{selectedLive.total ?? scannedInfo?.pending_count ?? 0}
                      </span>{" "}
                      clip ({selectedLive.progress ?? 0}%)
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-300 font-mono">
                    Thư mục: <span className="text-cyan-300">{selectedLive.source_folder || scannedInfo?.folder_path || sourceFolder}</span>
                  </div>
                  {selectedLive.current_file && (
                    <div className="text-[11px] text-slate-400 font-mono">
                      Clip hiện tại: <span className="text-white">{selectedLive.current_file}</span>
                    </div>
                  )}
                </div>

                {isSelectedRunning && selectedCheckerId && (
                  <button
                    onClick={async () => {
                      await stopVideoCheck(selectedCheckerId);
                      await loadCheckers();
                      await loadLiveStatus();
                    }}
                    className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold flex items-center gap-1.5 transition"
                  >
                    <Square className="w-3 h-3 fill-current" /> Dừng CHECK
                  </button>
                )}
              </div>

              <div className="w-full h-2 rounded-full bg-slate-900 overflow-hidden border border-slate-800">
                <div
                  className={`h-full transition-all duration-500 ${
                    isSelectedRunning
                      ? "bg-gradient-to-r from-amber-500 to-pink-500"
                      : selectedLive.state === "ERROR"
                      ? "bg-rose-500"
                      : "bg-emerald-500"
                  }`}
                  style={{ width: `${Math.min(100, Math.max(0, Number(selectedLive.progress || 0)))}%` }}
                />
              </div>

              {selectedLive.message && (
                <div className="text-[11px] font-mono text-slate-200">{selectedLive.message}</div>
              )}
            </div>
          )}

          {scannedInfo && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <span className="px-2.5 py-1 rounded bg-slate-800 text-slate-200 font-mono">
                  Chờ đăng: <b>{scannedInfo.pending_count}</b> clip
                </span>
                {(scannedInfo.posted_count ?? 0) > 0 && (
                  <span className="px-2.5 py-1 rounded bg-emerald-950/70 text-emerald-400 border border-emerald-800/50 font-mono">
                    Đã đăng ([POSTED]_): <b>{scannedInfo.posted_count}</b> clip
                  </span>
                )}
                {scannedInfo.files.length > 0 && (
                  <button
                    onClick={() =>
                      setSelectedFiles(
                        selectedFiles.length === scannedInfo.files.length
                          ? []
                          : scannedInfo.files.map((f) => f.rel_path || f.filename)
                      )
                    }
                    className="ml-auto text-pink-400 hover:text-pink-300 underline"
                  >
                    {selectedFiles.length === scannedInfo.files.length ? "Bỏ chọn tất cả" : "Chọn tất cả"}
                  </button>
                )}
              </div>

              <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/70 divide-y divide-slate-800/60">
                {scannedInfo.files.length === 0 ? (
                  <div className="p-4 text-center text-xs text-slate-500">
                    Không còn clip nào chưa đăng trong thư mục này.
                  </div>
                ) : (
                  scannedInfo.files.map((f) => {
                    const key = f.rel_path || f.filename;
                    const checked = selectedFiles.includes(key);
                    return (
                      <label
                        key={key}
                        className="flex items-center gap-3 px-3 py-2 text-xs hover:bg-slate-900/60 cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            if (e.target.checked) setSelectedFiles((prev) => [...prev, key]);
                            else setSelectedFiles((prev) => prev.filter((x) => x !== key));
                          }}
                          className="w-4 h-4 rounded border-slate-700 bg-slate-900 text-pink-500"
                        />
                        <Film className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        <span className="text-slate-200 font-mono truncate flex-1" title={key}>
                          {f.subfolder ? (
                            <>
                              <span className="text-cyan-400/90">{f.subfolder}\</span>
                              {f.filename}
                            </>
                          ) : (
                            f.filename
                          )}
                        </span>
                        {f.has_txt && (
                          <span className="px-1.5 py-0.5 rounded bg-indigo-950 text-indigo-300 text-[10px]">
                            + .txt
                          </span>
                        )}
                        <span className="text-slate-500 font-mono shrink-0">{f.size_mb} MB</span>
                      </label>
                    );
                  })
                )}
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800">
            <div className="text-xs text-slate-400">
              {selectedCheckerId ? (
                <span>
                  Acc đang chọn:{" "}
                  <b className="text-pink-400">
                    {checkers.find((c) => c.id === selectedCheckerId)?.label || `#${selectedCheckerId}`}
                  </b>
                  {" • "}
                  Chế độ: <b className="text-emerald-400">Công khai (Public)</b>
                  {" • "}
                  Giãn cách: <b className="text-cyan-300">1–2 phút/clip</b>
                </span>
              ) : (
                <span className="text-amber-400">Hãy chọn hoặc thêm Acc Clone CHECK ở mục 1.</span>
              )}
            </div>

            <button
              onClick={handleStartCheck}
              disabled={startingCheck || isSelectedRunning || !selectedCheckerId}
              className="flex items-center gap-2 px-6 py-2.5 rounded-xl bg-gradient-to-r from-pink-600 to-rose-600 hover:from-pink-500 hover:to-rose-500 disabled:opacity-50 text-white text-sm font-bold shadow-lg shadow-pink-600/20 transition"
            >
              <Play className="w-4 h-4 fill-current" />
              {startingCheck
                ? "Đang khởi chạy..."
                : isSelectedRunning
                ? "Đang đăng..."
                : `Bắt đầu CHECK${scannedInfo ? ` (${selectedFiles.length} clip)` : ""}`}
            </button>
          </div>
        </section>
      </div>

      {/* MODAL THÊM ACC CLONE */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateAccount}
            className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-lg p-5 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-bold text-white">Thêm Tài khoản Clone CHECK (5–7 năm)</h3>

            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">Tên gợi nhớ</label>
                <input
                  type="text"
                  value={newLabel}
                  onChange={(e) => setNewLabel(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white"
                  required
                />
              </div>

              <div>
                <label className="block text-slate-400 mb-1">
                  Chuỗi Acc nhanh (tùy chọn — bỏ trống nếu đăng nhập QR/Tay)
                </label>
                <input
                  type="text"
                  value={rawLine}
                  onChange={(e) => setRawLine(e.target.value)}
                  placeholder="username|password|2fa hoặc username|password|email|email_pass|2fa"
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white font-mono"
                />
              </div>

              <div>
                <label className="block text-slate-400 mb-1">Chế độ mạng (Proxy)</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setProxyMode("DIRECT")}
                    className={`py-2 px-3 rounded-lg border font-semibold ${
                      proxyMode === "DIRECT"
                        ? "border-sky-500 bg-sky-950/40 text-sky-300"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    Mạng Thật (Direct IP)
                  </button>
                  <button
                    type="button"
                    onClick={() => setProxyMode("CUSTOM")}
                    className={`py-2 px-3 rounded-lg border font-semibold ${
                      proxyMode === "CUSTOM"
                        ? "border-amber-500 bg-amber-950/40 text-amber-300"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    Proxy riêng (IP riêng)
                  </button>
                </div>
              </div>

              {proxyMode === "CUSTOM" && (
                <div>
                  <label className="block text-slate-400 mb-1">Nhập chuỗi Proxy riêng</label>
                  <input
                    type="text"
                    value={customProxyRaw}
                    onChange={(e) => setCustomProxyRaw(e.target.value)}
                    placeholder="host:port:user:pass hoặc http://user:pass@host:port"
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white font-mono"
                    required
                  />
                </div>
              )}

              <div>
                <label className="block text-slate-400 mb-1">Ghi chú (tùy chọn)</label>
                <input
                  type="text"
                  value={newNotes}
                  onChange={(e) => setNewNotes(e.target.value)}
                  placeholder="Ví dụ: Acc clone 2019, đã bật 2FA..."
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                onClick={() => setShowAddModal(false)}
                className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-300"
              >
                Hủy
              </button>
              <button
                type="submit"
                disabled={savingAccount}
                className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {savingAccount ? "Đang tạo..." : "Lưu Acc Clone"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* MODAL SỬA ACC CLONE */}
      {editingChecker && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
          <form
            onSubmit={handleSaveEdit}
            className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-md p-5 space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-bold text-white">Sửa Acc Clone #{editingChecker.id}</h3>

            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">Tên gợi nhớ</label>
                <input
                  type="text"
                  value={editLabel}
                  onChange={(e) => setEditLabel(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Chế độ mạng (Proxy)</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setEditProxyMode("DIRECT")}
                    className={`py-2 px-3 rounded-lg border font-semibold ${
                      editProxyMode === "DIRECT"
                        ? "border-sky-500 bg-sky-950/40 text-sky-300"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    Mạng Thật (Direct)
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditProxyMode("CUSTOM")}
                    className={`py-2 px-3 rounded-lg border font-semibold ${
                      editProxyMode === "CUSTOM"
                        ? "border-amber-500 bg-amber-950/40 text-amber-300"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    Proxy riêng
                  </button>
                </div>
              </div>

              {editProxyMode === "CUSTOM" && (
                <div>
                  <label className="block text-slate-400 mb-1">
                    Proxy mới (để trống nếu giữ nguyên Proxy cũ)
                  </label>
                  <input
                    type="text"
                    value={editCustomProxy}
                    onChange={(e) => setEditCustomProxy(e.target.value)}
                    placeholder="host:port:user:pass"
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white font-mono"
                  />
                </div>
              )}

              <div>
                <label className="block text-slate-400 mb-1">Ghi chú</label>
                <input
                  type="text"
                  value={editNotes}
                  onChange={(e) => setEditNotes(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                onClick={() => setEditingChecker(null)}
                className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-300"
              >
                Hủy
              </button>
              <button
                type="submit"
                disabled={savingEdit}
                className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {savingEdit ? "Đang lưu..." : "Cập nhật"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
