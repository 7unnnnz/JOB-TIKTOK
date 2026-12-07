"use client";

import React, { useState, useEffect, useRef } from "react";
import { 
  KeyRound, 
  Copy, 
  Check, 
  Search, 
  ShieldCheck, 
  AlertTriangle, 
  RefreshCw, 
  Download, 
  ExternalLink, 
  Eye, 
  EyeOff, 
  Edit3, 
  FileText, 
  CheckCircle2, 
  X, 
  Lock, 
  Globe, 
  UserCheck, 
  Sparkles,
  ArrowRightLeft
} from "lucide-react";
import Link from "next/link";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { API_BASE, apiFetch, downloadAuthenticatedFile } from "@/lib/api";

interface VaultAccount {
  id: number;
  username: string;
  display_name: string;
  email: string;
  password?: string;
  email_pwd?: string;
  two_factor_secret?: string;
  sessionid: string;
  s_v_web_id?: string;
  cookie_raw: string;
  cookie_status: string;
  status: string;
  browser_engine: string;
  proxy_id?: number;
  proxy_str: string;
  proxy_ip?: string;
  bio?: string;
  followers_count: number;
  following_count: number;
  total_likes: number;
  updated_at?: string;
}

export default function VaultPage() {
  const toast = useToast();
  const [accounts, setAccounts] = useState<VaultAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<"ALL" | "LIVE" | "EXPIRED">("ALL");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Modal xem Full Cookie
  const [viewCookieAcc, setViewCookieAcc] = useState<VaultAccount | null>(null);

  // Modal chỉnh sửa Credentials & Cookie
  const [editAcc, setEditAcc] = useState<VaultAccount | null>(null);
  const [editSessionId, setEditSessionId] = useState("");
  const [editCookieRaw, setEditCookieRaw] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editEmailPwd, setEditEmailPwd] = useState("");
  const [edit2Fa, setEdit2Fa] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  // Hiển thị mật khẩu ẩn/hiện
  const [showPasswordIds, setShowPasswordIds] = useState<Record<number, boolean>>({});
  const [showEditSecrets, setShowEditSecrets] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadVaultData = async () => {
    setLoading(true);
    try {
      const res = await apiFetch(`${API_BASE}/accounts/vault`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.success && Array.isArray(data.accounts)) {
        setAccounts(data.accounts);
      }
    } catch (err) {
      console.error("Lỗi tải Vault:", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadVaultData();
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  const copyToClipboard = (text: string, key: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text);
    setCopiedKey(key);
    if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    copyTimerRef.current = setTimeout(() => {
      setCopiedKey(null);
    }, 2000);
  };

  const togglePasswordVisibility = (id: number) => {
    setShowPasswordIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  // Mở modal chỉnh sửa
  const handleOpenEdit = (acc: VaultAccount) => {
    setEditAcc(acc);
    setEditSessionId(acc.sessionid || "");
    setEditCookieRaw(acc.cookie_raw || "");
    setEditPassword(acc.password || "");
    setEditEmail(acc.email || "");
    setEditEmailPwd(acc.email_pwd || "");
    setEdit2Fa(acc.two_factor_secret || "");
    setShowEditSecrets(false);
  };

  // Lưu chỉnh sửa
  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editAcc) return;
    setIsSaving(true);
    try {
      const payload: any = {
        password: editPassword.trim(),
        email: editEmail.trim(),
        email_pwd: editEmailPwd.trim(),
        two_factor_secret: edit2Fa.trim(),
      };

      const nextSid = editSessionId.trim();
      const origSid = (editAcc.sessionid || "").trim();
      const nextCookie = editCookieRaw.trim();
      const origCookie = (editAcc.cookie_raw || "").trim();

      // Ưu tiên sessionid khi người dùng sửa tay ô SessionID
      if (nextSid && nextSid !== origSid) {
        payload.sessionid = nextSid;
      } else if (nextCookie && nextCookie !== origCookie) {
        payload.cookie_raw = nextCookie;
      }

      const res = await apiFetch(`${API_BASE}/accounts/${editAcc.id}/vault`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (res.ok) {
        toast.success(data.message || "Đã lưu thành công!");
        setEditAcc(null);
        await loadVaultData();
      } else {
        toast.error(data.detail || "Lỗi khi lưu thông tin!");
      }
    } catch {
      toast.error("Lỗi kết nối khi cập nhật!");
    } finally {
      setIsSaving(false);
    }
  };

  // Sao chép toàn bộ danh sách SessionID
  const handleCopyAllSessionIds = (withUsername = false) => {
    if (accounts.length === 0) return;
    const lines = accounts
      .filter((a) => a.sessionid)
      .map((a) => (withUsername ? `${a.username}|${a.sessionid}` : a.sessionid));
    copyToClipboard(lines.join("\n"), "copy-all-sid");
  };

  const confirmPlaintextExport = (label: string): boolean =>
    confirm(
      `⚠️ CẢNH BÁO BẢO MẬT — XUẤT DỮ LIỆU ${label} (PLAINTEXT)\n\n` +
        `Tệp xuất ra sẽ chứa mật khẩu, 2FA và Cookie/SessionID ở dạng văn bản thuần.\n` +
        `Hãy bảo quản tệp cẩn thận và xóa ngay khi không dùng nữa.\n\nTiếp tục tải xuống?`
    );

  const handleBackendExport = async (format: "txt" | "csv") => {
    if (!confirmPlaintextExport(format.toUpperCase())) return;
    try {
      await downloadAuthenticatedFile(
        `${API_BASE}/accounts/export?format=${format}`,
        `tiktok_accounts_${new Date().toISOString().slice(0, 10)}.${format}`
      );
      toast.success(`Đã xuất tệp ${format.toUpperCase()} thành công!`);
    } catch (err: any) {
      toast.error(err?.message || `Không thể xuất tệp ${format.toUpperCase()}`);
    }
  };

  // Xuất file dữ liệu đầy đủ
  const handleExportFullData = (format: "TXT" | "JSON") => {
    if (accounts.length === 0) return;
    if (!confirmPlaintextExport(format)) return;
    let content = "";
    let mimeType = "text/plain";
    let fileName = `tiktok_accounts_vault_${new Date().toISOString().slice(0, 10)}`;

    const cleanPipe = (val?: string | number | null) =>
      String(val ?? "").replace(/[\r\n|]+/g, " ");

    if (format === "JSON") {
      content = JSON.stringify(accounts, null, 2);
      mimeType = "application/json";
      fileName += ".json";
    } else {
      // Định dạng TXT chuẩn: UID|Password|Email|PassMail|2FA|SessionID|Cookie
      const header = "# ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE\n";
      const rows = accounts.map((a) =>
        [
          cleanPipe(a.id),
          cleanPipe(a.username),
          cleanPipe(a.password),
          cleanPipe(a.email),
          cleanPipe(a.email_pwd),
          cleanPipe(a.two_factor_secret),
          cleanPipe(a.sessionid),
          cleanPipe(a.cookie_raw),
        ].join("|")
      );
      content = header + rows.join("\n");
      fileName += ".txt";
    }

    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = fileName;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  // Bộ lọc
  const filteredAccounts = accounts.filter((a) => {
    const q = searchQuery.toLowerCase();
    const matchQuery = 
      (a.username || "").toLowerCase().includes(q) ||
      (a.email || "").toLowerCase().includes(q) ||
      (a.sessionid || "").toLowerCase().includes(q) ||
      String(a.id) === q;

    if (!matchQuery) return false;

    if (statusFilter === "LIVE") return a.cookie_status === "VALID" || a.cookie_status === "LIVE";
    if (statusFilter === "EXPIRED") return a.cookie_status === "EXPIRED";
    return true;
  });

  const totalCount = accounts.length;
  const liveCount = accounts.filter((a) => a.cookie_status === "VALID" || a.cookie_status === "LIVE").length;
  const expiredCount = accounts.filter((a) => a.cookie_status === "EXPIRED").length;
  const sidCount = accounts.filter((a) => Boolean(a.sessionid)).length;

  return (
    <div className="flex-1 flex flex-col min-h-screen bg-slate-950 text-slate-100">
      <Header 
        title="Kho Cookie & Dữ Liệu Tài Khoản (Vault)" 
        description="Lưu trữ tập trung, sao chép 1-click Cookie SessionID, Mật khẩu, 2FA và trích xuất dữ liệu tài khoản TikTok"
        onRefresh={loadVaultData}
      />

      <div className="p-6 space-y-6">
        {/* Top Navigation Tabs */}
        <div className="flex items-center gap-3 border-b border-slate-800 pb-3">
          <Link
            href="/accounts"
            className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-900 border border-transparent transition"
          >
            🎛️ Bảng Điều Khiển & Vận Hành
          </Link>
          <div className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold text-pink-300 bg-pink-950/70 border border-pink-700/60 shadow-sm">
            <KeyRound className="w-4 h-4 text-pink-400" /> Kho Cookie & SessionID
          </div>
        </div>

        {/* Stats Summary Bar */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <div className="bg-slate-900/80 border border-slate-800/80 rounded-xl p-4 flex items-center justify-between shadow-sm">
            <div>
              <p className="text-[11px] text-slate-400 font-medium">Tổng Tài Khoản</p>
              <h3 className="text-xl font-bold text-white mt-0.5">{totalCount}</h3>
            </div>
            <div className="w-9 h-9 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300">
              <UserCheck className="w-5 h-5 text-sky-400" />
            </div>
          </div>

          <div className="bg-slate-900/80 border border-purple-900/40 rounded-xl p-4 flex items-center justify-between shadow-sm">
            <div>
              <p className="text-[11px] text-purple-300 font-medium">Đã Có Cookie SessionID</p>
              <h3 className="text-xl font-bold text-purple-400 mt-0.5">{sidCount} / {totalCount}</h3>
            </div>
            <div className="w-9 h-9 rounded-lg bg-purple-950/80 border border-purple-800/50 flex items-center justify-center text-purple-300">
              <KeyRound className="w-5 h-5 text-purple-400" />
            </div>
          </div>

          <div className="bg-slate-900/80 border border-emerald-900/40 rounded-xl p-4 flex items-center justify-between shadow-sm">
            <div>
              <p className="text-[11px] text-emerald-300 font-medium">Cookie Còn Sống (LIVE)</p>
              <h3 className="text-xl font-bold text-emerald-400 mt-0.5">{liveCount}</h3>
            </div>
            <div className="w-9 h-9 rounded-lg bg-emerald-950/80 border border-emerald-800/50 flex items-center justify-center text-emerald-300">
              <CheckCircle2 className="w-5 h-5 text-emerald-400" />
            </div>
          </div>

          <div className="bg-slate-900/80 border border-rose-900/40 rounded-xl p-4 flex items-center justify-between shadow-sm">
            <div>
              <p className="text-[11px] text-rose-300 font-medium">Cần Đăng Nhập Lại (EXPIRED)</p>
              <h3 className="text-xl font-bold text-rose-400 mt-0.5">{expiredCount}</h3>
            </div>
            <div className="w-9 h-9 rounded-lg bg-rose-950/80 border border-rose-800/50 flex items-center justify-center text-rose-300">
              <AlertTriangle className="w-5 h-5 text-rose-400" />
            </div>
          </div>
        </div>

        {/* Action Toolbar & Search */}
        <div className="flex flex-col md:flex-row items-stretch md:items-center justify-between gap-3 bg-slate-900/60 border border-slate-800 rounded-xl p-3">
          <div className="flex items-center gap-2 flex-1 max-w-md">
            <div className="relative w-full">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                placeholder="Tìm Username, Email, SessionID, ID..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-lg pl-9 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-purple-500"
              />
            </div>

            {/* Filter live status */}
            <div className="flex items-center gap-1 bg-slate-950 border border-slate-800 rounded-lg p-0.5 text-xs">
              <button
                onClick={() => setStatusFilter("ALL")}
                className={`px-2.5 py-1 rounded font-medium transition ${
                  statusFilter === "ALL" ? "bg-purple-600 text-white font-bold" : "text-slate-400 hover:text-white"
                }`}
              >
                Tất cả ({totalCount})
              </button>
              <button
                onClick={() => setStatusFilter("LIVE")}
                className={`px-2 py-1 rounded font-medium transition ${
                  statusFilter === "LIVE" ? "bg-emerald-600 text-white font-bold" : "text-slate-400 hover:text-white"
                }`}
              >
                LIVE ({liveCount})
              </button>
              <button
                onClick={() => setStatusFilter("EXPIRED")}
                className={`px-2 py-1 rounded font-medium transition ${
                  statusFilter === "EXPIRED" ? "bg-rose-600 text-white font-bold" : "text-slate-400 hover:text-white"
                }`}
              >
                EXPIRED ({expiredCount})
              </button>
            </div>
          </div>

          {/* Export & Bulk Copy actions */}
          <div className="flex items-center gap-2">
            <button
              onClick={() => handleCopyAllSessionIds(false)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-purple-950/80 hover:bg-purple-900 text-purple-300 border border-purple-700/60 text-xs font-semibold shadow-sm transition"
              title="Sao chép danh sách mã sessionid của toàn bộ tài khoản"
            >
              {copiedKey === "copy-all-sid" ? (
                <>
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                  <span className="text-emerald-400">Đã Copy Tất Cả!</span>
                </>
              ) : (
                <>
                  <Copy className="w-3.5 h-3.5" />
                  <span>Copy Tất Cả SessionID</span>
                </>
              )}
            </button>

            <button
              type="button"
              onClick={() => handleBackendExport("txt")}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 transition"
              title="Tải về file TXT đầy đủ từ Backend (bao gồm Backup Email, Client ID, Proxy, Thư mục video)"
            >
              <Download className="w-3.5 h-3.5" /> Xuất TXT Full
            </button>

            <button
              type="button"
              onClick={() => handleBackendExport("csv")}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 transition"
              title="Tải về file CSV Excel đầy đủ từ Backend"
            >
              <Download className="w-3.5 h-3.5 text-emerald-400" /> Xuất CSV
            </button>

            <button
              onClick={() => handleExportFullData("JSON")}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 transition"
              title="Tải về file JSON chuẩn"
            >
              <FileText className="w-3.5 h-3.5" /> Xuất JSON
            </button>

            <button
              onClick={loadVaultData}
              disabled={loading}
              className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 transition"
              title="Làm mới dữ liệu"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin text-purple-400" : ""}`} />
            </button>
          </div>
        </div>

        {/* Main Vault Table */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/80 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                  <th className="p-3 w-12 text-center">ID</th>
                  <th className="p-3">Tài khoản & Email</th>
                  <th className="p-3 min-w-[280px] bg-purple-950/20 text-purple-300 border-x border-purple-900/30">
                    ⭐ Cookie SessionID (Ưu Tiên)
                  </th>
                  <th className="p-3 min-w-[200px]">Mật Khẩu & 2FA Token</th>
                  <th className="p-3 w-36">Proxy & Engine</th>
                  <th className="p-3 w-28 text-center">Trạng Thái</th>
                  <th className="p-3 w-24 text-right">Thao Tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 text-xs">
                {filteredAccounts.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="p-8 text-center text-slate-500">
                      Không tìm thấy tài khoản nào phù hợp bộ lọc.
                    </td>
                  </tr>
                ) : (
                  filteredAccounts.map((acc) => {
                    const isPwdVisible = Boolean(showPasswordIds[acc.id]);
                    const isSidCopied = copiedKey === `sid-${acc.id}`;
                    const isFullCookieCopied = copiedKey === `full-${acc.id}`;
                    const isPassCopied = copiedKey === `pass-${acc.id}`;

                    return (
                      <tr 
                        key={acc.id} 
                        className="hover:bg-slate-800/40 transition-colors group"
                      >
                        {/* ID */}
                        <td className="p-3 text-center font-mono font-bold text-slate-400">
                          #{acc.id}
                        </td>

                        {/* Username & Email */}
                        <td className="p-3">
                          <div className="space-y-1">
                            <div className="flex items-center gap-1.5">
                              <span className="font-bold text-white tracking-wide text-xs">
                                {acc.username || `Acc #${acc.id}`}
                              </span>
                              {acc.username && (
                                <a
                                  href={`https://www.tiktok.com/@${encodeURIComponent(acc.username.replace(/^@/, ""))}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-slate-500 hover:text-pink-400 transition"
                                  title="Mở trang cá nhân trên TikTok"
                                >
                                  <ExternalLink className="w-3 h-3" />
                                </a>
                              )}
                            </div>

                            {acc.email && (
                              <div className="flex items-center gap-1 text-[11px] text-slate-400 font-mono">
                                <span>📧 {acc.email}</span>
                              </div>
                            )}

                            {acc.bio && (
                              <p className="text-[10px] text-slate-500 truncate max-w-[200px]" title={acc.bio}>
                                {acc.bio}
                              </p>
                            )}
                          </div>
                        </td>

                        {/* ⭐ CỘT SESSIONID (ƯU TIÊN) */}
                        <td className="p-3 bg-purple-950/10 border-x border-purple-900/20">
                          <div className="space-y-1.5">
                            {acc.sessionid ? (
                              <div className="flex items-center justify-between gap-2 bg-slate-950 border border-purple-800/50 rounded-lg p-1.5 shadow-inner">
                                <div className="font-mono text-purple-300 font-bold tracking-wider text-[11px] truncate select-all">
                                  {acc.sessionid}
                                </div>
                                <button
                                  onClick={() => copyToClipboard(acc.sessionid, `sid-${acc.id}`)}
                                  className={`px-2 py-1 rounded text-[10px] font-bold flex items-center gap-1 transition shrink-0 ${
                                    isSidCopied 
                                      ? "bg-emerald-600 text-white" 
                                      : "bg-purple-900/80 hover:bg-purple-800 text-purple-200 border border-purple-700/60"
                                  }`}
                                  title="Sao chép 32 ký tự SessionID"
                                >
                                  {isSidCopied ? (
                                    <>
                                      <Check className="w-3 h-3" /> Đã Copy
                                    </>
                                  ) : (
                                    <>
                                      <Copy className="w-3 h-3" /> Copy SID
                                    </>
                                  )}
                                </button>
                              </div>
                            ) : (
                              <div className="text-[11px] text-rose-400 font-mono italic">
                                ✕ Chưa có sessionid
                              </div>
                            )}

                            <div className="flex items-center justify-between text-[10px] text-slate-400 pt-0.5">
                              {acc.s_v_web_id ? (
                                <span className="text-emerald-400 font-mono flex items-center gap-1" title={acc.s_v_web_id}>
                                  ✓ Có vé Captcha (s_v_web_id)
                                </span>
                              ) : (
                                <span className="text-slate-500 font-mono">Chưa có vé s_v_web_id</span>
                              )}

                              <button
                                onClick={() => setViewCookieAcc(acc)}
                                className="text-sky-400 hover:text-sky-300 underline font-medium"
                              >
                                Xem Full Cookie
                              </button>
                            </div>
                          </div>
                        </td>

                        {/* Mật Khẩu & 2FA */}
                        <td className="p-3">
                          <div className="space-y-1.5">
                            {/* Password */}
                            <div className="flex items-center gap-1.5">
                              <span className="text-slate-400 text-[10px] w-8">Pass:</span>
                              {acc.password ? (
                                <div className="flex items-center gap-1 font-mono text-[11px] text-slate-200 bg-slate-950 px-1.5 py-0.5 rounded border border-slate-800">
                                  <span>{isPwdVisible ? acc.password : "••••••••"}</span>
                                  <button
                                    onClick={() => togglePasswordVisibility(acc.id)}
                                    className="text-slate-400 hover:text-white ml-1"
                                    title={isPwdVisible ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                                  >
                                    {isPwdVisible ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
                                  </button>
                                  <button
                                    onClick={() => copyToClipboard(acc.password || "", `pass-${acc.id}`)}
                                    className="text-slate-400 hover:text-white"
                                    title="Copy mật khẩu"
                                  >
                                    {isPassCopied ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                                  </button>
                                </div>
                              ) : (
                                <span className="text-slate-600 text-[10px] italic">Không có</span>
                              )}
                            </div>

                            {/* 2FA / Refresh Token */}
                            <div className="flex items-center gap-1.5">
                              <span className="text-slate-400 text-[10px] w-8">2FA:</span>
                              {acc.two_factor_secret ? (
                                <div className="flex items-center gap-1 text-[10px] font-mono text-amber-300 bg-amber-950/40 px-1.5 py-0.5 rounded border border-amber-800/40 max-w-[150px]">
                                  <span className="truncate">{acc.two_factor_secret.slice(0, 15)}...</span>
                                  <button
                                    onClick={() => copyToClipboard(acc.two_factor_secret || "", `2fa-${acc.id}`)}
                                    className="text-amber-400 hover:text-white shrink-0 ml-1"
                                    title="Copy toàn bộ chuỗi 2FA Token"
                                  >
                                    {copiedKey === `2fa-${acc.id}` ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                                  </button>
                                </div>
                              ) : (
                                <span className="text-slate-600 text-[10px] italic">Không có</span>
                              )}
                            </div>
                          </div>
                        </td>

                        {/* Proxy & Engine */}
                        <td className="p-3">
                          <div className="space-y-1">
                            <span className="inline-flex items-center gap-1 text-emerald-400 text-[11px] font-mono">
                              <Globe className="w-3 h-3 text-emerald-400" /> {acc.proxy_str}
                            </span>
                            <div>
                              {acc.browser_engine === "CAMOUFOX_CPP" ? (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-orange-950/80 text-orange-300 border border-orange-600/70">
                                  🦊 Camoufox (C++ Firefox)
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-amber-950/80 text-amber-300 border border-amber-600/70">
                                  ⚡ Chrome (Patchright)
                                </span>
                              )}
                            </div>
                          </div>
                        </td>

                        {/* Cookie Status */}
                        <td className="p-3 text-center">
                          {acc.cookie_status === "VALID" || acc.cookie_status === "LIVE" ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-950 text-emerald-400 border border-emerald-700 shadow-sm">
                              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> {acc.cookie_status}
                            </span>
                          ) : acc.cookie_status === "EXPIRED" ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-950 text-rose-300 border border-rose-700 shadow-sm animate-pulse">
                              <span className="w-1.5 h-1.5 rounded-full bg-rose-400"></span> EXPIRED
                            </span>
                          ) : acc.cookie_status === "CAPTCHA" ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-950 text-amber-300 border border-amber-700 shadow-sm">
                              <span className="w-1.5 h-1.5 rounded-full bg-amber-400"></span> CAPTCHA
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-800 text-slate-300 border border-slate-700">
                              <span className="w-1.5 h-1.5 rounded-full bg-slate-400"></span> {acc.cookie_status || "UNCHECKED"}
                            </span>
                          )}
                        </td>

                        {/* Actions */}
                        <td className="p-3 text-right">
                          <button
                            onClick={() => handleOpenEdit(acc)}
                            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-purple-400 transition"
                            title="Chỉnh sửa SessionID, Cookie, Mật khẩu"
                          >
                            <Edit3 className="w-3.5 h-3.5" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* MODAL XEM FULL COOKIE */}
      {viewCookieAcc && (
        <div className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl">
            <div className="p-4 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <KeyRound className="w-5 h-5 text-purple-400" />
                <h3 className="font-bold text-white text-sm">
                  Full Cookie - Acc #{viewCookieAcc.id} (@{viewCookieAcc.username})
                </h3>
              </div>
              <button 
                onClick={() => setViewCookieAcc(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-4 flex-1 overflow-y-auto space-y-3">
              {/* Highlight SessionID */}
              <div className="bg-purple-950/60 border border-purple-700/60 rounded-xl p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                  Mã SessionID độc lập:
                </span>
                <div className="flex items-center justify-between gap-2 mt-1">
                  <span className="font-mono text-purple-200 font-bold text-xs select-all">
                    {viewCookieAcc.sessionid || "Chưa có"}
                  </span>
                  {viewCookieAcc.sessionid && (
                    <button
                      onClick={() => copyToClipboard(viewCookieAcc.sessionid, "modal-sid")}
                      className="px-2 py-1 rounded bg-purple-800 hover:bg-purple-700 text-white text-xs font-semibold flex items-center gap-1 transition"
                    >
                      {copiedKey === "modal-sid" ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                      {copiedKey === "modal-sid" ? "Đã copy" : "Copy"}
                    </button>
                  )}
                </div>
              </div>

              {/* Full Cookie text */}
              <div>
                <label className="text-xs font-semibold text-slate-300 mb-1 block">
                  Chuỗi Cookie đầy đủ (Full Cookie String / JSON):
                </label>
                <textarea
                  readOnly
                  value={viewCookieAcc.cookie_raw}
                  rows={10}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs font-mono text-slate-300 select-all focus:outline-none"
                />
              </div>
            </div>

            <div className="p-4 border-t border-slate-800 bg-slate-950/40 flex items-center justify-between">
              <span className="text-[11px] text-slate-500">
                Độ dài: {(viewCookieAcc.cookie_raw || "").length} ký tự
              </span>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => copyToClipboard(viewCookieAcc.cookie_raw, "modal-full-cookie")}
                  className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white font-bold text-xs flex items-center gap-1.5 shadow-md shadow-pink-600/30 transition"
                >
                  {copiedKey === "modal-full-cookie" ? (
                    <>
                      <Check className="w-3.5 h-3.5" /> Đã Copy Full Cookie!
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" /> Copy Toàn Bộ Cookie
                    </>
                  )}
                </button>
                <button
                  onClick={() => setViewCookieAcc(null)}
                  className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium transition"
                >
                  Đóng
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* MODAL CHỈNH SỬA CREDENTIALS & COOKIE */}
      {editAcc && (
        <div className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-xl max-h-[90vh] flex flex-col shadow-2xl">
            <div className="p-4 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Edit3 className="w-5 h-5 text-purple-400" />
                <h3 className="font-bold text-white text-sm">
                  Chỉnh sửa Thông tin & Cookie - Acc #{editAcc.id} (@{editAcc.username})
                </h3>
              </div>
              <button 
                onClick={() => setEditAcc(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleSaveEdit} className="p-4 flex-1 overflow-y-auto space-y-4">
              {/* SessionID ưu tiên */}
              <div className="bg-purple-950/40 border border-purple-800/60 rounded-xl p-3">
                <label className="text-xs font-bold text-purple-300 block mb-1">
                  ⭐ Mã Cookie SessionID (32 ký tự):
                </label>
                <input
                  type="text"
                  value={editSessionId}
                  onChange={(e) => setEditSessionId(e.target.value)}
                  placeholder="Dán mã sessionid mới vào đây..."
                  className="w-full bg-slate-950 border border-purple-700/80 rounded-lg px-3 py-2 text-xs font-mono text-purple-200 focus:outline-none focus:border-purple-400"
                />
                <p className="text-[10px] text-purple-400/80 mt-1">
                  💡 Nếu bạn chỉ dán SessionID mới, hệ thống sẽ tự động ghép thông minh vào chuỗi Cookie hiện tại.
                </p>
              </div>

              {/* Password */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs font-medium text-slate-300">Mật khẩu TikTok:</label>
                  <button
                    type="button"
                    onClick={() => setShowEditSecrets((v) => !v)}
                    className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-white"
                  >
                    {showEditSecrets ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    {showEditSecrets ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                  </button>
                </div>
                <input
                  type={showEditSecrets ? "text" : "password"}
                  autoComplete="new-password"
                  value={editPassword}
                  onChange={(e) => setEditPassword(e.target.value)}
                  placeholder="Nhập mật khẩu tài khoản..."
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500 font-mono"
                />
              </div>

              {/* Email & Pass Mail */}
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-xs font-medium text-slate-300 block mb-1">Email Hotmail/Outlook:</label>
                  <input
                    type="text"
                    value={editEmail}
                    onChange={(e) => setEditEmail(e.target.value)}
                    placeholder="example@hotmail.com"
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500 font-mono"
                  />
                </div>
                <div>
                  <label className="text-xs font-medium text-slate-300 block mb-1">Mật khẩu Email:</label>
                  <input
                    type={showEditSecrets ? "text" : "password"}
                    autoComplete="new-password"
                    value={editEmailPwd}
                    onChange={(e) => setEditEmailPwd(e.target.value)}
                    placeholder="Mật khẩu hộp thư..."
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500 font-mono"
                  />
                </div>
              </div>

              {/* 2FA Token */}
              <div>
                <label className="text-xs font-medium text-slate-300 block mb-1">
                  2FA Secret / Microsoft Refresh Token:
                </label>
                <textarea
                  value={edit2Fa}
                  onChange={(e) => setEdit2Fa(e.target.value)}
                  placeholder="Mã TOTP 2FA hoặc token OAuth2 MsaArtifacts..."
                  rows={2}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500 font-mono"
                />
              </div>

              {/* Full Cookie Raw */}
              <div>
                <label className="text-xs font-medium text-slate-300 block mb-1">
                  Chuỗi Cookie đầy đủ (Tùy chọn):
                </label>
                <textarea
                  value={editCookieRaw}
                  onChange={(e) => setEditCookieRaw(e.target.value)}
                  placeholder="Dán toàn bộ cookie chuỗi hoặc JSON vào đây nếu có..."
                  rows={4}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500 font-mono"
                />
              </div>

              <div className="pt-2 flex items-center justify-end gap-2 border-t border-slate-800">
                <button
                  type="button"
                  onClick={() => setEditAcc(null)}
                  className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium transition"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={isSaving}
                  className="px-4 py-2 rounded-lg bg-purple-600 hover:bg-purple-500 text-white text-xs font-bold transition flex items-center gap-1.5 shadow-md shadow-purple-600/30"
                >
                  {isSaving ? "Đang lưu..." : "Lưu Thay Đổi"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
