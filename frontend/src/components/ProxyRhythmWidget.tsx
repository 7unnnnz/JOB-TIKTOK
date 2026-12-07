"use client";

import { useEffect, useState } from "react";
import { Activity, Clock, Database, Radio, RefreshCw, ShieldCheck } from "lucide-react";
import { fetchProxyRhythm } from "@/lib/api";
import { usePolling } from "@/hooks/usePolling";

interface ProxyRhythmSnapshot {
  persisted?: boolean;
  active_proxies?: Record<
    string,
    { account_id: number; task_type: string; exit_ip?: string | null; elapsed_sec: number }
  >;
  waiting_accounts?: Array<{
    proxy_id: number;
    account_id: number;
    task_type: string;
    reason?: string;
    remaining_sec?: number;
  }>;
  cooldown_proxies?: Record<
    string,
    {
      last_account_id: number;
      last_task_type: string;
      exit_ip?: string | null;
      elapsed_sec: number;
      publish_remaining_sec: number;
      fyp_remaining_sec: number;
    }
  >;
  proxies?: Record<
    string,
    { id: number; name: string; host_port: string; exit_ip?: string | null; status?: string; trust_grade?: string | null }
  >;
}

function fmtMMSS(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

export function ProxyRhythmWidget({ compact = false }: { compact?: boolean }) {
  const [snap, setSnap] = useState<ProxyRhythmSnapshot | null>(null);
  const [fetchedAtMs, setFetchedAtMs] = useState<number>(Date.now());
  const [nowMs, setNowMs] = useState<number>(Date.now());
  const [loading, setLoading] = useState<boolean>(false);

  const loadSnapshot = async () => {
    setLoading(true);
    try {
      const data = await fetchProxyRhythm();
      setSnap(data);
      const t = Date.now();
      setFetchedAtMs(t);
      setNowMs(t);
    } catch {
      // ignore transient error
    } finally {
      setLoading(false);
    }
  };

  usePolling(loadSnapshot, 5000, true, true);

  // Local 1s tick for smooth countdown timers between 5s polls
  useEffect(() => {
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      setNowMs(Date.now());
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  const driftSec = Math.max(0, (nowMs - fetchedAtMs) / 1000);
  const activeEntries = Object.entries(snap?.active_proxies || {});
  const waitingList = snap?.waiting_accounts || [];
  const cooldownEntries = Object.entries(snap?.cooldown_proxies || {})
    .map(([pid, info]) => ({
      pid,
      info,
      pubRem: Math.max(0, (info.publish_remaining_sec || 0) - driftSec),
      fypRem: Math.max(0, (info.fyp_remaining_sec || 0) - driftSec),
    }))
    .filter((x) => x.pubRem > 0 || x.fypRem > 0)
    .sort((a, b) => b.pubRem - a.pubRem);

  const metaOf = (pid: string | number) => snap?.proxies?.[String(pid)];

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Radio className="w-4 h-4 text-cyan-400" />
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200">
            Điều phối nhịp Proxy Realtime (Anti-Overlap &amp; Cooldown)
          </h3>
          {snap?.persisted && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
              <Database className="w-3 h-3" />
              SQLite Persistent
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 text-[11px]">
          <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 font-mono">
            Đang chạy: {activeEntries.length}
          </span>
          <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 font-mono">
            Đang chờ: {waitingList.length}
          </span>
          <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 font-mono">
            Hạ nhiệt IP: {cooldownEntries.length}
          </span>
          <button
            type="button"
            onClick={loadSnapshot}
            className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
            title="Làm mới trạng thái Proxy Rhythm"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {activeEntries.length === 0 && waitingList.length === 0 && cooldownEntries.length === 0 ? (
        <div className="flex items-center gap-2 text-xs text-slate-400 bg-slate-950/60 border border-slate-800/80 rounded-lg px-3 py-2.5">
          <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>Toàn bộ kho Proxy đang rảnh và hết cooldown — sẵn sàng nhận tác vụ ngay lập tức.</span>
        </div>
      ) : (
        <div className={`grid grid-cols-1 ${compact ? "lg:grid-cols-2" : "lg:grid-cols-3"} gap-3 text-xs`}>
          {/* Active proxies */}
          <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 space-y-2">
            <div className="text-[11px] font-semibold text-emerald-400 flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5" />
              Proxy đang giữ khóa ({activeEntries.length})
            </div>
            {activeEntries.length === 0 ? (
              <div className="text-[11px] text-slate-500 italic">Không có tác vụ nào đang chiếm Proxy.</div>
            ) : (
              <div className="space-y-1.5 max-h-40 overflow-y-auto pr-1">
                {activeEntries.map(([pid, info]) => {
                  const m = metaOf(pid);
                  return (
                    <div
                      key={pid}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded bg-emerald-950/30 border border-emerald-800/40"
                    >
                      <div className="truncate">
                        <div className="font-semibold text-slate-200 truncate">
                          {m?.name || `Proxy #${pid}`} • Acc #{info.account_id}
                        </div>
                        <div className="text-[10px] text-slate-400 font-mono truncate">
                          {info.task_type} {info.exit_ip || m?.exit_ip ? `• IP ${info.exit_ip || m?.exit_ip}` : ""}
                        </div>
                      </div>
                      <span className="font-mono text-[11px] text-emerald-300 shrink-0">
                        {fmtMMSS((info.elapsed_sec || 0) + driftSec)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Waiting accounts */}
          <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 space-y-2">
            <div className="text-[11px] font-semibold text-amber-400 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5" />
              Kênh đang xếp hàng đợi Proxy ({waitingList.length})
            </div>
            {waitingList.length === 0 ? (
              <div className="text-[11px] text-slate-500 italic">Không có kênh nào bị chặn chờ nhịp.</div>
            ) : (
              <div className="space-y-1.5 max-h-40 overflow-y-auto pr-1">
                {waitingList.map((w, idx) => {
                  const m = metaOf(w.proxy_id);
                  return (
                    <div
                      key={`${w.proxy_id}-${w.account_id}-${idx}`}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded bg-amber-950/30 border border-amber-800/40"
                    >
                      <div className="truncate">
                        <div className="font-semibold text-slate-200 truncate">
                          Acc #{w.account_id} → {m?.name || `Proxy #${w.proxy_id}`}
                        </div>
                        <div className="text-[10px] text-slate-400 truncate">
                          {w.reason || w.task_type}
                        </div>
                      </div>
                      {typeof w.remaining_sec === "number" && w.remaining_sec > 0 && (
                        <span className="font-mono text-[11px] text-amber-300 shrink-0">
                          {fmtMMSS(Math.max(0, w.remaining_sec - driftSec))}
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Cooldown countdowns */}
          <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 space-y-2">
            <div className="text-[11px] font-semibold text-sky-400 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5" />
              Cooldown giãn cách chéo tài khoản ({cooldownEntries.length})
            </div>
            {cooldownEntries.length === 0 ? (
              <div className="text-[11px] text-slate-500 italic">Không có Proxy nào đang trong thời gian hạ nhiệt.</div>
            ) : (
              <div className="space-y-1.5 max-h-40 overflow-y-auto pr-1">
                {cooldownEntries.map(({ pid, info, pubRem, fypRem }) => {
                  const m = metaOf(pid);
                  return (
                    <div
                      key={pid}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded bg-sky-950/30 border border-sky-800/40"
                    >
                      <div className="truncate">
                        <div className="font-semibold text-slate-200 truncate">
                          {m?.name || `Proxy #${pid}`} (sau Acc #{info.last_account_id})
                        </div>
                        <div className="text-[10px] text-slate-400 font-mono truncate">
                          {info.exit_ip || m?.host_port || info.last_task_type}
                        </div>
                      </div>
                      <div className="text-right font-mono text-[10px] shrink-0">
                        {pubRem > 0 && <div className="text-sky-300">Đăng: {fmtMMSS(pubRem)}</div>}
                        {fypRem > 0 && <div className="text-slate-400">FYP: {fmtMMSS(fypRem)}</div>}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
