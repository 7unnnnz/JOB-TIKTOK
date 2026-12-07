"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, Info, RefreshCw, ScrollText, XCircle } from "lucide-react";
import { fetchActivityLogs } from "@/lib/api";

interface ActivityLogItem {
  id: number;
  account_id?: number | null;
  job_id?: number | null;
  level: string;
  action: string;
  message: string;
  created_at?: string | null;
}

export function ActivityLogPanel({
  compact = false,
  defaultLimit = 25,
}: {
  compact?: boolean;
  defaultLimit?: number;
}) {
  const [items, setItems] = useState<ActivityLogItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [levelFilter, setLevelFilter] = useState<string>("");
  const [actionFilter, setActionFilter] = useState<string>("");
  const [accountFilter, setAccountFilter] = useState<string>("");

  const loadLogs = async () => {
    setLoading(true);
    try {
      const parsedAcc = accountFilter.trim() ? Number(accountFilter.trim()) : undefined;
      const res = await fetchActivityLogs({
        level: levelFilter || undefined,
        action: actionFilter.trim() || undefined,
        account_id: Number.isFinite(parsedAcc) ? parsedAcc : undefined,
        limit: defaultLimit,
        offset: 0,
      });
      setItems(res?.items || []);
      setTotal(res?.total || 0);
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadLogs();
  }, [levelFilter]);

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ScrollText className="w-4 h-4 text-pink-400" />
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200">
            Nhật ký hoạt động (Audit Log)
          </h3>
          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
            {total} bản ghi
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={levelFilter}
            onChange={(e) => setLevelFilter(e.target.value)}
            className="bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-slate-200"
          >
            <option value="">Mọi mức độ</option>
            <option value="INFO">INFO</option>
            <option value="WARN">WARN</option>
            <option value="ERROR">ERROR</option>
          </select>

          {!compact && (
            <>
              <input
                type="text"
                value={actionFilter}
                onChange={(e) => setActionFilter(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && loadLogs()}
                placeholder="Lọc action (VD: PUBLISH_OK)..."
                className="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1 text-slate-200 w-44 font-mono"
              />
              <input
                type="number"
                value={accountFilter}
                onChange={(e) => setAccountFilter(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && loadLogs()}
                placeholder="Acc ID"
                className="bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-slate-200 w-24 font-mono"
              />
            </>
          )}

          <button
            type="button"
            onClick={loadLogs}
            className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 flex items-center gap-1"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>Tải lại</span>
          </button>
        </div>
      </div>

      <div className={`${compact ? "max-h-64" : "max-h-96"} overflow-y-auto divide-y divide-slate-800/60 text-xs`}>
        {items.length === 0 ? (
          <div className="p-6 text-center text-slate-500">Chưa có bản ghi nhật ký hoạt động nào.</div>
        ) : (
          items.map((item) => {
            const lvl = (item.level || "INFO").toUpperCase();
            return (
              <div key={item.id} className="px-4 py-2.5 flex items-start justify-between gap-3 hover:bg-slate-800/30">
                <div className="flex items-start gap-2.5 min-w-0">
                  {lvl === "ERROR" ? (
                    <XCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                  ) : lvl === "WARN" ? (
                    <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                  ) : (
                    <Info className="w-4 h-4 text-sky-400 shrink-0 mt-0.5" />
                  )}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`px-1.5 py-0.5 rounded font-mono text-[10px] font-bold ${
                          lvl === "ERROR"
                            ? "bg-rose-500/15 text-rose-300"
                            : lvl === "WARN"
                            ? "bg-amber-500/15 text-amber-300"
                            : "bg-sky-500/15 text-sky-300"
                        }`}
                      >
                        {item.action}
                      </span>
                      {item.account_id != null && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 font-mono text-[10px]">
                          Acc #{item.account_id}
                        </span>
                      )}
                      {item.job_id != null && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 font-mono text-[10px]">
                          Job #{item.job_id}
                        </span>
                      )}
                    </div>
                    <p className="text-slate-300 mt-1 break-words">{item.message}</p>
                  </div>
                </div>
                <span className="text-[10px] text-slate-500 font-mono whitespace-nowrap shrink-0">
                  {item.created_at ? new Date(item.created_at).toLocaleString("vi-VN") : "-"}
                </span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
