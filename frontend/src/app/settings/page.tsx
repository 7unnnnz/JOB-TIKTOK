"use client";

import { useEffect, useRef, useState } from "react";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { ActivityLogPanel } from "@/components/ActivityLogPanel";
import {
  createSystemBackup,
  downloadSystemBackup,
  fetchSettings,
  fetchSystemBackups,
  fetchSystemStorage,
  restoreSystemBackup,
  testTelegramSettings,
  triggerSystemCleanup,
  updateSettings,
} from "@/lib/api";
import {
  Bell,
  Check,
  Database,
  Download,
  HardDrive,
  RefreshCw,
  Save,
  Send,
  Settings,
  ShieldAlert,
  Trash2,
  Upload,
} from "lucide-react";

const isMaskedSecret = (val: unknown): boolean =>
  typeof val === "string" && (val.includes("••••") || val.includes("****"));

export default function SettingsPage() {
  const toast = useToast();
  const [config, setConfig] = useState<any>({
    max_concurrency: 5,
    ram_limit_pct: 80,
    cpu_limit_pct: 85,
    default_browser_engine: "PATCHRIGHT",
    proxy_block_dirty_ip: true,
    proxy_block_datacenter: true,
    proxy_max_fraud_score: 75,
    ffmpeg_use_nvenc: true,
    schedule_lunch_start: "11:15",
    schedule_lunch_end: "13:15",
    schedule_evening_start: "18:30",
    schedule_evening_end: "21:30",
    schedule_jitter_minutes: 20,
    telegram_bot_token: "",
    telegram_chat_id: "",
    gemini_api_key: "",
    openai_api_key: "",
    dry_run: false,
  });
  const [savedSecrets, setSavedSecrets] = useState<{
    telegram_bot_token: boolean;
    gemini_api_key: boolean;
    openai_api_key: boolean;
  }>({
    telegram_bot_token: false,
    gemini_api_key: false,
    openai_api_key: false,
  });

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [testingTelegram, setTestingTelegram] = useState(false);
  const savedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Storage, Backup & Restore state
  const [storage, setStorage] = useState<any>(null);
  const [backups, setBackups] = useState<any[]>([]);
  const [loadingMaint, setLoadingMaint] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [creatingBackup, setCreatingBackup] = useState(false);
  const [includeSecretKey, setIncludeSecretKey] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const restoreInputRef = useRef<HTMLInputElement | null>(null);

  const hydrateFromServer = (data: any) => {
    if (!data) return;
    setSavedSecrets({
      telegram_bot_token: Boolean(data.telegram_bot_token),
      gemini_api_key: Boolean(data.gemini_api_key),
      openai_api_key: Boolean(data.openai_api_key),
    });
    setConfig((prev: any) => ({
      ...prev,
      ...data,
      telegram_bot_token: isMaskedSecret(data.telegram_bot_token) ? "" : "",
      gemini_api_key: isMaskedSecret(data.gemini_api_key) ? "" : "",
      openai_api_key: isMaskedSecret(data.openai_api_key) ? "" : "",
    }));
  };

  const loadMaintenance = async () => {
    setLoadingMaint(true);
    try {
      const [st, bk] = await Promise.all([fetchSystemStorage(), fetchSystemBackups()]);
      setStorage(st);
      setBackups(bk?.backups || []);
    } catch (err: any) {
      toast.error(err?.message || "Không thể tải thông tin dung lượng/sao lưu");
    } finally {
      setLoadingMaint(false);
    }
  };

  useEffect(() => {
    let mounted = true;
    fetchSettings()
      .then((data) => {
        if (mounted && data) hydrateFromServer(data);
      })
      .catch((err) => {
        if (mounted) toast.error(err?.message || "Không thể tải cấu hình hệ thống");
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });
    loadMaintenance();
    return () => {
      mounted = false;
      if (savedTimerRef.current) clearTimeout(savedTimerRef.current);
    };
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const payload: Record<string, any> = { ...config };
      // Không gửi đè chuỗi rỗng lên các khóa bí mật đang lưu ở backend
      for (const secretKey of ["telegram_bot_token", "gemini_api_key", "openai_api_key"]) {
        if (!String(payload[secretKey] || "").trim()) {
          delete payload[secretKey];
        }
      }
      await updateSettings(payload);
      const fresh = await fetchSettings();
      if (fresh) hydrateFromServer(fresh);
      setSaved(true);
      toast.success("Đã lưu cấu hình & đồng bộ ngay vào Backend!");
      if (savedTimerRef.current) clearTimeout(savedTimerRef.current);
      savedTimerRef.current = setTimeout(() => setSaved(false), 3000);
    } catch (err: any) {
      toast.error(err?.message || "Lỗi khi lưu cấu hình!");
    } finally {
      setSaving(false);
    }
  };

  const handleTestTelegram = async () => {
    setTestingTelegram(true);
    try {
      const res = await testTelegramSettings({
        telegram_bot_token: config.telegram_bot_token?.trim() || undefined,
        telegram_chat_id: config.telegram_chat_id?.trim() || undefined,
      });
      toast.success(res?.message || "Đã gửi tin nhắn test Telegram thành công!");
    } catch (err: any) {
      toast.error(err?.message || "Gửi tin nhắn test Telegram thất bại!");
    } finally {
      setTestingTelegram(false);
    }
  };

  const handleCleanupDisk = async () => {
    if (
      !confirm(
        "Dọn sạch cache Chromium (giữ 100% Cookie/Session đăng nhập), temp_render, exports cũ và xả WAL SQLite ngay bây giờ?"
      )
    ) {
      return;
    }
    setCleaning(true);
    try {
      const res = await triggerSystemCleanup({
        clean_profiles_cache: true,
        clean_shell_cache: true,
        clean_temp_render: true,
        clean_exports: true,
        checkpoint_wal: true,
      });
      toast.success(
        `Đã giải phóng ${res.freed_mb} MB (${res.removed_cache_dirs} thư mục cache, ${res.removed_files} tệp tạm)!`
      );
      await loadMaintenance();
    } catch (err: any) {
      toast.error(err?.message || "Dọn đĩa thất bại!");
    } finally {
      setCleaning(false);
    }
  };

  const handleCreateBackup = async () => {
    if (
      includeSecretKey &&
      !confirm(
        "⚠️ CẢNH BÁO BẢO MẬT: Gói sao lưu sẽ chứa cả tệp khóa mã hóa `.secret_key`!\n" +
          "Hãy cất tệp .zip này ở nơi an toàn, KHÔNG chia sẻ cho người lạ.\nTiếp tục tạo gói sao lưu đầy đủ?"
      )
    ) {
      return;
    }
    setCreatingBackup(true);
    try {
      const res = await createSystemBackup(includeSecretKey);
      toast.success(`Đã tạo bản sao lưu ${res.filename} (${res.size_mb} MB)!`);
      await loadMaintenance();
    } catch (err: any) {
      toast.error(err?.message || "Tạo bản sao lưu thất bại!");
    } finally {
      setCreatingBackup(false);
    }
  };

  const handleRestoreFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (
      !confirm(
        `⚠️ KHÔI PHỤC CƠ SỞ DỮ LIỆU TỪ "${file.name}"?\n\n` +
          `• Hệ thống sẽ kiểm tra PRAGMA integrity_check trước khi ghi đè.\n` +
          `• Một bản sao lưu tự động (pre_restore) sẽ được lưu trước khi khôi phục.\n` +
          `• Sau khi khôi phục, nên khởi động lại ứng dụng để nạp lại trạng thái mới.`
      )
    ) {
      return;
    }
    setRestoring(true);
    try {
      const res = await restoreSystemBackup(file);
      toast.success(res?.message || "Khôi phục DB thành công! Hãy khởi động lại ứng dụng.");
      await loadMaintenance();
    } catch (err: any) {
      toast.error(err?.message || "Khôi phục thất bại!");
    } finally {
      setRestoring(false);
    }
  };

  const bd = storage?.breakdown || {};

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Cấu hình Hệ thống, Bảo trì & Nhật ký"
        description="Quản lý thông số trình duyệt, giới hạn tài nguyên, sao lưu/khôi phục DB, dọn rác cache và Audit Log"
      />

      <div className="p-6 max-w-5xl space-y-6">
        {loading ? (
          <div className="p-10 text-center text-xs text-slate-400">Đang tải cấu hình...</div>
        ) : (
          <form onSubmit={handleSave} className="space-y-6">
            {/* Card: Engine & Concurrency */}
            <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <Settings className="w-4 h-4 text-pink-500" />
                Trình duyệt Antidetect &amp; Số luồng đồng thời
              </h3>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="text-xs text-slate-300">Trình duyệt Antidetect:</label>
                  <select
                    value={config.default_browser_engine}
                    onChange={(e) => setConfig({ ...config, default_browser_engine: e.target.value })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white focus:outline-none focus:border-pink-500"
                  >
                    <option value="PATCHRIGHT">Patchright Chromium Stealth (CDP Client Hints + Canvas/WebGL Shield)</option>
                    <option value="CAMOUFOX_CPP">Camoufox C++ Patched Firefox (Ẩn danh sâu tầng C++)</option>
                  </select>
                </div>

                <div>
                  <label className="text-xs text-slate-300">Số luồng chạy đồng thời (Concurrency):</label>
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={config.max_concurrency}
                    onChange={(e) => setConfig({ ...config, max_concurrency: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white focus:outline-none focus:border-pink-500"
                  />
                  <span className="text-[11px] text-slate-500">Mặc định: 5 luồng (cập nhật động không cần restart).</span>
                </div>
              </div>

              {/* Chính sách Chống IP Bẩn (ProxyGuard Kill-Switch) */}
              <div className="pt-3 border-t border-slate-800/70 grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="md:col-span-2 space-y-2">
                  <label className="flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(config.proxy_block_dirty_ip ?? true)}
                      onChange={(e) => setConfig({ ...config, proxy_block_dirty_ip: e.target.checked })}
                      className="w-4 h-4 rounded text-emerald-500 bg-slate-950 border-slate-700"
                    />
                    <span><b>Chặn cứng IP Bẩn (Kill-Switch)</b> trước khi chạy Upload/FYP/Login (4G tự xoay IP trước)</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(config.proxy_block_datacenter ?? true)}
                      onChange={(e) => setConfig({ ...config, proxy_block_datacenter: e.target.checked })}
                      className="w-4 h-4 rounded text-emerald-500 bg-slate-950 border-slate-700"
                    />
                    <span>Chặn IP Datacenter / Tor / nhiều Blacklist (chỉ cho chạy Residential / Mobile 4G)</span>
                  </label>
                </div>
                <div>
                  <label className="text-xs text-slate-300">Ngưỡng Fraud Score tối đa (0–100):</label>
                  <input
                    type="number"
                    min={10}
                    max={100}
                    value={config.proxy_max_fraud_score ?? 75}
                    onChange={(e) => setConfig({ ...config, proxy_max_fraud_score: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                  />
                  <span className="text-[11px] text-slate-500">Mặc định: 75 (51–75 cảnh báo vàng; &gt;75 chặn cứng).</span>
                </div>
              </div>
            </div>

            {/* Card: GPU & Resource Limits */}
            <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
              <h3 className="text-sm font-semibold text-white">Tài nguyên &amp; Tăng tốc FFmpeg (RTX 5060)</h3>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div>
                  <label className="text-xs text-slate-300">Ngưỡng RAM giới hạn (%):</label>
                  <input
                    type="number"
                    min={40}
                    max={98}
                    value={config.ram_limit_pct}
                    onChange={(e) => setConfig({ ...config, ram_limit_pct: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white"
                  />
                  <span className="text-[11px] text-slate-500">Tạm hoãn job nếu RAM vượt ngưỡng</span>
                </div>

                <div>
                  <label className="text-xs text-slate-300">Ngưỡng CPU giới hạn (%):</label>
                  <input
                    type="number"
                    min={40}
                    max={98}
                    value={config.cpu_limit_pct}
                    onChange={(e) => setConfig({ ...config, cpu_limit_pct: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white"
                  />
                  <span className="text-[11px] text-slate-500">Tạm hoãn job nếu CPU vượt ngưỡng</span>
                </div>

                <div>
                  <label className="text-xs text-slate-300">Tăng tốc GPU NVENC:</label>
                  <div className="mt-2 flex items-center gap-2">
                    <input
                      type="checkbox"
                      id="nvenc"
                      checked={Boolean(config.ffmpeg_use_nvenc)}
                      onChange={(e) => setConfig({ ...config, ffmpeg_use_nvenc: e.target.checked })}
                      className="w-4 h-4 rounded text-pink-600 focus:ring-0 bg-slate-950 border-slate-800"
                    />
                    <label htmlFor="nvenc" className="text-xs text-slate-300 font-medium cursor-pointer">
                      Bật h264_nvenc (NVIDIA RTX)
                    </label>
                  </div>
                </div>
              </div>
            </div>

            {/* Card: Schedule Settings */}
            <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
              <h3 className="text-sm font-semibold text-white">Khung giờ Đăng bài (Giờ VN UTC+7) &amp; Random Jitter</h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="space-y-2">
                  <span className="text-xs font-medium text-slate-300">Ca Trưa (Mặc định 11:15 - 13:15):</span>
                  <div className="flex gap-2">
                    <input
                      type="time"
                      value={config.schedule_lunch_start}
                      onChange={(e) => setConfig({ ...config, schedule_lunch_start: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                    />
                    <input
                      type="time"
                      value={config.schedule_lunch_end}
                      onChange={(e) => setConfig({ ...config, schedule_lunch_end: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                    />
                  </div>
                </div>

                <div className="space-y-2">
                  <span className="text-xs font-medium text-slate-300">Ca Tối (Mặc định 18:30 - 21:30):</span>
                  <div className="flex gap-2">
                    <input
                      type="time"
                      value={config.schedule_evening_start}
                      onChange={(e) => setConfig({ ...config, schedule_evening_start: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                    />
                    <input
                      type="time"
                      value={config.schedule_evening_end}
                      onChange={(e) => setConfig({ ...config, schedule_evening_end: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                    />
                  </div>
                </div>
              </div>

              <div>
                <label className="text-xs text-slate-300">Biên độ Jitter ngẫu nhiên (± phút):</label>
                <input
                  type="number"
                  min={0}
                  max={60}
                  value={config.schedule_jitter_minutes}
                  onChange={(e) => setConfig({ ...config, schedule_jitter_minutes: Number(e.target.value) })}
                  className="mt-1 w-48 bg-slate-950 border border-slate-800 rounded-lg p-2 text-xs text-white"
                />
                <span className="text-[11px] text-slate-500 ml-3">Rải đều giờ đăng ngẫu nhiên để tránh trùng phút</span>
              </div>
            </div>

            {/* Card: Telegram Alerting */}
            <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Bell className="w-4 h-4 text-sky-400" />
                  Cảnh báo Telegram Bot (Proxy die, Cookie Expired, Kết quả Đăng bài)
                </h3>
                <button
                  type="button"
                  onClick={handleTestTelegram}
                  disabled={testingTelegram}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-sky-600/90 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-semibold transition"
                >
                  {testingTelegram ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                  Gửi tin nhắn Test
                </button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="text-xs text-slate-300 flex items-center justify-between">
                    <span>Telegram Bot Token:</span>
                    {savedSecrets.telegram_bot_token && (
                      <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[10px] font-mono">
                        Đã lưu (mã hóa)
                      </span>
                    )}
                  </label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    placeholder={
                      savedSecrets.telegram_bot_token
                        ? "Đã lưu •••• (nhập token mới để thay thế)"
                        : "123456789:AAH..."
                    }
                    value={config.telegram_bot_token || ""}
                    onChange={(e) => setConfig({ ...config, telegram_bot_token: e.target.value })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs font-mono text-white focus:outline-none focus:border-sky-500"
                  />
                  <span className="text-[10px] text-slate-500">Để trống ô này sẽ giữ nguyên token đã lưu.</span>
                </div>
                <div>
                  <label className="text-xs text-slate-300">Telegram Chat ID:</label>
                  <input
                    type="text"
                    placeholder="-1001234567890 hoặc 987654321"
                    value={config.telegram_chat_id || ""}
                    onChange={(e) => setConfig({ ...config, telegram_chat_id: e.target.value })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs font-mono text-white focus:outline-none focus:border-sky-500"
                  />
                </div>
              </div>
            </div>

            {/* Card: AI Avatar Generation Keys */}
            <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
              <h3 className="text-sm font-semibold text-white">Tạo Avatar bằng AI (Tùy chọn API Key)</h3>
              <p className="text-[11px] text-slate-400">
                Nếu bỏ trống cả 2 ô bên dưới, hệ thống sẽ tự động dùng dịch vụ{" "}
                <span className="text-cyan-400 font-semibold">Pollinations.ai miễn phí</span> (không cần API key).
              </p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="text-xs text-slate-300 flex items-center justify-between">
                    <span>Gemini API Key (Imagen 3):</span>
                    {savedSecrets.gemini_api_key && (
                      <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[10px] font-mono">
                        Đã lưu (mã hóa)
                      </span>
                    )}
                  </label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    placeholder={
                      savedSecrets.gemini_api_key ? "Đã lưu •••• (nhập mới để thay đổi)" : "AIza..."
                    }
                    value={config.gemini_api_key || ""}
                    onChange={(e) => setConfig({ ...config, gemini_api_key: e.target.value })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white focus:outline-none focus:border-pink-500"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-300 flex items-center justify-between">
                    <span>OpenAI API Key (DALL-E 3):</span>
                    {savedSecrets.openai_api_key && (
                      <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[10px] font-mono">
                        Đã lưu (mã hóa)
                      </span>
                    )}
                  </label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    placeholder={
                      savedSecrets.openai_api_key ? "Đã lưu •••• (nhập mới để thay đổi)" : "sk-..."
                    }
                    value={config.openai_api_key || ""}
                    onChange={(e) => setConfig({ ...config, openai_api_key: e.target.value })}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-white focus:outline-none focus:border-pink-500"
                  />
                </div>
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={saving}
                className="flex items-center gap-2 px-5 py-2.5 rounded-lg bg-pink-600 hover:bg-pink-500 disabled:opacity-50 text-white text-xs font-semibold shadow-md shadow-pink-600/20 transition"
              >
                {saving ? (
                  <RefreshCw className="w-4 h-4 animate-spin" />
                ) : saved ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <Save className="w-4 h-4" />
                )}
                {saving ? "Đang lưu..." : saved ? "Đã lưu thành công!" : "Lưu thay đổi"}
              </button>
            </div>
          </form>
        )}

        {/* Section: Bảo trì, Sao lưu & Dọn đĩa an toàn */}
        <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/50 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <HardDrive className="w-4 h-4 text-emerald-400" />
                Bảo trì, Sao lưu nóng (Backup/Restore) &amp; Dọn đĩa an toàn
              </h3>
              <p className="text-xs text-slate-400 mt-0.5">
                Dọn cache Chromium/temp_render mà giữ nguyên 100% Cookie đăng nhập; sao lưu &amp; khôi phục SQLite có kiểm tra toàn vẹn.
              </p>
            </div>
            <button
              type="button"
              onClick={loadMaintenance}
              disabled={loadingMaint}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loadingMaint ? "animate-spin" : ""}`} />
              Quét dung lượng
            </button>
          </div>

          {/* Storage breakdown */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400">Tổng thư mục data/</div>
              <div className="text-lg font-bold font-mono text-white mt-0.5">{storage?.total_mb ?? 0} MB</div>
              <div className="text-[10px] text-slate-500">DB: {bd.app_db_mb ?? 0} MB (WAL: {bd.app_db_wal_mb ?? 0} MB)</div>
            </div>
            <div className="p-3 rounded-lg bg-slate-950/70 border border-emerald-800/40">
              <div className="text-emerald-300">Có thể dọn an toàn</div>
              <div className="text-lg font-bold font-mono text-emerald-400 mt-0.5">{storage?.reclaimable_mb ?? 0} MB</div>
              <div className="text-[10px] text-slate-500">Cache Chrome + temp_render + exports</div>
            </div>
            <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400">Profiles (30 nick)</div>
              <div className="text-lg font-bold font-mono text-sky-300 mt-0.5">{bd.profiles_mb ?? 0} MB</div>
              <div className="text-[10px] text-slate-500">Cache dọn được: {bd.profiles_cache_mb ?? 0} MB</div>
            </div>
            <div className="p-3 rounded-lg bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400">Render tạm &amp; Logs</div>
              <div className="text-lg font-bold font-mono text-amber-300 mt-0.5">{bd.temp_render_mb ?? 0} MB</div>
              <div className="text-[10px] text-slate-500">Logs: {bd.logs_mb ?? 0} MB • Backups: {bd.backups_mb ?? 0} MB</div>
            </div>
          </div>

          {/* 1-Click Actions */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/80 text-xs">
            <button
              type="button"
              onClick={handleCleanupDisk}
              disabled={cleaning}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-bold flex items-center gap-2"
            >
              <Trash2 className="w-4 h-4" />
              {cleaning ? "Đang dọn đĩa..." : "1-Click Dọn Cache & Temp an toàn"}
            </button>

            <div className="flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-1.5 text-amber-300 cursor-pointer" title="Cảnh báo: chỉ tích khi bạn muốn chuyển sang máy mới và bảo quản file .zip cực kỳ kín đáo">
                <input
                  type="checkbox"
                  checked={includeSecretKey}
                  onChange={(e) => setIncludeSecretKey(e.target.checked)}
                  className="rounded accent-amber-500"
                />
                <ShieldAlert className="w-3.5 h-3.5" />
                <span>Kèm <code>.secret_key</code></span>
              </label>

              <button
                type="button"
                onClick={handleCreateBackup}
                disabled={creatingBackup}
                className="px-3.5 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white font-bold flex items-center gap-1.5"
              >
                <Database className="w-4 h-4" />
                {creatingBackup ? "Đang sao lưu..." : "Tạo Backup nóng (.zip)"}
              </button>

              <input
                ref={restoreInputRef}
                type="file"
                accept=".zip,.db"
                onChange={handleRestoreFile}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => restoreInputRef.current?.click()}
                disabled={restoring}
                className="px-3.5 py-2 rounded-lg bg-amber-600/80 hover:bg-amber-500 disabled:opacity-50 text-white font-bold flex items-center gap-1.5"
              >
                <Upload className="w-4 h-4" />
                {restoring ? "Đang khôi phục..." : "Khôi phục DB"}
              </button>
            </div>
          </div>

          {/* Backup List */}
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 overflow-hidden">
            <div className="px-3 py-2 border-b border-slate-800 text-[11px] font-semibold text-slate-300">
              Các bản sao lưu hiện có ({backups.length})
            </div>
            {backups.length === 0 ? (
              <div className="p-4 text-xs text-slate-500 text-center">Chưa có bản sao lưu nào trong data/backups/.</div>
            ) : (
              <div className="divide-y divide-slate-800/70 max-h-48 overflow-y-auto text-xs">
                {backups.map((b) => (
                  <div key={b.filename} className="px-3 py-2 flex items-center justify-between gap-2">
                    <div className="font-mono text-slate-200 truncate">{b.filename}</div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-slate-400 font-mono">{b.size_mb} MB</span>
                      <span className="text-slate-500 font-mono text-[10px]">
                        {b.created_at ? new Date(b.created_at * 1000).toLocaleString("vi-VN") : ""}
                      </span>
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            await downloadSystemBackup(b.filename);
                          } catch (err: any) {
                            toast.error(err?.message || "Tải backup thất bại!");
                          }
                        }}
                        className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-sky-300 inline-flex items-center gap-1"
                      >
                        <Download className="w-3 h-3" /> Tải về
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Section: Full Audit Log Viewer */}
        <ActivityLogPanel defaultLimit={50} />
      </div>
    </div>
  );
}
