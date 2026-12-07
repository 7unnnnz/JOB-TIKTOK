"use client";

import { useEffect } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";

export default function GlobalRouteError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Unhandled route error:", error);
  }, [error]);

  return (
    <div className="flex-1 flex items-center justify-center p-8 bg-slate-950 text-slate-100">
      <div className="max-w-lg w-full rounded-2xl border border-rose-500/30 bg-slate-900 p-6 space-y-4 shadow-xl">
        <div className="flex items-center gap-3 text-rose-400">
          <AlertTriangle className="w-6 h-6 shrink-0" />
          <h2 className="text-base font-bold">Đã xảy ra lỗi hiển thị giao diện</h2>
        </div>
        <p className="text-xs text-slate-300 font-mono bg-slate-950 border border-slate-800 rounded-lg p-3 break-words">
          {error?.message || "Lỗi không xác định"}
        </p>
        <button
          type="button"
          onClick={() => reset()}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-bold"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Thử tải lại trang
        </button>
      </div>
    </div>
  );
}
