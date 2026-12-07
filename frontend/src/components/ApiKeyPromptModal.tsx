"use client";

import { useEffect, useState } from "react";
import { KeyRound, ShieldAlert, X } from "lucide-react";
import { clearStoredApiToken, getStoredApiToken, setStoredApiToken } from "@/lib/api";

/**
 * Modal nhập LOCAL_API_TOKEN tự mở duy nhất khi Backend trả về HTTP 401.
 * Khi LOCAL_API_TOKEN rỗng (chế độ 1-click mặc định), modal này hoàn toàn ẩn.
 */
export function ApiKeyPromptModal() {
  const [open, setOpen] = useState(false);
  const [token, setToken] = useState("");
  const [remember, setRemember] = useState(true);

  useEffect(() => {
    const onAuthRequired = () => {
      setToken(getStoredApiToken());
      setOpen(true);
    };
    window.addEventListener("jt:auth-required", onAuthRequired);
    return () => window.removeEventListener("jt:auth-required", onAuthRequired);
  }, []);

  if (!open) return null;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = token.trim();
    if (!cleaned) return;
    setStoredApiToken(cleaned, remember);
    setOpen(false);
    window.location.reload();
  };

  return (
    <div className="fixed inset-0 z-[100] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-md rounded-2xl border border-amber-500/40 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2.5 text-amber-300 font-bold text-sm">
            <ShieldAlert className="w-5 h-5 text-amber-400" />
            <span>Yêu cầu khóa truy cập Local API (X-API-Key)</span>
          </div>
          <button
            type="button"
            onClick={() => setOpen(false)}
            className="text-slate-400 hover:text-white p-1 rounded-lg"
            aria-label="Đóng"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4 text-xs">
          <p className="text-slate-300 leading-relaxed">
            Backend đang bật bảo vệ <code className="text-amber-300">LOCAL_API_TOKEN</code>. Vui lòng nhập mã token cấu hình trong file <code>.env</code> để tiếp tục sử dụng giao diện.
          </p>

          <div>
            <label className="block text-slate-300 font-medium mb-1.5">LOCAL_API_TOKEN</label>
            <div className="relative">
              <KeyRound className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="password"
                autoFocus
                required
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="Dán mã LOCAL_API_TOKEN..."
                className="w-full pl-9 pr-3 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white font-mono focus:outline-none focus:border-amber-500"
              />
            </div>
          </div>

          <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
              className="rounded border-slate-700 accent-amber-500"
            />
            <span>Ghi nhớ trên trình duyệt này (localStorage)</span>
          </label>

          <div className="flex items-center justify-between pt-2 border-t border-slate-800">
            <button
              type="button"
              onClick={() => {
                clearStoredApiToken();
                setToken("");
              }}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
            >
              Xóa token cũ
            </button>
            <button
              type="submit"
              className="px-4 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-bold"
            >
              Lưu &amp; Tải lại
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
