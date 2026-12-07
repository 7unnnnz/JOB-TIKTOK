"use client";

import React, { useState, useEffect } from "react";

export interface ActionConfig {
  mode: "direct" | "background";
  monitor: "primary" | "secondary";
  tileGrid: boolean;
  concurrency: number;
  continuous?: boolean;
  videoCount?: number;
  updateAvatar?: boolean;
  updateBio?: boolean;
  onlyMissing?: boolean;
  avatarSourceMode?: "folder" | "ai";
  avatarFolderPath?: string;
  aiAvatarPrompt?: string;
}

interface ActionExecutionModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  actionType: "fyp" | "relogin" | "profile_deep" | "status_check" | "setup_profile" | "scrape_stats" | "bulk_open" | "custom";
  targetCount: number;
  targetAccountNames?: string[];
  activeWindowsCount?: number;
  isLoading?: boolean;
  onConfirm: (config: ActionConfig) => Promise<void> | void;
}

const PREF_KEY = "tiktok_action_preferences";

export default function ActionExecutionModal({
  isOpen,
  onClose,
  title,
  actionType,
  targetCount,
  targetAccountNames,
  activeWindowsCount = 0,
  isLoading = false,
  onConfirm,
}: ActionExecutionModalProps) {
  const isBulkOpen = actionType === "bulk_open";
  const hasActiveWindows = activeWindowsCount > 0;

  const [mode, setMode] = useState<"direct" | "background">("direct");
  const [monitor, setMonitor] = useState<"primary" | "secondary">("secondary");
  const [tileGrid, setTileGrid] = useState<boolean>(true);
  const [concurrency, setConcurrency] = useState<number>(
    targetCount > 1 ? Math.min(actionType === "fyp" ? 4 : 3, targetCount) : 1
  );

  // FYP specific options
  const [continuous, setContinuous] = useState<boolean>(true);
  const [videoCount, setVideoCount] = useState<number>(15);

  // Setup profile specific options (Mặc định không đổi bio theo yêu cầu)
  const [updateAvatar, setUpdateAvatar] = useState<boolean>(true);
  const [updateBio, setUpdateBio] = useState<boolean>(false);
  const [onlyMissing, setOnlyMissing] = useState<boolean>(false);
  const [avatarSourceMode, setAvatarSourceMode] = useState<"folder" | "ai">("folder");
  const [avatarFolderPath, setAvatarFolderPath] = useState<string>("");
  const [aiAvatarPrompt, setAiAvatarPrompt] = useState<string>("");

  // Load preferences from localStorage on mount
  useEffect(() => {
    try {
      const saved = localStorage.getItem(PREF_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed.mode && (parsed.mode === "direct" || parsed.mode === "background")) {
          setMode(parsed.mode);
        }
        if (parsed.monitor && (parsed.monitor === "primary" || parsed.monitor === "secondary")) {
          setMonitor(parsed.monitor);
        }
        if (typeof parsed.tileGrid === "boolean") {
          setTileGrid(parsed.tileGrid);
        }
        if (typeof parsed.concurrency === "number") {
          const minC = actionType === "fyp" && targetCount > 1 ? Math.min(2, targetCount) : 1;
          const maxC =
            targetCount > 1
              ? Math.min(actionType === "fyp" ? 4 : actionType === "status_check" ? 5 : 10, targetCount)
              : 1;
          setConcurrency(Math.max(minC, Math.min(parsed.concurrency, maxC)));
        }
        if (typeof parsed.continuous === "boolean") {
          setContinuous(parsed.continuous);
        }
        if (typeof parsed.videoCount === "number") {
          setVideoCount(parsed.videoCount);
        }
        if (typeof parsed.updateAvatar === "boolean") {
          setUpdateAvatar(parsed.updateAvatar);
        }
        if (typeof parsed.updateBio === "boolean") {
          setUpdateBio(parsed.updateBio);
        }
        if (parsed.avatarSourceMode === "folder" || parsed.avatarSourceMode === "ai") {
          setAvatarSourceMode(parsed.avatarSourceMode);
        }
        if (typeof parsed.avatarFolderPath === "string") {
          setAvatarFolderPath(parsed.avatarFolderPath);
        }
        if (typeof parsed.aiAvatarPrompt === "string") {
          setAiAvatarPrompt(parsed.aiAvatarPrompt);
        }
      }
    } catch {
      // Ignore localStorage errors
    }
  }, [targetCount]);

  // Bulk open always requires direct mode
  useEffect(() => {
    if (isBulkOpen && mode !== "direct") {
      setMode("direct");
    }
  }, [isBulkOpen, mode]);

  if (!isOpen) return null;

  const isBulk = targetCount > 1;
  const minConc = isBulk && actionType === "fyp" ? Math.min(2, targetCount) : 1;
  const maxConc = isBulk
    ? Math.max(minConc, Math.min(actionType === "fyp" ? 4 : actionType === "status_check" ? 5 : 10, targetCount))
    : 1;
  const effectiveConcurrency = isBulk ? Math.max(minConc, Math.min(concurrency, maxConc)) : 1;

  const handleStart = () => {
    const finalMode = isBulkOpen ? "direct" : mode;
    try {
      localStorage.setItem(
        PREF_KEY,
        JSON.stringify({
          mode: finalMode,
          monitor,
          tileGrid,
          concurrency: effectiveConcurrency,
          continuous,
          videoCount,
          updateAvatar,
          updateBio,
          avatarSourceMode,
          avatarFolderPath,
          aiAvatarPrompt,
        })
      );
    } catch {
      // Ignore localStorage errors
    }

    onConfirm({
      mode: finalMode,
      monitor,
      tileGrid,
      concurrency: effectiveConcurrency,
      continuous,
      videoCount,
      updateAvatar,
      updateBio,
      onlyMissing,
      avatarSourceMode,
      avatarFolderPath: avatarFolderPath.trim() || undefined,
      aiAvatarPrompt: aiAvatarPrompt.trim() || undefined,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4 animate-in fade-in duration-200">
      <div className="relative w-full max-w-xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[92vh]">
        {/* Header */}
        <div className="px-6 py-5 border-b border-slate-800 bg-slate-950/50 flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <span className="w-2.5 h-2.5 rounded-full bg-cyan-400 animate-pulse" />
              <h3 className="text-lg font-bold text-white tracking-wide">
                TÙY CHỌN CHẾ ĐỘ THỰC THI
              </h3>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              {title} • <span className="text-cyan-400 font-semibold">{targetCount} tài khoản</span> được áp dụng
            </p>
          </div>
          <button
            onClick={onClose}
            disabled={isLoading}
            className="text-slate-400 hover:text-white p-1 rounded-lg hover:bg-slate-800 transition-colors"
          >
            ✕
          </button>
        </div>

        {/* Content Body */}
        <div className="p-6 overflow-y-auto space-y-5 text-sm text-slate-300">
          {/* Target Accounts Summary Badge */}
          {targetAccountNames && targetAccountNames.length > 0 && (
            <div className="bg-slate-950/60 border border-slate-800/80 rounded-xl p-3">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1">
                Tài khoản thực hiện ({targetCount}):
              </span>
              <div className="flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
                {targetAccountNames.slice(0, 10).map((name, i) => (
                  <span
                    key={i}
                    className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-slate-800 text-slate-300 border border-slate-700/50"
                  >
                    @{name}
                  </span>
                ))}
                {targetAccountNames.length > 10 && (
                  <span className="text-xs text-slate-500 self-center">
                    +{targetAccountNames.length - 10} nick khác...
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Active Windows Notice */}
          {hasActiveWindows && (
            <div className="p-3 bg-emerald-950/70 border border-emerald-700/60 rounded-xl flex items-center gap-2.5 text-xs text-emerald-300">
              <span className="text-xl">🪟</span>
              <div>
                <strong className="text-white">Phát hiện {activeWindowsCount} cửa sổ đang mở trên màn hình:</strong>
                <p className="text-slate-300 text-[11px] mt-0.5">
                  Hệ thống sẽ thực thi trực tiếp trên các cửa sổ hiện tại (không mở thêm trình duyệt, không làm xáo trộn bố cục).
                </p>
              </div>
            </div>
          )}

          {/* STEP 1: CHOOSE EXECUTION MODE */}
          <div>
            <label className="block text-xs font-bold text-slate-400 uppercase tracking-wider mb-2.5">
              1. Chọn Phương Thức Chạy:
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {/* Option 1: Direct (Headful) */}
              <div
                onClick={() => setMode("direct")}
                className={`relative p-4 rounded-xl border-2 cursor-pointer transition-all ${
                  mode === "direct"
                    ? "border-cyan-500 bg-cyan-950/30 shadow-lg shadow-cyan-950/50"
                    : "border-slate-800 bg-slate-950/40 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-2">
                    <span className="text-2xl">🖥️</span>
                    <span className="font-bold text-white text-base">Trực Tiếp</span>
                  </div>
                  <input
                    type="radio"
                    name="execution_mode"
                    checked={mode === "direct"}
                    onChange={() => setMode("direct")}
                    className="accent-cyan-500 w-4 h-4"
                  />
                </div>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Mở cửa sổ trình duyệt Chromium thật hiển thị trên màn hình. Cho phép quan sát trực tiếp mọi hành động click, cuộn, xem video.
                </p>
                <div className="mt-2.5 flex items-center gap-1.5 text-[11px] text-cyan-400 font-medium">
                  <span>✓</span> Thấy được giao diện TikTok thật
                </div>
              </div>

              {/* Option 2: Background (Headless) */}
              <div
                onClick={() => {
                  if (!isBulkOpen) setMode("background");
                }}
                className={`relative p-4 rounded-xl border-2 transition-all ${
                  isBulkOpen
                    ? "border-slate-800/40 bg-slate-950/20 opacity-40 cursor-not-allowed"
                    : mode === "background"
                    ? "border-indigo-500 bg-indigo-950/30 shadow-lg shadow-indigo-950/50 cursor-pointer"
                    : "border-slate-800 bg-slate-950/40 hover:border-slate-700 cursor-pointer"
                }`}
              >
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-2">
                    <span className="text-2xl">🕶️</span>
                    <span className="font-bold text-white text-base">Chạy Ngầm</span>
                  </div>
                  <input
                    type="radio"
                    name="execution_mode"
                    disabled={isBulkOpen}
                    checked={mode === "background" && !isBulkOpen}
                    onChange={() => {
                      if (!isBulkOpen) setMode("background");
                    }}
                    className="accent-indigo-500 w-4 h-4 disabled:opacity-30"
                  />
                </div>
                <p className="text-xs text-slate-400 leading-relaxed">
                  {isBulkOpen
                    ? "Chức năng mở cửa sổ xếp lưới bắt buộc chạy ở chế độ Trực Tiếp để người dùng quan sát và thao tác."
                    : "Chạy ẩn 100% không hiện cửa sổ (Headless). Tiết kiệm tối đa RAM & GPU, không chiếm màn hình làm việc của bạn."}
                </p>
                <div className="mt-2.5 flex items-center gap-1.5 text-[11px] text-indigo-400 font-medium">
                  <span>{isBulkOpen ? "✕ Khóa cho chức năng mở cửa sổ" : "✓ Cập nhật tiến độ trên Dashboard"}</span>
                </div>
              </div>
            </div>
          </div>

          {/* SUB-OPTIONS FOR DIRECT MODE */}
          {(mode === "direct" || isBulkOpen) && (
            <div className="p-4 rounded-xl bg-slate-950/80 border border-cyan-900/40 space-y-3.5 animate-in fade-in duration-150">
              <div className="text-xs font-semibold text-cyan-400 uppercase tracking-wider flex items-center gap-1.5">
                <span>⚙️</span> Thiết Lập Hiển Thị Màn Hình
              </div>

              {/* Monitor Selection */}
              <div>
                <label className="block text-xs text-slate-400 mb-1.5">
                  Chọn Màn Hình Hiển Thị:
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setMonitor("primary")}
                    className={`py-2 px-3 rounded-lg border text-xs font-semibold flex items-center justify-center gap-2 transition-all ${
                      monitor === "primary"
                        ? "bg-cyan-500/20 border-cyan-500 text-white"
                        : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                    }`}
                  >
                    <span>🖥️</span> Màn Hình Chính (Display 1)
                  </button>
                  <button
                    type="button"
                    onClick={() => setMonitor("secondary")}
                    className={`py-2 px-3 rounded-lg border text-xs font-semibold flex items-center justify-center gap-2 transition-all ${
                      monitor === "secondary"
                        ? "bg-cyan-500/20 border-cyan-500 text-white"
                        : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                    }`}
                  >
                    <span>📺</span> Màn Hình Phụ (Display 2)
                  </button>
                </div>
              </div>

              {/* Grid Tiling Info */}
              {isBulkOpen ? (
                <div className="p-3 bg-slate-900/90 rounded-lg border border-purple-800/40 text-xs space-y-1 text-slate-300">
                  <p className="font-semibold text-purple-300 flex items-center gap-1.5">
                    <span>🪟</span> Bố cục lưới tự động 5 Cột x 2 Hàng (Lắp đầy màn hình)
                  </p>
                  <p className="text-slate-400 text-[11px]">
                    Đồng bộ khởi chạy Patchright Chromium, gán proxy riêng cho từng nick, tự động dọn dẹp file khóa SingletonLock cũ.
                  </p>
                </div>
              ) : isBulk ? (
                <div className="p-2.5 bg-slate-900/80 rounded-lg border border-cyan-900/40 text-[11px] text-slate-400">
                  <strong className="text-cyan-300">Tự động chia lưới (Grid Tiling):</strong> Backend tự động sắp xếp các cửa sổ theo màn hình đã chọn để tránh đè nhau.
                </div>
              ) : null}
            </div>
          )}

          {/* STEP 2: CONCURRENCY CONTROL (BULK ONLY, NOT APPLICABLE FOR BULK OPEN) */}
          {isBulk && !isBulkOpen && (
            <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 space-y-3">
              <div className="flex items-center justify-between">
                <label className="text-xs font-bold text-slate-400 uppercase tracking-wider">
                  2. Số Luồng Xử Lý Đồng Thời:
                </label>
                <span className="px-2 py-0.5 rounded bg-cyan-950 text-cyan-400 font-bold text-xs border border-cyan-800/60">
                  {effectiveConcurrency} luồng cùng lúc
                </span>
              </div>
              <input
                type="range"
                min={minConc}
                max={maxConc}
                value={effectiveConcurrency}
                onChange={(e) => setConcurrency(parseInt(e.target.value, 10))}
                className="w-full h-1.5 bg-slate-800 rounded-lg appearance-none cursor-pointer accent-cyan-500"
              />
              <div className="flex justify-between text-[11px] text-slate-500">
                <span>
                  {minConc} luồng ({actionType === "fyp" ? "An toàn tối thiểu" : "Tuần tự an toàn"})
                </span>
                <span>{actionType === "fyp" ? "Khuyên dùng: 2 - 4 luồng" : "Khuyên dùng: 3 - 5 luồng"}</span>
                <span>Tối đa: {maxConc} luồng</span>
              </div>
              <p className="text-[11px] text-emerald-400/90 flex items-center gap-1.5 pt-1">
                <span>🛡️</span> Hệ thống tự động khởi chạy so le 1.5s giữa các tài khoản để bảo vệ CPU và tránh nghẽn IP proxy.
              </p>
            </div>
          )}

          {/* SPECIFIC OPTIONS: FYP */}
          {actionType === "fyp" && (
            <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 space-y-3">
              <label className="text-xs font-bold text-slate-400 uppercase tracking-wider block">
                3. Tùy Chọn Lướt FYP:
              </label>
              <div className="space-y-2">
                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="radio"
                    name="fyp_continuous"
                    checked={continuous}
                    onChange={() => setContinuous(true)}
                    className="accent-cyan-500"
                  />
                  <span>
                    <strong>Chạy liên tục:</strong> Lướt tự nhiên vô tận đến khi người dùng bấm nút "Dừng FYP".
                  </span>
                </label>
                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="radio"
                    name="fyp_continuous"
                    checked={!continuous}
                    onChange={() => setContinuous(false)}
                    className="accent-cyan-500"
                  />
                  <span>
                    <strong>Lướt theo số lượng mục tiêu:</strong>
                  </span>
                </label>
                {!continuous && (
                  <div className="pl-6 pt-1 flex items-center gap-3">
                    <span className="text-xs text-slate-400">Số lượng video / nick:</span>
                    <input
                      type="number"
                      min="1"
                      max="200"
                      value={videoCount}
                      onChange={(e) => setVideoCount(Math.max(1, parseInt(e.target.value) || 15))}
                      className="w-20 px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-white text-xs text-center"
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {/* SPECIFIC OPTIONS: SETUP PROFILE */}
          {actionType === "setup_profile" && (
            <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 space-y-3">
              <label className="text-xs font-bold text-slate-400 uppercase tracking-wider block">
                3. Hạng Mục Cập Nhật Hồ Sơ:
              </label>
              <div className="flex gap-4">
                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={updateAvatar}
                    onChange={(e) => setUpdateAvatar(e.target.checked)}
                    className="accent-cyan-500 w-4 h-4 rounded"
                  />
                  <span>Đổi Avatar (AVT)</span>
                </label>
                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={updateBio}
                    onChange={(e) => setUpdateBio(e.target.checked)}
                    className="accent-cyan-500 w-4 h-4 rounded"
                  />
                  <span>Đổi Tiểu Sử (BIO)</span>
                </label>
              </div>
              <label className="flex items-center gap-2 text-xs text-amber-300 cursor-pointer pt-1">
                <input
                  type="checkbox"
                  checked={onlyMissing}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setOnlyMissing(checked);
                    if (checked) {
                      setUpdateAvatar(true);
                      setUpdateBio(true);
                    }
                  }}
                  className="accent-amber-500 w-4 h-4 rounded"
                />
                <span>Chỉ set phần còn thiếu (AVT / BIO chưa có)</span>
              </label>

              {updateAvatar && (
                <div className="pt-3 border-t border-slate-800/80 space-y-2.5">
                  <label className="text-[11px] font-bold text-cyan-400 uppercase tracking-wider block">
                    Nguồn Ảnh Đại Diện (Avatar Source):
                  </label>
                  <div className="grid grid-cols-2 gap-2.5">
                    <button
                      type="button"
                      onClick={() => setAvatarSourceMode("folder")}
                      className={`p-3 rounded-xl border text-left transition-all ${
                        avatarSourceMode === "folder"
                          ? "bg-cyan-500/15 border-cyan-500 text-white shadow-sm shadow-cyan-500/20"
                          : "bg-slate-900/60 border-slate-800 text-slate-400 hover:border-slate-700"
                      }`}
                    >
                      <div className="text-xs font-bold">1. Random Từ Thư Mục</div>
                      <div className="text-[10px] opacity-80 mt-0.5">
                        Chọn ngẫu nhiên ảnh bạn đã tải sẵn
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={() => setAvatarSourceMode("ai")}
                      className={`p-3 rounded-xl border text-left transition-all ${
                        avatarSourceMode === "ai"
                          ? "bg-fuchsia-500/15 border-fuchsia-500 text-white shadow-sm shadow-fuchsia-500/20"
                          : "bg-slate-900/60 border-slate-800 text-slate-400 hover:border-slate-700"
                      }`}
                    >
                      <div className="text-xs font-bold">2. Tự Gen Bằng AI</div>
                      <div className="text-[10px] opacity-80 mt-0.5">
                        Aesthetic / Anime / Trừu tượng (không mặt người)
                      </div>
                    </button>
                  </div>

                  {avatarSourceMode === "folder" ? (
                    <div className="space-y-1">
                      <label className="text-[11px] text-slate-300 block">
                        Đường dẫn thư mục ảnh (bỏ trống = dùng <code className="text-cyan-300">data/avatars/</code>):
                      </label>
                      <input
                        type="text"
                        value={avatarFolderPath}
                        onChange={(e) => setAvatarFolderPath(e.target.value)}
                        placeholder="Ví dụ: C:\Users\...\Desktop\Avatars (hoặc bỏ trống)"
                        className="w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-700 text-white text-xs placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
                      />
                    </div>
                  ) : (
                    <div className="space-y-1">
                      <label className="text-[11px] text-slate-300 block">
                        Gợi ý Prompt AI (bỏ trống = tự random aesthetic/anime/trừu tượng):
                      </label>
                      <input
                        type="text"
                        value={aiAvatarPrompt}
                        onChange={(e) => setAiAvatarPrompt(e.target.value)}
                        placeholder="Ví dụ: pastel sunset anime sky, minimalist art..."
                        className="w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-700 text-white text-xs placeholder:text-slate-500 focus:outline-none focus:border-fuchsia-500"
                      />
                      <p className="text-[10px] text-slate-400">
                        Mặc định dùng Pollinations.ai miễn phí (hoặc dùng Gemini/OpenAI Key trong mục Cài đặt). Ảnh lưu tại <code className="text-fuchsia-300">data/avatars/ai_generated/</code>.
                      </p>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="px-6 py-4 border-t border-slate-800 bg-slate-950/80 flex items-center justify-between">
          <button
            type="button"
            onClick={onClose}
            disabled={isLoading}
            className="px-4 py-2 rounded-xl text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
          >
            Hủy Bỏ
          </button>
          <button
            type="button"
            onClick={handleStart}
            disabled={isLoading}
            className="px-6 py-2.5 rounded-xl text-xs font-bold text-white bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-400 hover:to-blue-500 shadow-lg shadow-cyan-500/25 transition-all flex items-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {isLoading ? (
              <>
                <svg className="animate-spin h-4 w-4 text-white" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" fill="none" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
                </svg>
                <span>Đang Khởi Chạy...</span>
              </>
            ) : (
              <>
                <span>{isBulkOpen ? "🚀 MỞ 10 CỬA SỔ LƯỚI" : "🚀 BẮT ĐẦU THỰC THI"}</span>
                <span className="text-[10px] bg-white/20 px-1.5 py-0.5 rounded font-mono">
                  {mode === "direct" || isBulkOpen ? "TRỰC TIẾP" : "CHẠY NGẦM"}
                </span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
