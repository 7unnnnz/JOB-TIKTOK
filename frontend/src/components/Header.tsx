"use client";

import { Cpu, HardDrive, RefreshCw } from "lucide-react";

interface HeaderProps {
  title: string;
  description?: string;
  metrics?: {
    cpu_percent: number;
    ram_percent: number;
    ram_used_gb: number;
    ram_total_gb: number;
    gpu_name?: string | null;
    gpu_util_percent?: number | null;
  } | null;
  onRefresh?: () => void;
}

export function Header({ title, description, metrics, onRefresh }: HeaderProps) {
  return (
    <header className="h-16 border-b border-slate-800 bg-slate-900/60 backdrop-blur px-6 flex items-center justify-between sticky top-0 z-20">
      <div>
        <h2 className="text-lg font-semibold text-white tracking-tight">{title}</h2>
        {description && <p className="text-xs text-slate-400">{description}</p>}
      </div>

      {/* Realtime Resource Badges */}
      <div className="flex items-center gap-4">
        {metrics && (
          <div className="hidden md:flex items-center gap-3 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-1.5 text-xs">
            {/* CPU */}
            <div className="flex items-center gap-1.5">
              <Cpu className="w-3.5 h-3.5 text-sky-400" />
              <span className="text-slate-400">CPU:</span>
              <span className="font-mono font-medium text-slate-200">{metrics.cpu_percent}%</span>
            </div>

            <div className="w-px h-3.5 bg-slate-800" />

            {/* RAM */}
            <div className="flex items-center gap-1.5">
              <HardDrive className="w-3.5 h-3.5 text-amber-400" />
              <span className="text-slate-400">RAM:</span>
              <span className="font-mono font-medium text-slate-200">
                {metrics.ram_used_gb}/{metrics.ram_total_gb}GB ({metrics.ram_percent}%)
              </span>
            </div>

            {metrics.gpu_name && (
              <>
                <div className="w-px h-3.5 bg-slate-800" />
                {/* GPU */}
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-emerald-400"></span>
                  <span className="text-slate-400">GPU:</span>
                  <span className="font-mono font-medium text-slate-200">
                    {metrics.gpu_util_percent ?? 0}%
                  </span>
                </div>
              </>
            )}
          </div>
        )}

        {onRefresh && (
          <button
            onClick={onRefresh}
            className="p-2 rounded-lg bg-slate-800 text-slate-300 hover:text-white hover:bg-slate-700 transition"
            title="Làm mới dữ liệu"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
        )}
      </div>
    </header>
  );
}
