"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  Users,
  Globe2,
  Video,
  UploadCloud,
  BarChart3,
  Settings,
  Sparkles,
  KeyRound,
  ShieldCheck,
  CalendarClock,
  Fingerprint,
} from "lucide-react";
import { API_BASE, apiFetch } from "@/lib/api";

const NAV_GROUPS = [
  {
    label: "Vận hành chính",
    items: [
      { name: "Tổng quan", href: "/", icon: LayoutDashboard },
      { name: "Tài khoản", href: "/accounts", icon: Users },
      { name: "Antidetect Browser", href: "/browsers", icon: Fingerprint },
      { name: "Kho Cookie & Session", href: "/vault", icon: KeyRound },
      { name: "Proxy VN", href: "/proxies", icon: Globe2 },
    ],
  },
  {
    label: "Sản xuất & Xuất bản",
    items: [
      { name: "CHECK Video", href: "/checker", icon: ShieldCheck },
      { name: "Nội dung & Ngách", href: "/content", icon: Video },
      { name: "Đăng Bài", href: "/publish", icon: UploadCloud },
      { name: "Lịch Tự Động", href: "/scheduler", icon: CalendarClock },
    ],
  },
  {
    label: "Phân tích & Công cụ",
    items: [
      { name: "Thống kê & Check View", href: "/analytics", icon: BarChart3 },
      { name: "Cấu hình hệ thống", href: "/settings", icon: Settings },
    ],
  },
];

export function Sidebar() {
  const pathname = usePathname();
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);
  const [sysMetrics, setSysMetrics] = useState<{
    cpu_percent?: number;
    ram_percent?: number;
    gpu_name?: string | null;
    ffmpeg_nvenc_available?: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let mounted = true;
    let inFlight = false;

    const pollStatus = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const res = await apiFetch(`${API_BASE}/system/metrics`, {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!mounted) return;
        if (res.ok) {
          const data = await res.json();
          setBackendOnline(true);
          setSysMetrics(data);
        } else {
          setBackendOnline(false);
        }
      } catch {
        if (mounted) setBackendOnline(false);
      } finally {
        inFlight = false;
      }
    };

    pollStatus();
    const timer = setInterval(pollStatus, 8000);
    return () => {
      mounted = false;
      clearInterval(timer);
      controller.abort();
    };
  }, []);

  return (
    <aside className="w-64 bg-slate-900 border-r border-slate-800 flex flex-col h-screen fixed left-0 top-0 select-none z-30">
      {/* Brand Header */}
      <div className="p-5 border-b border-slate-800 flex items-center space-x-3">
        <div className="w-9 h-9 rounded-lg bg-gradient-to-tr from-pink-500 via-rose-500 to-amber-500 flex items-center justify-center shadow-lg shadow-pink-500/20">
          <Sparkles className="w-5 h-5 text-white" />
        </div>
        <div>
          <h1 className="font-bold text-base tracking-wide text-white flex items-center gap-1.5">
            TikTok Auto{" "}
            <span className="text-[10px] bg-pink-500/20 text-pink-400 px-1.5 py-0.5 rounded font-mono font-medium">
              v2.0
            </span>
          </h1>
          <p className="text-xs text-slate-400">100% Local Engine</p>
        </div>
      </div>

      {/* Nav list */}
      <nav className="flex-1 p-3 space-y-4 overflow-y-auto">
        {NAV_GROUPS.map((group) => (
          <div key={group.label} className="space-y-1">
            <div className="px-3 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              {group.label}
            </div>
            {group.items.map((item) => {
              const Icon = item.icon;
              const isActive = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`flex items-center gap-3 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                    isActive
                      ? "bg-pink-600 text-white shadow-md shadow-pink-600/25"
                      : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/60"
                  }`}
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span>{item.name}</span>
                </Link>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Footer System Status (Real-time metrics) */}
      <div className="p-4 border-t border-slate-800 bg-slate-950/40 space-y-1.5">
        <div className="flex items-center justify-between text-xs">
          <span
            className={`flex items-center gap-1.5 font-medium ${
              backendOnline === false
                ? "text-rose-400"
                : backendOnline === true
                ? "text-emerald-400"
                : "text-slate-400"
            }`}
          >
            <span
              className={`w-2 h-2 rounded-full ${
                backendOnline === false
                  ? "bg-rose-500"
                  : backendOnline === true
                  ? "bg-emerald-500 animate-pulse"
                  : "bg-slate-500"
              }`}
            ></span>
            {backendOnline === false
              ? "Backend Offline"
              : backendOnline === true
              ? "Backend Online"
              : "Đang kiểm tra..."}
          </span>
          <span className="font-mono text-slate-500">:8001</span>
        </div>
        {sysMetrics && (
          <div className="text-[11px] text-slate-400 flex items-center justify-between font-mono">
            <span>CPU: {Math.round(sysMetrics.cpu_percent ?? 0)}%</span>
            <span>RAM: {Math.round(sysMetrics.ram_percent ?? 0)}%</span>
          </div>
        )}
        <div className="text-[11px] text-slate-500 flex items-center justify-between">
          <span>GPU NVENC:</span>
          <span
            className={`font-mono font-medium truncate max-w-[130px] ${
              backendOnline !== true
                ? "text-slate-500"
                : sysMetrics?.ffmpeg_nvenc_available
                ? "text-emerald-400"
                : "text-amber-400"
            }`}
            title={sysMetrics?.gpu_name || undefined}
          >
            {backendOnline !== true
              ? "Offline"
              : sysMetrics?.ffmpeg_nvenc_available
              ? (sysMetrics?.gpu_name ? `${sysMetrics.gpu_name.replace(/^NVIDIA\s+GeForce\s+/i, "")}` : "NVENC Active")
              : "CPU libx264"}
          </span>
        </div>
      </div>
    </aside>
  );
}
