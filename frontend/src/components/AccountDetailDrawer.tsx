"use client";

import { useEffect, useState } from "react";
import {
  X,
  Save,
  Flame,
  Download,
  User,
  FolderOpen,
  Tag,
  Globe,
  RefreshCw,
  FileText,
  KeyRound,
  ShieldCheck,
  Sparkles,
  Archive,
} from "lucide-react";
import {
  NicheItem,
  updateAccount,
  triggerAccountWarmup,
  exportHandoverPack,
  resetAccountPassword,
  fetchAccountFingerprint,
  autofixAccountFingerprint,
  randomizeAccountFingerprint,
  downloadAccountExportZip,
} from "@/lib/api";
import { useToast } from "@/components/ToastContext";

interface AccountDetailDrawerProps {
  account: any | null;
  proxies: any[];
  niches: NicheItem[];
  onClose: () => void;
  onUpdated: () => Promise<any>;
}

export function AccountDetailDrawer({
  account,
  proxies,
  niches,
  onClose,
  onUpdated,
}: AccountDetailDrawerProps) {
  const toast = useToast();
  const [displayName, setDisplayName] = useState("");
  const [username, setUsername] = useState("");
  const [batchName, setBatchName] = useState("");
  const [nicheId, setNicheId] = useState<string>("");
  const [proxyId, setProxyId] = useState<string>("");
  const [videoFolder, setVideoFolder] = useState("");
  const [bio, setBio] = useState("");
  const [notes, setNotes] = useState("");
  const [status, setStatus] = useState("NEW");

  const [saving, setSaving] = useState(false);
  const [warmingDay, setWarmingDay] = useState<number | null>(null);
  const [exporting, setExporting] = useState(false);
  const [showResetPwd, setShowResetPwd] = useState(false);
  const [resetCustomPwd, setResetCustomPwd] = useState("");
  const [resettingPwd, setResettingPwd] = useState(false);
  const [fpMeta, setFpMeta] = useState<{ browser_engine?: string; fingerprint?: any; validation?: { risk_score: number; status: string; issues: any[] } } | null>(null);
  const [fpBusy, setFpBusy] = useState(false);

  useEffect(() => {
    if (!account) return;
    let cancelled = false;
    setDisplayName(account.display_name || "");
    setUsername(account.username || "");
    setBatchName(account.batch_name || "");
    setNicheId(account.niche_id ? String(account.niche_id) : "");
    setProxyId(account.proxy_id ? String(account.proxy_id) : "");
    setVideoFolder(account.dedicated_video_folder || "");
    setBio(account.bio || "");
    setNotes(account.notes || "");
    setStatus(account.status || "NEW");
    setFpMeta(null);
    fetchAccountFingerprint(account.id)
      .then((res) => {
        if (!cancelled) setFpMeta(res);
      })
      .catch(() => {
        if (!cancelled) setFpMeta(null);
      });
    return () => {
      cancelled = true;
    };
  }, [account]);

  if (!account) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await updateAccount(account.id, {
        display_name: displayName.trim() || null,
        username: username.trim().replace(/^@/, "") || null,
        batch_name: batchName.trim() || null,
        niche_id: nicheId ? Number(nicheId) : null,
        proxy_id: proxyId ? Number(proxyId) : null,
        dedicated_video_folder: videoFolder.trim() || null,
        bio: bio.trim() || null,
        notes: notes.trim() || null,
        status,
      });
      toast.success(`Đã cập nhật hồ sơ Acc #${account.id}`);
      await onUpdated();
      onClose();
    } catch (err: any) {
      toast.error(err?.message || `Lỗi cập nhật Acc #${account.id}`);
    } finally {
      setSaving(false);
    }
  };

  const handleWarmup = async (day: number) => {
    if (!confirm(`Chạy quy trình Warmup Ngày ${day} cho Acc #${account.id} (@${account.username || account.id})?`)) {
      return;
    }
    setWarmingDay(day);
    try {
      const res = await triggerAccountWarmup(account.id, day);
      toast.success(res?.message || `Hoàn thành Warmup Ngày ${day} cho Acc #${account.id}`);
      await onUpdated();
    } catch (err: any) {
      toast.error(err?.message || `Lỗi chạy Warmup Ngày ${day}`);
    } finally {
      setWarmingDay(null);
    }
  };

  const handleExportHandover = async () => {
    setExporting(true);
    try {
      const data = await exportHandoverPack(account.id);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `handover_acc_${account.id}_${(account.username || "tiktok").replace(/[^a-zA-Z0-9_-]/g, "_")}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast.success(`Đã tải xuống Handover Pack cho Acc #${account.id}`);
    } catch (err: any) {
      toast.error(err?.message || "Lỗi xuất Handover Pack");
    } finally {
      setExporting(false);
    }
  };

  const handleResetPassword = async () => {
    setResettingPwd(true);
    try {
      const res = await resetAccountPassword(account.id, {
        new_password: resetCustomPwd.trim() || null,
        monitor: "secondary",
        auto_relogin_after: true,
      });
      if (res?.success) {
        toast.success(res.message || `Đã đổi mật khẩu Acc #${account.id}`);
        setShowResetPwd(false);
        setResetCustomPwd("");
        await onUpdated();
      } else {
        toast.error(res?.message || `Đổi mật khẩu Acc #${account.id} chưa thành công`);
      }
    } catch (err: any) {
      toast.error(err?.message || `Lỗi đổi mật khẩu Acc #${account.id}`);
    } finally {
      setResettingPwd(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm">
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-lg bg-slate-950 border-l border-slate-800 h-full flex flex-col shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/80">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-pink-500/15 border border-pink-500/30 flex items-center justify-center text-pink-400 font-mono font-bold text-xs">
              #{account.id}
            </div>
            <div>
              <h3 className="text-sm font-bold text-white flex items-center gap-2">
                {account.display_name || account.username || `Tài khoản #${account.id}`}
              </h3>
              <p className="text-[11px] text-slate-400 font-mono">
                @{account.username || "chưa_đặt_id"} • Port CDP :{account.debug_port || 9222 + account.id}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 transition"
            aria-label="Đóng"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {/* Quick Actions: Warmup & Handover */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="text-xs font-bold text-white flex items-center gap-1.5">
                <Flame className="w-4 h-4 text-amber-400" />
                Quy trình Warmup chuẩn 3 ngày
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setShowResetPwd((v) => !v)}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-violet-600/20 hover:bg-violet-600/40 text-violet-300 border border-violet-500/40 text-[11px] font-semibold transition"
                  title="Đổi mật khẩu TikTok qua Quên mật khẩu"
                >
                  <KeyRound className="w-3 h-3" />
                  Đổi mật khẩu
                </button>
                <button
                  type="button"
                  onClick={handleExportHandover}
                  disabled={exporting}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-600/20 hover:bg-indigo-600/40 text-indigo-300 border border-indigo-500/40 text-[11px] font-semibold transition disabled:opacity-50"
                >
                  {exporting ? <RefreshCw className="w-3 h-3 animate-spin" /> : <Download className="w-3 h-3" />}
                  Xuất Handover Pack
                </button>
              </div>
            </div>
            {showResetPwd && (
              <div className="rounded-lg border border-violet-500/30 bg-violet-950/20 p-3 space-y-2">
                <div className="text-[11px] text-violet-200 font-semibold">
                  Đặt lại mật khẩu qua Quên mật khẩu (Mở trình duyệt trực tiếp)
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={resetCustomPwd}
                    onChange={(e) => setResetCustomPwd(e.target.value)}
                    placeholder="Bỏ trống để tự sinh mật khẩu mạnh ngẫu nhiên..."
                    className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-violet-500"
                  />
                  <button
                    type="button"
                    disabled={resettingPwd}
                    onClick={handleResetPassword}
                    className="px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 disabled:opacity-50 text-white text-xs font-bold inline-flex items-center gap-1.5 transition"
                  >
                    {resettingPwd ? <RefreshCw className="w-3 h-3 animate-spin" /> : <KeyRound className="w-3 h-3" />}
                    {resettingPwd ? "Đang chạy..." : "Bắt đầu"}
                  </button>
                </div>
              </div>
            )}
            <div className="grid grid-cols-3 gap-2">
              {[1, 2, 3].map((day) => (
                <button
                  key={day}
                  type="button"
                  disabled={warmingDay !== null}
                  onClick={() => handleWarmup(day)}
                  className="px-3 py-2 rounded-lg bg-slate-950 hover:bg-amber-950/50 border border-slate-800 hover:border-amber-600/60 text-xs font-semibold text-amber-300 transition disabled:opacity-50 flex items-center justify-center gap-1.5"
                >
                  {warmingDay === day ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Flame className="w-3.5 h-3.5" />}
                  Warmup D{day}
                </button>
              ))}
            </div>
            {account.readiness_reason && (
              <div className="text-[11px] text-slate-400 bg-slate-950/70 border border-slate-800/80 rounded-lg px-3 py-2">
                <span className="text-slate-300 font-semibold">Đánh giá Readiness:</span> {account.readiness_reason}
              </div>
            )}
          </div>

          {/* Deep Antidetect Fingerprint Inspector & Portability */}
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <span>Antidetect Fingerprint ({fpMeta?.browser_engine || account.browser_engine || "PATCHRIGHT"})</span>
              </div>
              {fpMeta?.validation && (
                <span
                  className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                    fpMeta.validation.risk_score === 0
                      ? "bg-emerald-500/15 text-emerald-400"
                      : "bg-amber-500/15 text-amber-300"
                  }`}
                >
                  Risk {fpMeta.validation.risk_score}/100
                </span>
              )}
            </div>
            {fpMeta?.fingerprint && (
              <div className="text-[11px] font-mono text-slate-400 space-y-0.5 bg-slate-950/70 p-2.5 rounded-lg border border-slate-800/80">
                <div className="truncate">GPU: {fpMeta.fingerprint.webgl?.renderer || "-"}</div>
                <div>
                  OS: {fpMeta.fingerprint.os || "windows"} • TZ: {fpMeta.fingerprint.timezone || "Asia/Ho_Chi_Minh"} • {fpMeta.fingerprint.hardwareConcurrency || 8}c/{fpMeta.fingerprint.deviceMemory || 8}GB
                </div>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={fpBusy}
                onClick={async () => {
                  setFpBusy(true);
                  try {
                    const r = await autofixAccountFingerprint(account.id);
                    setFpMeta((prev) => ({ ...prev, ...r }));
                    toast.success("Đã Auto-Fix Fingerprint sạch nhất quán");
                    await onUpdated();
                  } catch (e: any) {
                    toast.error(e?.message || "Lỗi Auto-Fix");
                  } finally {
                    setFpBusy(false);
                  }
                }}
                className="px-2.5 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 text-emerald-300 text-[11px] font-semibold inline-flex items-center gap-1"
              >
                <Sparkles className="w-3 h-3" /> Auto-Fix
              </button>
              <button
                type="button"
                disabled={fpBusy}
                onClick={async () => {
                  setFpBusy(true);
                  try {
                    const nextEng = (fpMeta?.browser_engine || account.browser_engine) === "CAMOUFOX_CPP" ? "PATCHRIGHT" : "CAMOUFOX_CPP";
                    const r = await randomizeAccountFingerprint(account.id, nextEng, "windows");
                    setFpMeta(r);
                    toast.success(`Đã đổi sang ${nextEng} & sinh Fingerprint mới`);
                    await onUpdated();
                  } catch (e: any) {
                    toast.error(e?.message || "Lỗi đổi Fingerprint");
                  } finally {
                    setFpBusy(false);
                  }
                }}
                className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] font-medium inline-flex items-center gap-1"
              >
                <RefreshCw className="w-3 h-3" /> Đổi Engine / Randomize
              </button>
              <button
                type="button"
                onClick={async () => {
                  try {
                    await downloadAccountExportZip(account.id);
                    toast.success(`Đã tải gói Profile .ZIP cho Acc #${account.id}`);
                  } catch (e: any) {
                    toast.error(e?.message || "Lỗi tải Profile .ZIP");
                  }
                }}
                className="px-2.5 py-1.5 rounded-lg bg-sky-600/20 hover:bg-sky-600/30 border border-sky-500/30 text-sky-300 text-[11px] font-semibold inline-flex items-center gap-1 ml-auto"
              >
                <Archive className="w-3 h-3" /> Xuất .ZIP Profile
              </button>
            </div>
          </div>

          {/* Edit Form */}
          <form id="account-detail-form" onSubmit={handleSave} className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-[11px] font-medium text-slate-400 flex items-center gap-1">
                  <User className="w-3 h-3" /> Tên hiển thị (Display Name)
                </label>
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                />
              </div>
              <div>
                <label className="text-[11px] font-medium text-slate-400">TikTok ID (@username)</label>
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-pink-500"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-[11px] font-medium text-slate-400 flex items-center gap-1">
                  <Tag className="w-3 h-3 text-pink-400" /> Ngách nội dung (Niche)
                </label>
                <select
                  value={nicheId}
                  onChange={(e) => setNicheId(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                >
                  <option value="">-- Chưa gán Ngách --</option>
                  {niches.map((n) => (
                    <option key={n.id} value={n.id}>
                      #{n.id} — {n.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="text-[11px] font-medium text-slate-400 flex items-center gap-1">
                  <Globe className="w-3 h-3 text-emerald-400" /> Proxy VN
                </label>
                <select
                  value={proxyId}
                  onChange={(e) => setProxyId(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-pink-500"
                >
                  <option value="">-- Direct (Không Proxy) --</option>
                  {proxies.map((p) => (
                    <option key={p.id} value={p.id}>
                      #{p.id} {p.host}:{p.port} ({p.status})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-[11px] font-medium text-slate-400">Tên Lô (Batch)</label>
                <input
                  type="text"
                  value={batchName}
                  onChange={(e) => setBatchName(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-pink-500"
                />
              </div>
              <div>
                <label className="text-[11px] font-medium text-slate-400">Trạng thái vòng đời</label>
                <select
                  value={status}
                  onChange={(e) => setStatus(e.target.value)}
                  className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-pink-500"
                >
                  <option value="NEW">NEW</option>
                  <option value="IDLE">IDLE</option>
                  <option value="WARMING_UP">WARMING_UP</option>
                  <option value="WARMING_D1">WARMING_D1</option>
                  <option value="WARMING_D2">WARMING_D2</option>
                  <option value="WARMING_D3">WARMING_D3</option>
                  <option value="ACTIVE">ACTIVE</option>
                  <option value="SETUP_DONE">SETUP_DONE</option>
                  <option value="TARGET_REACHED">TARGET_REACHED</option>
                  <option value="PAUSED">PAUSED</option>
                  <option value="PAUSED_HUMAN">PAUSED_HUMAN</option>
                  <option value="SHADOWBAN_SUSPECT">SHADOWBAN_SUSPECT</option>
                  <option value="BANNED">BANNED</option>
                  <option value="EXPIRED">EXPIRED</option>
                </select>
              </div>
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-400 flex items-center gap-1">
                <FolderOpen className="w-3 h-3 text-amber-400" /> Thư mục Video riêng của kênh
              </label>
              <input
                type="text"
                value={videoFolder}
                onChange={(e) => setVideoFolder(e.target.value)}
                placeholder="VD: F:\Youtube Shorts\Kenh_01"
                className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-pink-500"
              />
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-400">Tiểu sử (Bio)</label>
              <textarea
                rows={2}
                value={bio}
                onChange={(e) => setBio(e.target.value)}
                className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
              />
            </div>

            <div>
              <label className="text-[11px] font-medium text-slate-400 flex items-center gap-1">
                <FileText className="w-3 h-3" /> Ghi chú nội bộ (Notes)
              </label>
              <textarea
                rows={3}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
              />
            </div>
          </form>
        </div>

        {/* Footer */}
        <div className="px-6 py-4 border-t border-slate-800 bg-slate-900/80 flex items-center justify-end gap-3">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium transition"
          >
            Hủy
          </button>
          <button
            type="submit"
            form="account-detail-form"
            disabled={saving}
            className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 transition"
          >
            {saving ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            Lưu thay đổi
          </button>
        </div>
      </div>
    </div>
  );
}
