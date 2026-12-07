"use client";

import { useState } from "react";
import Link from "next/link";
import { Header } from "@/components/Header";
import { ActivityLogPanel } from "@/components/ActivityLogPanel";
import { usePolling } from "@/hooks/usePolling";
import { fetchOverview, fetchAccounts } from "@/lib/api";
import { 
  Users, 
  Flame, 
  PlayCircle, 
  AlertTriangle, 
  EyeOff, 
  Trophy, 
  Plus, 
  CalendarClock,
  ShieldCheck, 
  Cpu, 
  HardDrive,
  Zap,
  Globe2,
  Rocket
} from "lucide-react";

export default function DashboardOverview() {
  const [overview, setOverview] = useState<any>(null);
  const [accounts, setAccounts] = useState<any[]>([]);

  const loadData = async () => {
    const [ov, accs] = await Promise.all([
      fetchOverview(),
      fetchAccounts()
    ]);
    setOverview(ov);
    setAccounts(Array.isArray(accs) ? accs : []);
  };

  usePolling(loadData, 10000, true, true);

  const metrics = overview?.system_metrics;

  const cards = [
    {
      title: "Tổng tài khoản",
      value: overview?.total_accounts ?? 0,
      sub: "Đã nạp vào hệ thống",
      icon: Users,
      color: "from-blue-500/20 to-blue-600/10 text-blue-400 border-blue-500/20"
    },
    {
      title: "Đang ngâm (Warm-up)",
      value: overview?.warming_accounts ?? 0,
      sub: "Lướt FYP & định hình ngách VN",
      icon: Flame,
      color: "from-amber-500/20 to-amber-600/10 text-amber-400 border-amber-500/20"
    },
    {
      title: "Đang hoạt động",
      value: overview?.active_accounts ?? 0,
      sub: "Đăng video Ca Trưa & Tối",
      icon: PlayCircle,
      color: "from-emerald-500/20 to-emerald-600/10 text-emerald-400 border-emerald-500/20"
    },
    {
      title: "Cần gỡ tay (Checkpoint)",
      value: overview?.need_human_accounts ?? 0,
      sub: "Captcha / Die cookie / Xác minh",
      icon: AlertTriangle,
      color: "from-rose-500/20 to-rose-600/10 text-rose-400 border-rose-500/20"
    },
    {
      title: "Nghi ngờ 0 View",
      value: overview?.suspect_shadowban_accounts ?? 0,
      sub: ">= 2 video < 50 views",
      icon: EyeOff,
      color: "from-purple-500/20 to-purple-600/10 text-purple-400 border-purple-500/20"
    },
    {
      title: "Mục tiêu 1.000 Followers",
      value: overview?.target_reached_accounts ?? 0,
      sub: "Sẵn sàng xuất gói bàn giao",
      icon: Trophy,
      color: "from-yellow-500/20 to-yellow-600/10 text-yellow-400 border-yellow-500/20"
    }
  ];

  return (
    <div className="flex-1 flex flex-col">
      <Header 
        title="Bảng điều khiển Tổng quan" 
        description="Theo dõi thời gian thực tình trạng tài khoản, lịch trình và phần cứng máy Local"
        metrics={metrics}
        onRefresh={loadData}
      />

      <div className="p-6 space-y-6">
        {/* KPI Grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
          {cards.map((c, idx) => {
            const Icon = c.icon;
            return (
              <div 
                key={idx}
                className={`p-4 rounded-xl border bg-gradient-to-b ${c.color} bg-slate-900/60 backdrop-blur shadow-sm flex flex-col justify-between`}
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-300">{c.title}</span>
                  <Icon className="w-4 h-4 opacity-80" />
                </div>
                <div className="mt-3">
                  <div className="text-2xl font-bold tracking-tight text-white">{c.value}</div>
                  <div className="text-[11px] text-slate-400 mt-1">{c.sub}</div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Hardware & Automation Health Banner */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {/* Hardware Status */}
          <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
            <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
              <Zap className="w-4 h-4 text-pink-500" />
              Tài nguyên Phần cứng Local
            </h3>
            <div className="space-y-3">
              {/* RAM */}
              <div>
                <div className="flex justify-between text-xs text-slate-300 mb-1">
                  <span className="flex items-center gap-1.5"><HardDrive className="w-3.5 h-3.5 text-amber-400" /> RAM Sử dụng:</span>
                  <span className="font-mono">{metrics?.ram_used_gb ?? 0} GB / {metrics?.ram_total_gb ?? 32} GB ({metrics?.ram_percent ?? 0}%)</span>
                </div>
                <div className="w-full bg-slate-800 h-2 rounded-full overflow-hidden">
                  <div 
                    className="bg-amber-500 h-full transition-all duration-500" 
                    style={{ width: `${metrics?.ram_percent ?? 0}%` }}
                  />
                </div>
              </div>

              {/* CPU */}
              <div>
                <div className="flex justify-between text-xs text-slate-300 mb-1">
                  <span className="flex items-center gap-1.5"><Cpu className="w-3.5 h-3.5 text-sky-400" /> CPU Tải:</span>
                  <span className="font-mono">{metrics?.cpu_percent ?? 0}%</span>
                </div>
                <div className="w-full bg-slate-800 h-2 rounded-full overflow-hidden">
                  <div 
                    className="bg-sky-500 h-full transition-all duration-500" 
                    style={{ width: `${metrics?.cpu_percent ?? 0}%` }}
                  />
                </div>
              </div>

              {/* GPU NVENC */}
              <div className="pt-2 border-t border-slate-800 flex items-center justify-between text-xs">
                <span className="text-slate-400">GPU Acceleration:</span>
                <span className="inline-flex items-center gap-1.5 text-emerald-400 font-medium">
                  <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
                  {metrics?.gpu_name || "NVIDIA RTX 5060"} ({metrics?.ffmpeg_nvenc_available ? "NVENC BẬT" : "Fallback CPU"})
                </span>
              </div>
            </div>
          </div>

          {/* Proxy & Network Guard */}
          <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4">
            <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
              <Globe2 className="w-4 h-4 text-sky-500" />
              Lá chắn Proxy & Mạng (VN Only)
            </h3>
            <div className="space-y-3 text-xs">
              <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
                <span className="text-slate-400">Tổng Proxy nạp:</span>
                <span className="font-mono font-medium text-white">{overview?.total_proxies ?? 0}</span>
              </div>
              <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
                <span className="text-slate-400">Proxy Sống (IP Việt Nam):</span>
                <span className="font-mono font-medium text-emerald-400">{overview?.alive_proxies ?? 0}</span>
              </div>
              <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
                <span className="text-slate-400">Cơ chế Kill Switch:</span>
                <span className="inline-flex items-center gap-1 text-emerald-400 font-semibold">
                  <ShieldCheck className="w-3.5 h-3.5" /> BẬT (Tuyệt đối chặn rò rỉ IP nhà)
                </span>
              </div>
              <div className="text-[11px] text-slate-500">
                Trình duyệt chỉ khởi chạy khi xác nhận đúng IP vùng Việt Nam (UTC+7 / vi-VN).
              </div>
            </div>
          </div>

          {/* Quick Actions */}
          <div className="p-5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-4 flex flex-col justify-between">
            <div>
              <h3 className="text-sm font-semibold text-slate-200 mb-2">Thao tác Nhanh</h3>
              <p className="text-xs text-slate-400">Quản lý và kích hoạt các tác vụ tự động hàng loạt.</p>
            </div>
            <div className="space-y-2">
              <Link 
                href="/publish" 
                className="w-full flex items-center justify-center gap-2 px-3 py-2.5 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-medium transition shadow-md shadow-pink-600/20"
              >
                <Rocket className="w-4 h-4" /> Trung tâm Đăng bài ngay
              </Link>
              <div className="grid grid-cols-2 gap-2">
                <Link 
                  href="/accounts" 
                  className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition"
                >
                  <Plus className="w-3.5 h-3.5 text-pink-400" /> Tài khoản
                </Link>
                <Link 
                  href="/scheduler" 
                  className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition"
                >
                  <CalendarClock className="w-3.5 h-3.5 text-sky-400" /> Lịch Tự Động
                </Link>
              </div>
            </div>
          </div>
        </div>

        {/* Recent Accounts Table */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
          <div className="p-4 border-b border-slate-800 flex items-center justify-between">
            <div>
              <h3 className="text-sm font-semibold text-slate-200">Danh sách Tài khoản gần đây</h3>
              <p className="text-xs text-slate-400">Cập nhật trạng thái vân tay phần cứng và tình trạng phiên</p>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-xs text-slate-500 font-mono">
                Hiển thị {Math.min(10, accounts.length)} / {accounts.length} acc
              </span>
              <Link href="/accounts" className="text-xs text-pink-400 hover:text-pink-300 font-medium">
                Xem tất cả →
              </Link>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/60 text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="p-3">ID</th>
                  <th className="p-3">Kênh / Username</th>
                  <th className="p-3">Lô (Batch)</th>
                  <th className="p-3">Trình duyệt</th>
                  <th className="p-3">Dấu vân tay (Fingerprint)</th>
                  <th className="p-3">Cookie</th>
                  <th className="p-3">Trạng thái</th>
                  <th className="p-3">Followers</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-300">
                {accounts.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="p-8 text-center text-slate-500">
                      Chưa có tài khoản nào. Hãy bấm "Thêm tài khoản & Nạp Cookie" để bắt đầu!
                    </td>
                  </tr>
                ) : (
                  accounts.slice(0, 10).map((acc) => {
                    let fp = null;
                    try {
                      fp = acc.fingerprint_config_json ? JSON.parse(acc.fingerprint_config_json) : null;
                    } catch {}

                    return (
                      <tr key={acc.id} className="hover:bg-slate-800/40 transition">
                        <td className="p-3 font-mono text-slate-500">#{acc.id}</td>
                        <td className="p-3">
                          <div className="font-medium text-white">{acc.display_name || acc.username || "Chưa đặt tên"}</div>
                          <div className="text-[11px] text-slate-500">@{acc.username || "acc_" + acc.id}</div>
                        </td>
                        <td className="p-3">
                          <span className="bg-slate-800 text-slate-300 px-2 py-0.5 rounded text-[11px]">
                            {acc.batch_name || "Default"}
                          </span>
                        </td>
                        <td className="p-3 font-mono text-[11px] text-pink-400">
                          {acc.browser_engine}
                        </td>
                        <td className="p-3 text-[11px] text-slate-400">
                          {fp ? `${fp.screen?.width}x${fp.screen?.height} | ${fp.hardwareConcurrency} Cores` : "Cố định"}
                        </td>
                        <td className="p-3">
                          <span className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                            acc.cookie_status === "VALID" || acc.cookie_status === "LIVE"
                              ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30" 
                              : acc.cookie_status === "EXPIRED"
                              ? "bg-rose-500/20 text-rose-400 border border-rose-500/30"
                              : "bg-slate-800 text-slate-400"
                          }`}>
                            {acc.cookie_status}
                          </span>
                        </td>
                        <td className="p-3">
                          <span className="bg-slate-800 text-slate-200 px-2 py-0.5 rounded text-[11px] font-medium">
                            {acc.status}
                          </span>
                        </td>
                        <td className="p-3 font-mono font-medium text-white">
                          {(acc.followers_count ?? 0).toLocaleString("vi-VN")}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Audit Log Panel */}
        <ActivityLogPanel compact defaultLimit={15} />
      </div>
    </div>
  );
}
