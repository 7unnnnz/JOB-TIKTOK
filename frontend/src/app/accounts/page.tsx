"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { AccountDetailDrawer } from "@/components/AccountDetailDrawer";
import { usePolling } from "@/hooks/usePolling";
import { 
  fetchAccounts,
  bulkArchiveAccounts,
  fetchProxies, 
  fetchNiches,
  NicheItem,
  API_BASE,
  apiFetch,
  downloadAuthenticatedFile,
  triggerRunFyp,
  triggerStopFyp,
  triggerBulkRunFyp,
  triggerBulkStopFyp,
  triggerSetupProfile,
  triggerBulkSetupProfile,
  triggerCheckProfileAssets,
  triggerRandomizeUserIds,
  triggerDeepAudit,
  setAccountReadinessGroup,
  fetchLiveAccountStatuses,
  cleanupBrowserLocks,
  triggerScrapeStats,
  triggerCheckAccountStatus,
  triggerBulkCheckStatus,
  triggerCheckManualSessionsStatus,
  triggerAutoRelogin,
  triggerBulkAutoRelogin,
  triggerRecreateProfilesDeep,
  triggerVerifySession,
  triggerHideVideosPrivate,
  fetchHidePrivateStatus,
  stopHideVideosPrivate,
  bulkResetAccountsPassword,
  fetchResetPasswordStatus,
  stopResetPasswordTask,
  syncAccountsAntidetect,
  importAccountZip,
  fetchSyncStatus,
  startWindowSync,
  stopWindowSync,
  syncBroadcastUrl,
  syncBroadcastReload,
} from "@/lib/api";
import ActionExecutionModal, { ActionConfig } from "@/components/ActionExecutionModal";
import { 
  Plus, 
  Trash2, 
  ExternalLink, 
  RefreshCw, 
  Key, 
  KeyRound,
  Lock,
  Shield, 
  FileText, 
  LayoutGrid, 
  SquareX, 
  MonitorPlay,
  Flame,
  UserCheck,
  Sparkles,
  Wrench,
  Activity,
  CheckCircle2,
  AlertTriangle,
  Clock,
  Square,
  Play,
  ShieldCheck,
  Users,
  Heart,
  BarChart3,
  Camera,
  Cpu,
  Search,
  SlidersHorizontal,
  Upload,
  Archive,
  ArchiveRestore,
  EyeOff,
  X
} from "lucide-react";

export default function AccountsPage() {
  const toast = useToast();
  const [accounts, setAccounts] = useState<any[]>([]);
  const [proxies, setProxies] = useState<any[]>([]);
  const [niches, setNiches] = useState<NicheItem[]>([]);
  const [activeManualSessions, setActiveManualSessions] = useState<number[]>([]);
  const [activeSessionsDetails, setActiveSessionsDetails] = useState<Record<string, any>>({});
  const [showAddModal, setShowAddModal] = useState(false);
  const [showBulkModal, setShowBulkModal] = useState(false);
  const [detailAccount, setDetailAccount] = useState<any | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [cookieStatusFilter, setCookieStatusFilter] = useState<string>("ALL");
  const isFetchingSessionsRef = useRef(false);
  const isFetchingLiveRef = useRef(false);
  const autoReloginTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [loading, setLoading] = useState(false);
  const [isBulkOpening, setIsBulkOpening] = useState(false);
  const [isBulkClosing, setIsBulkClosing] = useState(false);
  const [isBulkFypRunning, setIsBulkFypRunning] = useState(false);
  const [isBulkSetupRunning, setIsBulkSetupRunning] = useState(false);
  const [isRandomizingIds, setIsRandomizingIds] = useState(false);
  const [liveStatuses, setLiveStatuses] = useState<Record<string, any>>({});
  const [isCleaningLocks, setIsCleaningLocks] = useState(false);
  const [selectedAccIds, setSelectedAccIds] = useState<number[]>([]);
  const [selectedEmptySlots, setSelectedEmptySlots] = useState<number[]>([]);
  const [targetSingleSlot, setTargetSingleSlot] = useState<number | null>(null);
  const [targetBulkSlots, setTargetBulkSlots] = useState<number[]>([]);
  const [isCheckingStatus, setIsCheckingStatus] = useState(false);
  const [isCheckingAssets, setIsCheckingAssets] = useState(false);
  const [isAutoRelogining, setIsAutoRelogining] = useState(false);
  const [isRecreatingProfiles, setIsRecreatingProfiles] = useState(false);
  const [isSyncingAntidetect, setIsSyncingAntidetect] = useState(false);
  const [isImportingZip, setIsImportingZip] = useState(false);
  const zipFileInputRef = useRef<HTMLInputElement | null>(null);
  const [winSyncActive, setWinSyncActive] = useState(false);
  const [winSyncMasterId, setWinSyncMasterId] = useState<string>("");
  const [winSyncSlaveIds, setWinSyncSlaveIds] = useState<string[]>([]);
  const [winSyncMode, setWinSyncMode] = useState<"cdp_dom" | "win32_os">("cdp_dom");
  const [winSyncUrl, setWinSyncUrl] = useState("https://www.tiktok.com");
  const [isDeepAuditing, setIsDeepAuditing] = useState(false);
  const [hideStatus, setHideStatus] = useState<any | null>(null);
  const [showHidePrivateModal, setShowHidePrivateModal] = useState(false);
  const [hideMaxViews, setHideMaxViews] = useState<number>(200);
  const [hideMinAgeHours, setHideMinAgeHours] = useState<number>(24);
  const [hideIncludeLowViews, setHideIncludeLowViews] = useState<boolean>(true);
  const [hideIncludeRestricted, setHideIncludeRestricted] = useState<boolean>(true);
  const [hideMonitor, setHideMonitor] = useState<"primary" | "secondary">("secondary");
  const prevHideRunningRef = useRef<boolean>(false);
  const [resetPwdStatus, setResetPwdStatus] = useState<any | null>(null);
  const [showResetPwdModal, setShowResetPwdModal] = useState(false);
  const [resetPwdTargetIds, setResetPwdTargetIds] = useState<number[]>([]);
  const [resetPwdCustom, setResetPwdCustom] = useState("");
  const [resetPwdMonitor, setResetPwdMonitor] = useState<"primary" | "secondary">("secondary");
  const [resetPwdAutoRelogin, setResetPwdAutoRelogin] = useState<boolean>(true);
  const prevResetPwdRunningRef = useRef<boolean>(false);
  const [activeGroup, setActiveGroup] = useState<number | "all" | "READY" | "WARMUP" | "ARCHIVED">(1);

  const getAccountSlot = (a: any) => Number(a.slot_number || a.id);
  const getSlotById = (accId: number) => {
    const found = accounts.find((a) => a.id === accId);
    return found ? getAccountSlot(found) : accId;
  };
  const isMissingAvtOrBio = (a: any) =>
    a.has_avatar === false ||
    a.has_bio === false ||
    (a.has_avatar == null && !a.avatar_path) ||
    (a.has_bio == null && !a.bio);
  const activeAccounts = accounts.filter((a) => !a.is_archived);
  const archivedAccounts = accounts.filter((a) => Boolean(a.is_archived));
  // Chỉ tính maxAccountSlot trên activeAccounts để acc trong Kho lưu trữ (ID >= 1001) không làm nổ >100 nút Nhóm
  const maxAccountSlot = activeAccounts.reduce((max, a) => Math.max(max, getAccountSlot(a) || 0), 0);
  const totalGroups = Math.max(1, Math.ceil(maxAccountSlot / 10));
  const groupNumbers = Array.from({ length: totalGroups }, (_, idx) => idx + 1);
  const readyAccountsCount = activeAccounts.filter((a) => (a.readiness_group || "WARMUP") === "READY").length;
  const warmupAccountsCount = activeAccounts.length - readyAccountsCount;
  const groupFilteredAccounts =
    activeGroup === "ARCHIVED"
      ? archivedAccounts
      : activeGroup === "all"
      ? activeAccounts
      : activeGroup === "READY"
      ? activeAccounts.filter((a) => (a.readiness_group || "WARMUP") === "READY")
      : activeGroup === "WARMUP"
      ? activeAccounts.filter((a) => (a.readiness_group || "WARMUP") !== "READY")
      : activeAccounts.filter((a) => Math.ceil((getAccountSlot(a) || 1) / 10) === activeGroup);

  const displayedAccounts = groupFilteredAccounts.filter((a) => {
    if (cookieStatusFilter !== "ALL") {
      if (cookieStatusFilter === "LIVE_OK") {
        if (a.cookie_status !== "LIVE" && a.cookie_status !== "VALID") return false;
      } else if (a.cookie_status !== cookieStatusFilter) {
        return false;
      }
    }
    const q = searchQuery.trim().toLowerCase();
    if (!q) return true;
    return (
      String(a.id).includes(q) ||
      String(getAccountSlot(a)).includes(q) ||
      (a.username || "").toLowerCase().includes(q) ||
      (a.display_name || "").toLowerCase().includes(q) ||
      (a.batch_name || "").toLowerCase().includes(q) ||
      (a.notes || "").toLowerCase().includes(q)
    );
  });

  // Single Form states
  const [username, setUsername] = useState("");
  const [batchName, setBatchName] = useState("Batch_01");
  const [cookieRaw, setCookieRaw] = useState("");
  const [proxyId, setProxyId] = useState<number | undefined>(undefined);
  const [browserEngine, setBrowserEngine] = useState("PATCHRIGHT");

  // Bulk Form states
  const [bulkText, setBulkText] = useState("");
  const [bulkBatchName, setBulkBatchName] = useState("Batch_Import");
  const [bulkAutoProxy, setBulkAutoProxy] = useState(true);
  const [bulkSpecificProxyId, setBulkSpecificProxyId] = useState<number | undefined>(undefined);
  const [bulkBrowserEngine, setBulkBrowserEngine] = useState("PATCHRIGHT");

  const proxyById = new Map<number, any>(proxies.map((p) => [Number(p.id), p]));
  const proxyUsageCounts = activeAccounts.reduce<Record<number, number>>((acc, a) => {
    if (a.proxy_id) acc[Number(a.proxy_id)] = (acc[Number(a.proxy_id)] || 0) + 1;
    return acc;
  }, {});

  // Action Execution Modal State (BIG UPDATE: Trực tiếp vs Chạy ngầm)
  const [actionModalOpen, setActionModalOpen] = useState(false);
  const [actionModalLoading, setActionModalLoading] = useState(false);
  const [actionModalData, setActionModalData] = useState<{
    title: string;
    actionType: "fyp" | "relogin" | "profile_deep" | "status_check" | "setup_profile" | "scrape_stats" | "bulk_open" | "custom";
    targetCount: number;
    targetAccountNames: string[];
    onConfirm: (config: ActionConfig) => Promise<void>;
  }>({
    title: "",
    actionType: "custom",
    targetCount: 0,
    targetAccountNames: [],
    onConfirm: async () => {},
  });

  const promptAction = (
    title: string,
    actionType: "fyp" | "relogin" | "profile_deep" | "status_check" | "setup_profile" | "scrape_stats" | "bulk_open" | "custom",
    targetAccs: any[],
    onConfirm: (config: ActionConfig) => Promise<void>
  ) => {
    setActionModalData({
      title,
      actionType,
      targetCount: targetAccs.length,
      targetAccountNames: targetAccs.map((a: any) => a.username || `Acc #${a.id}`),
      onConfirm,
    });
    setActionModalOpen(true);
  };

  const fetchActiveSessions = async () => {
    if (isFetchingSessionsRef.current) return;
    isFetchingSessionsRef.current = true;
    try {
      const [res, syncRes] = await Promise.all([
        apiFetch(`${API_BASE}/accounts/manual-takeover/active`, { cache: "no-store" }),
        fetchSyncStatus().catch(() => null),
      ]);
      if (res.ok) {
        const data = await res.json();
        const activeIds: number[] = data.active_account_ids || [];
        setActiveManualSessions(activeIds);
        setActiveSessionsDetails(data.details || {});

        if (syncRes && typeof syncRes.active === "boolean") {
          setWinSyncActive(syncRes.active);
          if (syncRes.active && syncRes.master_id) {
            setWinSyncMasterId(String(syncRes.master_id));
            if (Array.isArray(syncRes.slave_ids)) {
              setWinSyncSlaveIds(syncRes.slave_ids.map(String).filter((sid: string) => sid !== String(syncRes.master_id)));
            }
            if (syncRes.mode === "cdp_dom" || syncRes.mode === "win32_os") {
              setWinSyncMode(syncRes.mode);
            }
            return;
          }
        }

        if (activeIds.length >= 2) {
          const allSessionIds = activeIds.map((id) => `acc_${id}`);
          setWinSyncMasterId((prevMaster) => {
            const nextMaster = prevMaster && allSessionIds.includes(prevMaster) ? prevMaster : allSessionIds[0];
            setWinSyncSlaveIds(allSessionIds.filter((sid) => sid !== nextMaster));
            return nextMaster;
          });
        } else {
          setWinSyncActive(false);
          setWinSyncSlaveIds([]);
        }
      }
    } catch {
      // ignore
    } finally {
      isFetchingSessionsRef.current = false;
    }
  };

  const fetchLiveStatus = async () => {
    if (isFetchingLiveRef.current) return;
    isFetchingLiveRef.current = true;
    try {
      const data = await fetchLiveAccountStatuses();
      if (data && typeof data === "object") {
        setLiveStatuses(data);
      }
    } catch {
      // ignore
    } finally {
      isFetchingLiveRef.current = false;
    }
  };

  const loadData = async () => {
    setLoading(true);
    try {
      const [accs, prxs, nchs] = await Promise.all([
        fetchAccounts({ include_archived: "true" }),
        fetchProxies(),
        fetchNiches(),
      ]);
      setAccounts(accs);
      setProxies(prxs);
      setNiches(nchs);
      await fetchActiveSessions();
      await fetchLiveStatus();
      return accs;
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
    refreshHideStatus();
    refreshResetPwdStatus();
    return () => {
      if (autoReloginTimerRef.current) clearTimeout(autoReloginTimerRef.current);
    };
  }, []);

  usePolling(fetchActiveSessions, 5000, true);
  usePolling(fetchLiveStatus, 2500, true);

  const refreshResetPwdStatus = async () => {
    try {
      const data = await fetchResetPasswordStatus();
      setResetPwdStatus(data);
      if (prevResetPwdRunningRef.current && !data?.running) {
        toast.success(
          `Đã hoàn tất đổi mật khẩu: ${data?.succeeded || 0} thành công, ${data?.failed || 0} lỗi.`
        );
        await loadData();
      }
      prevResetPwdRunningRef.current = Boolean(data?.running);
    } catch {
      // ignore
    }
  };

  usePolling(refreshResetPwdStatus, 2000, Boolean(resetPwdStatus?.running));

  const refreshHideStatus = async () => {
    try {
      const data = await fetchHidePrivateStatus();
      setHideStatus(data);
      if (prevHideRunningRef.current && !data?.running) {
        toast.success(
          `Đã hoàn tất ẩn riêng tư: ${data?.hidden_count || 0} clip thành công, ${data?.failed_count || 0} lỗi.`
        );
        await loadData();
      }
      prevHideRunningRef.current = Boolean(data?.running);
    } catch {
      // ignore
    }
  };

  usePolling(refreshHideStatus, 2000, Boolean(hideStatus?.running));

  const handleCleanupLocks = async () => {
    if (!confirm("Thao tác này sẽ đóng mọi tiến trình trình duyệt bị treo và giải phóng tài nguyên. Bạn có muốn tiếp tục?")) return;
    setIsCleaningLocks(true);
    try {
      const res = await cleanupBrowserLocks();
      alert(res.message || "Đã giải phóng và mở khóa trình duyệt thành công!");
      await loadData();
    } catch {
      alert("Lỗi khi dọn dẹp tiến trình trình duyệt!");
    } finally {
      setIsCleaningLocks(false);
    }
  };

  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await apiFetch(`${API_BASE}/accounts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: username.trim() || undefined,
          batch_name: batchName.trim() || "Batch_01",
          cookie_raw: cookieRaw.trim() || undefined,
          proxy_id: proxyId ? Number(proxyId) : undefined,
          browser_engine: browserEngine,
          target_slot: targetSingleSlot ?? undefined,
        })
      });
      if (res.ok) {
        setShowAddModal(false);
        setTargetSingleSlot(null);
        setUsername("");
        setCookieRaw("");
        loadData();
      } else {
        alert("Thêm tài khoản thất bại!");
      }
    } catch {
      alert("Lỗi kết nối tới Backend!");
    }
  };

  const handleAssignProxyToAccount = async (accountId: number, newProxyId: number | null) => {
    try {
      const res = await apiFetch(`${API_BASE}/accounts/${accountId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ proxy_id: newProxyId }),
      });
      if (res.ok) {
        const updated = await res.json().catch(() => null);
        setAccounts((prev) =>
          prev.map((a) => (a.id === accountId ? (updated || { ...a, proxy_id: newProxyId }) : a))
        );
        toast.success(`Đã cập nhật Proxy & đồng bộ WebRTC/Timezone cho Acc #${accountId}`);
      } else {
        alert("Cập nhật Proxy thất bại!");
      }
    } catch {
      alert("Lỗi kết nối tới Backend!");
    }
  };

  const handleBulkImportAccounts = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bulkText.trim()) {
      alert("Vui lòng dán danh sách tài khoản!");
      return;
    }

    try {
      const res = await apiFetch(`${API_BASE}/accounts/bulk-import-text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_text: bulkText,
          batch_name: bulkBatchName.trim() || "Batch_Import",
          auto_assign_proxies: bulkAutoProxy,
          proxy_id: bulkSpecificProxyId || undefined,
          browser_engine: bulkBrowserEngine,
          target_slots: targetBulkSlots.length > 0 ? targetBulkSlots : undefined,
        })
      });
      const data = await res.json();
      if (res.ok) {
        alert(`Nhập hàng loạt thành công!\n- Tổng phân tích: ${data.total_parsed} tài khoản\n- Đã thêm mới: ${data.imported_count} tài khoản\n- Bỏ qua trùng lặp: ${data.skipped_count}`);
        setShowBulkModal(false);
        setTargetBulkSlots([]);
        setSelectedEmptySlots([]);
        setBulkText("");
        loadData();
      } else {
        alert(data.detail || "Nhập tài khoản thất bại!");
      }
    } catch {
      alert("Lỗi kết nối tới Backend!");
    }
  };

  const handleVerifySession = async (id: number) => {
    const acc = accounts.find((a) => a.id === id);
    promptAction(
      `Kiểm tra phiên (Verify Session) cho Acc #${id}`,
      "status_check",
      acc ? [acc] : [{ id, username: `Acc #${id}` }],
      async (config) => {
        setActionModalLoading(true);
        try {
          const data = await triggerVerifySession(id, {
            headless: config.mode === "background",
            monitor: config.monitor
          });
          alert(
            `KẾT QUẢ KIỂM TRA PHIÊN ACC #${id}:\n\n` +
            `• Trạng thái Cookie: ${data.cookie_status}\n` +
            `• Phương thức: ${config.mode === "direct" ? `Trực tiếp (${config.monitor === "primary" ? "Màn chính" : "Màn phụ"})` : "Chạy ngầm"}\n` +
            `• Thông báo: ${data.message || (data.is_alive ? "Phiên hợp lệ" : "Phiên hết hạn")}`
          );
          await loadData();
        } catch {
          alert("Lỗi khi kiểm tra phiên tài khoản!");
        } finally {
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };



  const handleManualTakeover = async (id: number) => {
    try {
      const res = await apiFetch(`${API_BASE}/accounts/${id}/manual-takeover`, { method: "POST" });
      const data = await res.json();
      if (res.ok) {
        alert(
          `ĐÃ MỞ TRÌNH DUYỆT THỦ CÔNG CHO ACC #${id}\n\n` +
          `• IP thực tế phát hiện trong trình duyệt: ${data.real_ip || 'Đang kiểm tra'} (${data.country || 'VN'})\n` +
          `• Trạng thái Proxy: AN TOÀN 100% (Không rò rỉ IP thật)\n` +
          `• Đã gắn thanh HUD kiểm tra IP trực tiếp trên góc phải màn hình TikTok!\n` +
          `• Bạn có thể bấm nút "Soi Whoer" ngay trên thanh HUD để kiểm tra độ ẩn danh.`
        );
      } else {
        alert(data.detail || data.message || "Lỗi khi mở trình duyệt thủ công!");
      }
      fetchActiveSessions();
      loadData();
    } catch {
      alert("Lỗi khi mở trình duyệt thủ công!");
    }
  };

  const handleCloseManual = async (id: number) => {
    try {
      await apiFetch(`${API_BASE}/accounts/${id}/close-manual`, { method: "POST" });
      await fetchActiveSessions();
      await loadData();
    } catch {
      // silently handle
    }
  };

  const handleBulkOpenManual = () => {
    const baseList = selectedAccIds.length > 0
      ? accounts.filter((a) => selectedAccIds.includes(a.id))
      : displayedAccounts;
    if (baseList.length === 0) {
      alert("Chưa có tài khoản nào trong nhóm đang chọn để mở trình duyệt!");
      return;
    }
    const targetAccounts = baseList.slice(0, 10);
    promptAction(
      `Mở ${targetAccounts.length} Cửa Sổ Lắp Màn Hình`,
      "bulk_open",
      targetAccounts,
      async (config) => {
        setActionModalLoading(true);
        setIsBulkOpening(true);
        try {
          const res = await apiFetch(`${API_BASE}/accounts/manual-takeover/bulk-open`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              account_ids: targetAccounts.map((a) => a.id),
              max_accounts: targetAccounts.length,
              cols: 5,
              rows: 2,
              monitor: config.monitor,
            }),
          });
          const data = await res.json();
          if (res.ok) {
            const ipSummary = (data.opened_accounts || [])
              .map((a: any) => `• Acc #${a.id} (@${a.username || a.id}): IP ${a.real_ip || 'Unknown'} (${a.country || 'VN'})`)
              .join("\n");

            alert(
              `${data.message}\n` +
              `- Số trình duyệt đã mở: ${data.opened_count}\n` +
              `- Bố cục: ${data.grid_layout}\n` +
              `- Màn hình: ${config.monitor === "primary" ? "Màn hình chính (Display 1)" : "Màn hình phụ (Display 2)"}\n\n` +
              `DANH SÁCH IP THỰC TẾ TRONG TỪNG TRÌNH DUYỆT:\n${ipSummary}\n\n` +
              `Khi hoàn tất phiên, bạn có thể bấm nút "Đóng Tất Cả (${data.opened_count})" màu đỏ để lưu Cookie an toàn.`
            );
          } else {
            alert(data.detail || "Không thể mở hàng loạt trình duyệt!");
          }
        } catch {
          alert("Lỗi kết nối tới Backend khi yêu cầu mở hàng loạt!");
        } finally {
          setIsBulkOpening(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
          await fetchActiveSessions();
          await loadData();
        }
      }
    );
  };

  const handleBulkCloseManual = async () => {
    const activeCount = activeManualSessions.length;
    if (activeCount === 0) {
      alert("Hiện không có trình duyệt thủ công nào đang mở.");
      return;
    }

    setIsBulkClosing(true);
    try {
      const res = await apiFetch(`${API_BASE}/accounts/manual-takeover/bulk-close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (res.ok) {
        alert(data.message || `Đã lưu cookie và đóng ${data.closed_count} trình duyệt an toàn.`);
      } else {
        alert(data.detail || "Lỗi khi đóng hàng loạt trình duyệt!");
      }
    } catch {
      alert("Lỗi kết nối tới Backend khi yêu cầu đóng trình duyệt!");
    } finally {
      setIsBulkClosing(false);
      await fetchActiveSessions();
      await loadData();
    }
  };

  const handleScrapeStats = async (accId: number) => {
    const acc = accounts.find((a) => a.id === accId);
    promptAction(
      `Cập nhật chỉ số kênh Acc #${accId}`,
      "scrape_stats",
      acc ? [acc] : [{ id: accId, username: `Acc #${accId}` }],
      async (config) => {
        setActionModalLoading(true);
        try {
          const data = await triggerScrapeStats(accId, {
            headless: config.mode === "background",
            monitor: config.monitor,
          });
          alert(
            `ĐÃ CẬP NHẬT CHỈ SỐ KÊNH #${accId}!\n\n` +
            `• Followers: ${data.followers_count?.toLocaleString("vi-VN") || 0}\n` +
            `• Lượt thích (Tim): ${data.total_likes?.toLocaleString("vi-VN") || 0}\n` +
            `• Video đã đăng: ${data.total_videos || 0}\n` +
            `• Đang follow: ${data.following_count || 0}`
          );
          await loadData();
        } catch {
          alert("Lỗi khi đọc chỉ số kênh từ TikTok!");
        } finally {
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  // --- HEALTH CHECK / STATUS UTILITIES ---
  const handleCheckSingleStatus = async (accId: number) => {
    const acc = accounts.find((a) => a.id === accId);
    promptAction(
      `Quét trạng thái đăng nhập Acc #${accId}`,
      "status_check",
      acc ? [acc] : [{ id: accId, username: `Acc #${accId}` }],
      async (config) => {
        setActionModalLoading(true);
        try {
          const data = await triggerCheckAccountStatus(accId, {
            headless: config.mode === "background",
            monitor: config.monitor,
          });
          const icon = data.status === "LIVE" ? "🟢" : data.status === "EXPIRED" ? "🔴" : data.status === "CAPTCHA" ? "🟡" : "⚪";
          alert(
            `KẾT QUẢ KIỂM TRA ACC #${accId}:\n\n` +
            `${icon} Trạng thái: ${data.status}\n` +
            `• Chi tiết: ${data.message || data.detail}\n` +
            (data.username ? `• Username: @${data.username}\n` : "")
          );
          await loadData();
        } catch {
          alert("Lỗi khi kiểm tra trạng thái tài khoản!");
        } finally {
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleBulkCheckStatus = async (selectedOnly: boolean = false) => {
    const targetAccounts = selectedOnly
      ? accounts.filter((a) => selectedAccIds.includes(a.id) && !a.is_archived)
      : activeAccounts;
    if (targetAccounts.length === 0) {
      alert("Không có tài khoản hoạt động nào để kiểm tra!");
      return;
    }

    // Chỉ dùng lối tắt quét 0ms trên cửa sổ đang mở nếu không chọn lọc nick khác bên ngoài
    const allTargetsOpen = targetAccounts.every((a) => activeManualSessions.includes(a.id));
    if (activeManualSessions.length > 0 && (!selectedOnly || allTargetsOpen)) {
      setIsCheckingStatus(true);
      try {
        const data = await triggerCheckManualSessionsStatus();
        const total = data.scanned_sessions ?? data.total_checked ?? data.count ?? data.details?.length ?? 0;
        const live = data.live_count ?? data.counts?.LIVE ?? 0;
        const expired = data.expired_count ?? data.counts?.EXPIRED ?? 0;
        const captcha = data.captcha_count ?? data.counts?.CAPTCHA ?? 0;
        const netError = data.net_error_count ?? data.counts?.NET_ERROR ?? 0;

        alert(
          `QUÉT TRỰC TIẾP XONG ${total} CỬA SỔ ĐANG MỞ (0ms)!\n\n` +
          `🟢 Đang đăng nhập (LIVE): ${live}\n` +
          `🔴 Bị Logout (EXPIRED): ${expired}\n` +
          `🟡 Dính Captcha (CAPTCHA): ${captcha}\n` +
          `⚪ Lỗi mạng/Proxy (NET_ERROR): ${netError}\n\n` +
          `Các cửa sổ vẫn được giữ nguyên vị trí trên màn hình!`
        );
        const freshAccounts = await loadData();
        const freshExpiredIds = (freshAccounts || [])
          .filter((a: any) => !a.is_archived && (a.cookie_status === "EXPIRED" || a.status === "EXPIRED"))
          .map((a: any) => a.id);

        if (expired > 0 && freshExpiredIds.length > 0) {
          const autoFix = confirm(
            `PHÁT HIỆN ${freshExpiredIds.length} TÀI KHOẢN BỊ LOGOUT (EXPIRED) TRONG SỐ CỬA SỔ ĐANG MỞ!\n\n` +
            `Bạn có muốn hệ thống TỰ ĐỘNG ĐĂNG NHẬP LẠI trực tiếp trên các cửa sổ này ngay bây giờ không?`
          );
          if (autoFix) {
            await handleBulkAutoRelogin(freshExpiredIds, freshAccounts);
          }
        }
      } catch {
        alert("Lỗi khi quét trạng thái cửa sổ đang mở!");
      } finally {
        setIsCheckingStatus(false);
      }
      return;
    }

    const ids = targetAccounts.map((a) => a.id);
    promptAction(
      `Quét trạng thái ${targetAccounts.length} tài khoản`,
      "status_check",
      targetAccounts,
      async (config) => {
        setActionModalLoading(true);
        setIsCheckingStatus(true);
        try {
          const data = await triggerBulkCheckStatus({
            account_ids: ids,
            concurrency: Math.min(5, Math.max(1, config.concurrency)),
            headless: config.mode === "background",
            monitor: config.monitor,
          });
          const total = data.total_checked ?? data.total_scanned ?? data.details?.length ?? 0;
          const live = data.live_count ?? data.counts?.LIVE ?? 0;
          const expired = data.expired_count ?? data.counts?.EXPIRED ?? 0;
          const captcha = data.captcha_count ?? data.counts?.CAPTCHA ?? 0;
          const netError = data.net_error_count ?? data.counts?.NET_ERROR ?? 0;

          alert(
            `HOÀN TẤT KIỂM TRA TRẠNG THÁI ${total} TÀI KHOẢN!\n\n` +
            `🟢 Đang đăng nhập (LIVE): ${live}\n` +
            `🔴 Bị Logout (EXPIRED): ${expired}\n` +
            `🟡 Dính Captcha (CAPTCHA): ${captcha}\n` +
            `⚪ Lỗi mạng/Proxy (NET_ERROR): ${netError}\n\n` +
            `Hệ thống đã tự động lưu kết quả vào danh sách và cập nhật trạng thái.`
          );
          const freshAccounts = await loadData();
          const freshExpiredIds = (freshAccounts || [])
            .filter((a: any) => !a.is_archived && (a.cookie_status === "EXPIRED" || a.status === "EXPIRED"))
            .map((a: any) => a.id);

          // Đóng modal Check trước khi mở modal Relogin (tránh finally tự đóng modal Relogin mới mở)
          setIsCheckingStatus(false);
          setActionModalLoading(false);
          setActionModalOpen(false);

          if (expired > 0 && freshExpiredIds.length > 0) {
            const autoFix = confirm(
              `PHÁT HIỆN ${freshExpiredIds.length} TÀI KHOẢN BỊ LOGOUT (EXPIRED)!\n\n` +
              `Bạn có muốn hệ thống TỰ ĐỘNG ĐĂNG NHẬP LẠI bằng Username & Mật khẩu ngay bây giờ không?\n\n` +
              `• Hệ thống sẽ tự động điền Username/Password.\n` +
              `• Nếu dính Captcha ghép hình, bạn chỉ việc kéo thanh trượt trên màn hình.\n` +
              `• Ngay khi đăng nhập thành công, hệ thống sẽ tự động lưu Cookie mới và chuyển sang LIVE.`
            );
            if (autoFix) {
              if (autoReloginTimerRef.current) clearTimeout(autoReloginTimerRef.current);
              autoReloginTimerRef.current = setTimeout(() => {
                handleBulkAutoRelogin(freshExpiredIds, freshAccounts);
              }, 80);
            }
          }
          return;
        } catch (err: any) {
          toast.error(err?.message || "Lỗi khi quét trạng thái tài khoản hàng loạt!");
        } finally {
          setIsCheckingStatus(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleAutoReloginSingle = async (accId: number) => {
    const acc = accounts.find((a) => a.id === accId);
    // Nếu nick này đang mở sẵn cửa sổ: Xử lý trực tiếp trên cửa sổ đó
    if (activeManualSessions.includes(accId)) {
      setIsAutoRelogining(true);
      try {
        const res = await triggerAutoRelogin(accId, { headless: false });
        alert(res.message || "Đã hoàn tất tiến trình đăng nhập lại trên cửa sổ mở sẵn!");
        await loadData();
      } catch {
        alert("Lỗi khi gửi lệnh đăng nhập lại tài khoản!");
      } finally {
        setIsAutoRelogining(false);
      }
      return;
    }

    promptAction(
      `Tự động đăng nhập lại cho Acc #${accId}`,
      "relogin",
      acc ? [acc] : [{ id: accId, username: `Acc #${accId}` }],
      async (config) => {
        setActionModalLoading(true);
        setIsAutoRelogining(true);
        try {
          const res = await triggerAutoRelogin(accId, {
            headless: config.mode === "background",
            monitor: config.monitor,
          });
          alert(res.message || "Đã hoàn tất tiến trình đăng nhập lại!");
          await loadData();
        } catch {
          alert("Lỗi khi gửi lệnh đăng nhập lại tài khoản!");
        } finally {
          setIsAutoRelogining(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleBulkAutoRelogin = async (targetIds?: number[], accountsOverride?: any[]) => {
    const sourceAccounts = (accountsOverride || accounts).filter((a: any) => !a.is_archived);
    const hasExplicitIds = Array.isArray(targetIds) && targetIds.length > 0;
    const accList = hasExplicitIds
      ? sourceAccounts.filter((a: any) => targetIds.includes(a.id))
      : sourceAccounts.filter((a: any) => a.cookie_status === "EXPIRED" || a.status === "EXPIRED");

    if (accList.length === 0) {
      toast.info(
        hasExplicitIds
          ? "Không tìm thấy tài khoản hoạt động hợp lệ trong danh sách đã chọn."
          : "Tuyệt vời! Không có tài khoản hoạt động nào bị EXPIRED cần đăng nhập lại."
      );
      return;
    }
    const resolvedIds = accList.map((a: any) => a.id);

    // Nếu các nick này đang mở sẵn cửa sổ: Tự động chạy trực tiếp trên các cửa sổ đó
    const openExpired = accList.filter((a: any) => activeManualSessions.includes(a.id));
    if (openExpired.length > 0 && openExpired.length === accList.length) {
      setIsAutoRelogining(true);
      try {
        const res = await triggerBulkAutoRelogin({
          account_ids: openExpired.map((a: any) => a.id),
          headless: false,
          concurrency: Math.min(3, openExpired.length),
        });
        alert(
          `KẾT QUẢ ĐĂNG NHẬP LẠI TRỰC TIẾP TRÊN CÁC CỬA SỔ ĐANG MỞ:\n\n` +
          `• Tổng số nick xử lý: ${res.total_processed}\n` +
          `• Thành công (LIVE): ${res.success_count}\n` +
          `• Thất bại / Cần kéo Captcha: ${res.failed_count}\n\n` +
          `Mọi cửa sổ vẫn đang mở trên màn hình để bạn tiện theo dõi!`
        );
        await loadData();
      } catch {
        alert("Lỗi khi thực hiện đăng nhập lại trực tiếp trên cửa sổ mở sẵn!");
      } finally {
        setIsAutoRelogining(false);
      }
      return;
    }

    promptAction(
      `Đăng nhập lại hàng loạt (${accList.length} tài khoản)`,
      "relogin",
      accList,
      async (config) => {
        setActionModalLoading(true);
        setIsAutoRelogining(true);
        try {
          const res = await triggerBulkAutoRelogin({
            account_ids: resolvedIds,
            headless: config.mode === "background",
            monitor: config.monitor,
            concurrency: config.concurrency,
          });
          alert(
            `KẾT QUẢ ĐĂNG NHẬP LẠI HÀNG LOẠT:\n\n` +
            `• Tổng số nick xử lý: ${res.total_processed}\n` +
            `• Thành công (LIVE): ${res.success_count}\n` +
            `• Thất bại / Cần kiểm tra: ${res.failed_count}\n\n` +
            (res.message || "")
          );
          await loadData();
        } catch {
          alert("Lỗi khi thực hiện đăng nhập lại hàng loạt!");
        } finally {
          setIsAutoRelogining(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleRecreateProfilesDeep = async () => {
    if (selectedAccIds.length === 0) {
      toast.warning(
        "Vui lòng tích chọn cụ thể tài khoản cần Reset Profile sâu (hệ thống chặn reset toàn bộ khi chưa chọn nick để tránh bấm nhầm)!"
      );
      return;
    }
    const targetAccounts = accounts.filter((a) => selectedAccIds.includes(a.id) && !a.is_archived);
    if (targetAccounts.length === 0) {
      toast.warning("Không có tài khoản hoạt động nào được chọn!");
      return;
    }
    if (
      !confirm(
        `⚠️ XÁC NHẬN RESET PROFILE & CẤP VÂN TAY SÂU CHO ${targetAccounts.length} TÀI KHOẢN ĐÃ CHỌN?\n\n` +
          `• Xóa sạch thư mục cache/profile trên đĩa của các nick đã chọn và sinh lại bộ vân tay phần cứng mới.\n` +
          `• Cookie hợp lệ trong DB được bảo toàn (nhưng có thể cần kiểm tra lại phiên sau khi reset).\n\n` +
          `Tiếp tục thực hiện?`
      )
    ) {
      return;
    }

    const targetIds = targetAccounts.map((a) => a.id);
    setIsRecreatingProfiles(true);
    try {
      const res = await triggerRecreateProfilesDeep({
        account_ids: targetIds,
      });
      alert(
        `⚡ ĐÃ CẤP VÂN TAY SÂU & RESET PROFILE THÀNH CÔNG (1 GIÂY)!\n\n` +
        `• Đã xử lý: ${res.accounts.length} tài khoản\n` +
        `• Cấp mới 100% vân tay phần cứng chuyên sâu: GPU RTX, vi nhiễu Canvas 2D, AudioContext, CPU/RAM & Cổng CDP 922x\n` +
        `• Dọn sạch cache rác Chromium nhưng BẢO TOÀN COOKIE đăng nhập hợp lệ trong DB!\n\n` +
        `Tất cả profile đã sẵn sàng hoạt động với danh tính phần cứng hoàn toàn mới.`
      );
      setSelectedAccIds([]);
      await loadData();
    } catch (err: any) {
      alert(`Lỗi khi tạo mới Profile: ${err?.message || err}`);
    } finally {
      setIsRecreatingProfiles(false);
    }
  };

  const handleAntidetectSync = async (engineOverride?: "PATCHRIGHT" | "CAMOUFOX_CPP", explicitIds?: number[]) => {
    const targetIds = explicitIds ?? (selectedAccIds.length > 0 ? selectedAccIds : undefined);
    setIsSyncingAntidetect(true);
    try {
      const res = await syncAccountsAntidetect({
        account_ids: targetIds,
        engine: engineOverride,
        preserve_identity: true,
      });
      toast.success(res.message || "Đã chuẩn hóa Antidetect (giữ nguyên Cookie)");
      if (res.dirty_proxy_accounts && res.dirty_proxy_accounts.length > 0) {
        toast.warning(`Phát hiện ${res.dirty_proxy_accounts.length} nick đang gắn Proxy Bẩn/Lỗi!`);
      }
      await loadData();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi chuẩn hóa Antidetect");
    } finally {
      setIsSyncingAntidetect(false);
    }
  };

  const handleImportZipFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setIsImportingZip(true);
    try {
      const res = await importAccountZip(file);
      toast.success(`Đã nhập .ZIP Profile thành công: #${res.account_id} (@${res.username || "imported"})`);
      await loadData();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi nhập .ZIP Profile");
    } finally {
      setIsImportingZip(false);
    }
  };

  const handleToggleWindowSync = async () => {
    try {
      if (winSyncActive) {
        await stopWindowSync();
        setWinSyncActive(false);
        toast.success("Đã dừng đồng bộ thao tác các cửa sổ");
      } else {
        const slaves = winSyncSlaveIds.filter((s) => s !== winSyncMasterId);
        if (!winSyncMasterId || slaves.length === 0) {
          toast.warning("Cần chọn 1 cửa sổ Master và ít nhất 1 cửa sổ Slave!");
          return;
        }
        await startWindowSync({
          master_id: winSyncMasterId,
          slave_ids: slaves,
          mode: winSyncMode,
          delay_min_ms: 20,
          delay_max_ms: 90,
        });
        setWinSyncActive(true);
        toast.success(`Đã bật đồng bộ (${winSyncMode}) từ Master sang ${slaves.length} cửa sổ`);
      }
    } catch (err: any) {
      toast.error(err?.message || "Lỗi bật/tắt đồng bộ cửa sổ");
    }
  };

  const handleCheckManualSessions = async () => {
    if (activeManualSessions.length === 0) {
      alert("Hiện không có cửa sổ thủ công nào đang mở để quét!");
      return;
    }
    setIsCheckingStatus(true);
    try {
      const data = await triggerCheckManualSessionsStatus();
      const total = data.scanned_sessions ?? data.total_checked ?? data.count ?? data.details?.length ?? 0;
      const live = data.live_count ?? data.counts?.LIVE ?? 0;
      const expired = data.expired_count ?? data.counts?.EXPIRED ?? 0;
      const captcha = data.captcha_count ?? data.counts?.CAPTCHA ?? 0;
      const netError = data.net_error_count ?? data.counts?.NET_ERROR ?? 0;

      alert(
        `QUÉT XONG ${total} CỬA SỔ ĐANG MỞ (0ms)!\n\n` +
        `🟢 Đang đăng nhập (LIVE): ${live}\n` +
        `🔴 Bị Logout (EXPIRED): ${expired}\n` +
        `🟡 Dính Captcha (CAPTCHA): ${captcha}\n` +
        `⚪ Lỗi mạng/Proxy (NET_ERROR): ${netError}`
      );
      await loadData();
    } catch {
      alert("Lỗi khi quét trạng thái cửa sổ đang mở!");
    } finally {
      setIsCheckingStatus(false);
    }
  };

  const handleSelectErrorAccounts = () => {
    const errorIds = accounts
      .filter(a => ["EXPIRED", "CAPTCHA", "NET_ERROR"].includes(a.cookie_status))
      .map(a => a.id);
    if (errorIds.length === 0) {
      alert("Tuyệt vời! Không có tài khoản nào bị lỗi (EXPIRED / CAPTCHA / NET_ERROR).");
      return;
    }
    setSelectedAccIds(errorIds);
  };

  // --- AUTOMATION: RUN FYP ---
  const handleOpenFypModal = (accId?: number) => {
    const targetAccounts = accId
      ? accounts.filter((a) => a.id === accId)
      : selectedAccIds.length > 0
      ? accounts.filter((a) => selectedAccIds.includes(a.id))
      : displayedAccounts;

    if (targetAccounts.length === 0) {
      alert("Không tìm thấy tài khoản nào để chạy FYP!");
      return;
    }

    promptAction(
      `Khởi chạy lướt FYP (${targetAccounts.length} tài khoản)`,
      "fyp",
      targetAccounts,
      async (config) => {
        setActionModalLoading(true);
        try {
          if (accId) {
            await triggerRunFyp(accId, {
              video_count: config.continuous ? undefined : config.videoCount,
              continuous: config.continuous,
              headless: config.mode === "background",
              monitor: config.monitor,
            });
            toast.success(
              `Đã bắt đầu lướt FYP cho Acc #${accId} (${config.continuous ? "Liên tục" : `${config.videoCount} video`})`
            );
          } else {
            setIsBulkFypRunning(true);
            const bulkRes = await triggerBulkRunFyp({
              account_ids: targetAccounts.map((a) => a.id),
              max_accounts: Math.max(10, targetAccounts.length),
              video_count_per_account: config.continuous ? undefined : config.videoCount,
              continuous: Boolean(config.continuous),
              headless: config.mode === "background",
              monitor: config.monitor,
              concurrency: config.concurrency,
              rotate_group_batches: Boolean(config.continuous && selectedAccIds.length === 0),
              min_minutes: 10,
              max_minutes: 15,
            });
            toast.success(
              bulkRes?.message ||
                `Đã bắt đầu lướt FYP xoay vòng cho ${targetAccounts.length} tài khoản!`
            );
          }
          await fetchLiveStatus();
          await loadData();
        } catch (err: any) {
          toast.error(err?.message || "Lỗi khi gửi lệnh lướt FYP!");
        } finally {
          setIsBulkFypRunning(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleStopFyp = async (accId: number) => {
    try {
      await triggerStopFyp(accId);
      await fetchLiveStatus();
    } catch {
      // ignore
    }
  };

  const handleBulkStopFyp = async () => {
    try {
      const ids = selectedAccIds.length > 0 ? selectedAccIds : undefined;
      await triggerBulkStopFyp(ids);
      await fetchLiveStatus();
    } catch {
      // ignore
    }
  };

  const handleBulkDeleteSelected = async () => {
    if (selectedAccIds.length === 0) return;
    if (!confirm(`Bạn có chắc muốn xóa ${selectedAccIds.length} tài khoản đã chọn?`)) return;
    for (const id of selectedAccIds) {
      try {
        await apiFetch(`${API_BASE}/accounts/${id}`, { method: "DELETE" });
      } catch {}
    }
    setSelectedAccIds([]);
    await loadData();
  };

  const handleBulkArchiveSelected = async (archived: boolean) => {
    if (selectedAccIds.length === 0) return;
    const actionLabel = archived
      ? `chuyển ${selectedAccIds.length} tài khoản đã chọn vào Kho lưu trữ riêng (sau này có thể khôi phục dùng lại)`
      : `khôi phục ${selectedAccIds.length} tài khoản đã chọn ra danh sách hoạt động`;
    if (!confirm(`Bạn có chắc muốn ${actionLabel}?`)) return;
    try {
      const res = await bulkArchiveAccounts(selectedAccIds, archived);
      toast.success(res?.message || "Đã cập nhật kho lưu trữ tài khoản!");
      setSelectedAccIds([]);
      await loadData();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi cập nhật kho lưu trữ tài khoản");
    }
  };

  const handleStartHidePrivate = async () => {
    if (!hideIncludeLowViews && !hideIncludeRestricted) {
      toast.warning("Vui lòng chọn ít nhất 1 tiêu chí lọc clip.");
      return;
    }
    const targetIds =
      selectedAccIds.length > 0
        ? selectedAccIds
        : activeAccounts.map((a) => a.id);
    if (targetIds.length === 0) {
      toast.warning("Không có tài khoản hoạt động nào để chạy.");
      return;
    }
    try {
      const res = await triggerHideVideosPrivate({
        account_ids: targetIds,
        mode: "filter",
        max_views: Math.max(0, Number(hideMaxViews) || 0),
        min_age_hours: Math.max(0, Number(hideMinAgeHours) || 0),
        include_low_views: hideIncludeLowViews,
        include_restricted: hideIncludeRestricted,
        headless: false,
        monitor: hideMonitor,
      });
      setShowHidePrivateModal(false);
      if (res?.started) {
        prevHideRunningRef.current = true;
        toast.info(res.message || "Đã mở trình duyệt ẩn clip riêng tư trực tiếp.");
      }
      await refreshHideStatus();
    } catch (e: any) {
      toast.error(e?.message || "Không thể bắt đầu ẩn clip riêng tư.");
    }
  };

  const handleStopHidePrivate = async () => {
    try {
      await stopHideVideosPrivate();
      toast.warning("Đã gửi lệnh dừng ẩn clip sau khi xử lý xong kênh hiện tại.");
      await refreshHideStatus();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi khi dừng tác vụ ẩn clip.");
    }
  };

  const handleOpenResetPwdModal = (ids: number[]) => {
    if (!ids.length) {
      toast.warning("Vui lòng chọn ít nhất 1 tài khoản.");
      return;
    }
    setResetPwdTargetIds(ids);
    setResetPwdCustom("");
    setShowResetPwdModal(true);
  };

  const handleStartResetPwd = async () => {
    if (resetPwdTargetIds.length === 0) return;
    try {
      const res = await bulkResetAccountsPassword({
        account_ids: resetPwdTargetIds,
        new_password: resetPwdCustom.trim() || null,
        monitor: resetPwdMonitor,
        auto_relogin_after: resetPwdAutoRelogin,
      });
      setShowResetPwdModal(false);
      if (res?.started) {
        prevResetPwdRunningRef.current = true;
        toast.info(res.message || "Đã mở trình duyệt đổi mật khẩu (Quên mật khẩu).");
      }
      await refreshResetPwdStatus();
    } catch (e: any) {
      toast.error(e?.message || "Không thể khởi chạy đổi mật khẩu.");
    }
  };

  const handleStopResetPwd = async () => {
    try {
      await stopResetPasswordTask();
      toast.warning("Đã gửi lệnh dừng đổi mật khẩu sau khi xong tài khoản hiện tại.");
      await refreshResetPwdStatus();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi khi dừng tiến trình đổi mật khẩu.");
    }
  };

  const handleCheckProfileAssets = (useSelectedOnly: boolean = false) => {
    const targetAccounts =
      useSelectedOnly && selectedAccIds.length > 0
        ? accounts.filter((a) => selectedAccIds.includes(a.id))
        : displayedAccounts;
    if (targetAccounts.length === 0) {
      toast.warning("Không có tài khoản nào để kiểm tra AVT / BIO!");
      return;
    }

    promptAction(
      `Kiểm tra Avatar & Bio thực tế (${targetAccounts.length} tài khoản)`,
      "status_check",
      targetAccounts,
      async (config) => {
        setIsCheckingAssets(true);
        setActionModalLoading(true);
        try {
          const data = await triggerCheckProfileAssets({
            account_ids: targetAccounts.map((a) => a.id),
            headless: config.mode === "background",
            monitor: config.monitor,
            concurrency: Math.min(5, Math.max(1, config.concurrency)),
          });
          setActionModalOpen(false);
          await loadData();
          toast.success(
            `Đã check xong ${data.total} nick: thiếu AVT (${data.missing_avatar_count}), thiếu BIO (${data.missing_bio_count}).`
          );
        } catch (err: any) {
          toast.error(err?.message || "Lỗi kiểm tra AVT / BIO hàng loạt");
        } finally {
          setIsCheckingAssets(false);
          setActionModalLoading(false);
        }
      }
    );
  };

  // --- PROFILE SETUP ---
  const handleOpenSetupModal = (acc?: any) => {
    const targetAccounts = acc
      ? [acc]
      : selectedAccIds.length > 0
      ? accounts.filter((a) => selectedAccIds.includes(a.id))
      : displayedAccounts;

    if (targetAccounts.length === 0) {
      alert("Không có tài khoản nào được chọn!");
      return;
    }

    promptAction(
      `Cập nhật hồ sơ Avatar & Bio (${targetAccounts.length} tài khoản)`,
      "setup_profile",
      targetAccounts,
      async (config) => {
        if (!config.updateAvatar && !config.updateBio) {
          alert("Vui lòng tích chọn ít nhất một tùy chọn: Cập nhật Avatar (AVT) hoặc Cập nhật Tiểu sử (BIO)!");
          return;
        }

        setActionModalLoading(true);
        try {
          if (acc) {
            const data = await triggerSetupProfile(acc.id, {
              headless: config.mode === "background",
              monitor: config.monitor,
              update_avatar: config.updateAvatar,
              update_bio: config.updateBio,
              avatar_source_mode: config.avatarSourceMode || "folder",
              avatar_folder_path: config.avatarFolderPath,
              ai_avatar_prompt: config.aiAvatarPrompt,
            });
            alert(
              `CẬP NHẬT PROFILE ACC #${getAccountSlot(acc)} THÀNH CÔNG!\n\n` +
              `• Avatar: ${data.avatar_updated ? (config.avatarSourceMode === "ai" ? "Đã tạo AI & đổi ảnh mới" : "Đã lấy từ thư mục & đổi ảnh mới") : "Không đổi"}\n` +
              `• Bio: ${data.bio_updated ? (data.bio || "Đã cập nhật") : "Không đổi"}\n` +
              `• Tên hiển thị: ${data.name_updated ? data.display_name : "Giữ nguyên"}\n` +
              `• Trạng thái kênh: SETUP_DONE`
            );
          } else {
            setIsBulkSetupRunning(true);
            const data = await triggerBulkSetupProfile({
              account_ids: targetAccounts.map((a) => a.id),
              max_accounts: 10,
              headless: config.mode === "background",
              monitor: config.monitor,
              concurrency: config.concurrency,
              update_avatar: config.updateAvatar,
              update_bio: config.updateBio,
              only_missing: config.onlyMissing,
              avatar_source_mode: config.avatarSourceMode || "folder",
              avatar_folder_path: config.avatarFolderPath,
              ai_avatar_prompt: config.aiAvatarPrompt,
            });
            const failedCount = data.failed ?? (data.total_requested - data.completed);
            if (failedCount === 0 && data.completed > 0) {
              alert(
                `🎉 CẬP NHẬT PROFILE HÀNG LOẠT THÀNH CÔNG (100%)!\n\n` +
                `• Đã hoàn tất: ${data.completed}/${data.total_requested} tài khoản\n` +
                `• Chế độ: ${config.mode === "direct" ? `Trực tiếp (${config.monitor === "primary" ? "Màn chính" : "Màn phụ"})` : "Chạy ngầm"}\n` +
                `• Tùy chọn: ${config.onlyMissing ? "Chỉ set phần còn thiếu (AVT/BIO) | " : ""}${config.updateAvatar ? "✓ Đổi Avatar" : "✕ Bỏ qua Avatar"} | ${config.updateBio ? "✓ Đổi Bio" : "✕ Bỏ qua Bio"}\n\n` +
                `Hồ sơ đã được lưu và cập nhật đầy đủ lên TikTok.`
              );
            } else {
              const failedItems = (data.failed_details || [])
                .map((f: any) => `• Acc #${getSlotById(f.account_id)}: ${f.error}`)
                .join("\n");
              alert(
                `⚠️ KẾT QUẢ CẬP NHẬT PROFILE HÀNG LOẠT:\n\n` +
                `• Thành công: ${data.completed}/${data.total_requested} tài khoản\n` +
                `• Thất bại / Chưa lưu: ${failedCount}/${data.total_requested} tài khoản\n\n` +
                (failedItems ? `Chi tiết lỗi:\n${failedItems}\n\n` : "") +
                `Hệ thống chỉ ghi nhận thành công khi form Sửa hồ sơ đã lưu thật sự.`
              );
            }
          }
          await loadData();
        } catch {
          alert("Lỗi khi cập nhật Profile!");
        } finally {
          setIsBulkSetupRunning(false);
          setActionModalLoading(false);
          setActionModalOpen(false);
        }
      }
    );
  };

  const handleDelete = async (id: number) => {
    if (!confirm(`Bạn có chắc muốn xóa tài khoản #${id}?`)) return;
    await apiFetch(`${API_BASE}/accounts/${id}`, { method: "DELETE" });
    loadData();
  };

  return (
    <div className="flex-1 flex flex-col">
      <Header 
        title="Quản lý Tài khoản TikTok" 
        description="Nạp Cookie, gán Proxy VN, khóa cố định dấu vân tay và kiểm soát phiên"
        onRefresh={loadData}
      />

      <div className="p-6 space-y-6">
        {/* Top Navigation Tabs */}
        <div className="flex items-center gap-3 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold text-pink-300 bg-pink-950/70 border border-pink-700/60 shadow-sm">
            🎛️ Bảng Điều Khiển & Vận Hành
          </div>
          <Link
            href="/vault"
            className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-900 border border-transparent transition"
          >
            <KeyRound className="w-4 h-4 text-purple-400" /> Kho Cookie & SessionID
          </Link>
        </div>
        {/* Action bar */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Nút Chạy Tương Tác FYP Hàng Loạt */}
            <button
              onClick={() => handleOpenFypModal()}
              disabled={isBulkFypRunning || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-amber-600 to-orange-600 hover:from-amber-500 hover:to-orange-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-orange-600/20 transition border border-orange-400/30"
              title="Tự động lướt For You Page, thả tim, đọc comment, lưu yêu thích theo hành vi tự nhiên"
            >
              <Flame className="w-4 h-4 text-amber-200" />
              {isBulkFypRunning ? "Đang chạy FYP..." : "Chạy Tương Tác FYP (Hàng Loạt)"}
            </button>

            {/* Nút Cập Nhật Profile Hàng Loạt */}
            <button
              onClick={() => handleOpenSetupModal()}
              disabled={isBulkSetupRunning || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-teal-600 to-emerald-600 hover:from-teal-500 hover:to-emerald-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-emerald-600/20 transition border border-emerald-400/30"
              title="Đổi Avatar (MD5 biến đổi), Display Name & Bio theo Spintax tiếng Việt cho hàng loạt acc"
            >
              <UserCheck className="w-4 h-4 text-emerald-200" />
              {isBulkSetupRunning ? "Đang đổi Profile..." : "Cập Nhật Profile (Hàng Loạt)"}
            </button>

            {/* Nút Đổi TikTok ID (Random) cho các tài khoản user... */}
            <button
              onClick={async () => {
                if (isRandomizingIds) return;
                setIsRandomizingIds(true);
                try {
                  const targetIds =
                    selectedAccIds.length > 0
                      ? selectedAccIds
                      : displayedAccounts.map((a) => a.id);
                  const data = await triggerRandomizeUserIds({
                    account_ids: targetIds.length > 0 ? targetIds : undefined,
                    headless: false,
                    monitor: "secondary",
                  });
                  alert(data?.message || "Đã hoàn tất đổi TikTok ID ngẫu nhiên!");
                  await loadData();
                } catch {
                  alert("Lỗi khi gọi chức năng đổi TikTok ID ngẫu nhiên!");
                } finally {
                  setIsRandomizingIds(false);
                }
              }}
              disabled={isRandomizingIds || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-blue-600/20 transition border border-cyan-400/30"
              title="Tự động đổi TikTok ID sang tên tự nhiên ngẫu nhiên cho các nick user... và lưu vào DB"
            >
              <RefreshCw className={`w-4 h-4 text-cyan-200 ${isRandomizingIds ? "animate-spin" : ""}`} />
              {isRandomizingIds ? "Đang đổi TikTok ID..." : "Đổi ID user... (Random)"}
            </button>

            {/* Nút Kiểm tra chuyên sâu & Phân nhóm READY / WARMUP */}
            <button
              onClick={async () => {
                if (isDeepAuditing) return;
                setIsDeepAuditing(true);
                try {
                  const res = await triggerDeepAudit();
                  alert(res.message || "Đã kiểm tra chuyên sâu & phân nhóm xong!");
                  await loadData();
                } catch (err: any) {
                  alert(err?.message || "Lỗi khi chạy Kiểm tra chuyên sâu!");
                } finally {
                  setIsDeepAuditing(false);
                }
              }}
              disabled={isDeepAuditing || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-violet-600 to-fuchsia-600 hover:from-violet-500 hover:to-fuchsia-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-fuchsia-600/20 transition border border-fuchsia-400/30"
              title="Quét thực tế TikTok + Cookie + Proxy để tự phân tách nhóm Sẵn sàng đăng (READY) và Cần nuôi thêm (WARMUP)"
            >
              <Activity className={`w-4 h-4 text-fuchsia-200 ${isDeepAuditing ? "animate-spin" : ""}`} />
              {isDeepAuditing ? "Đang kiểm tra sâu..." : "Kiểm tra chuyên sâu"}
            </button>

            {/* Nút Xuất TXT & Xuất Excel (đầy đủ toàn bộ trường) */}
            <button
              onClick={async () => {
                if (activeGroup === "ARCHIVED" && selectedAccIds.length === 0 && archivedAccounts.length === 0) {
                  toast.warning("Kho lưu trữ đang trống.");
                  return;
                }
                const exportIds = selectedAccIds.length > 0 ? selectedAccIds : displayedAccounts.map((a) => a.id);
                if (activeGroup !== "all" && exportIds.length === 0) {
                  toast.warning("Không có tài khoản nào trong danh sách hiện tại để xuất.");
                  return;
                }
                if (!confirm("⚠️ Xuất tệp TXT chứa thông tin đăng nhập và Cookie (plaintext). Tiếp tục tải xuống?")) return;
                const archParam = activeGroup === "ARCHIVED" ? "&archived=true" : activeGroup === "all" ? "&archived=false" : "";
                const q = selectedAccIds.length > 0 || activeGroup !== "all" ? `&account_ids=${exportIds.join(",")}` : "";
                try {
                  await downloadAuthenticatedFile(
                    `${API_BASE}/accounts/export?format=txt${archParam}${q}`,
                    `tiktok_accounts_${new Date().toISOString().slice(0, 10)}.txt`
                  );
                } catch (err: any) {
                  toast.error(err?.message || "Lỗi xuất TXT");
                }
              }}
              disabled={accounts.length === 0}
              className="flex items-center gap-1.5 px-3 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 text-xs font-bold border border-slate-700 transition"
              title="Xuất file TXT đầy đủ toàn bộ các trường (ID, Username, Password, Email, Email Pass, Backup Email, 2FA, Client ID, Session ID, Cookie, Proxy...)"
            >
              Xuất TXT
            </button>
            <button
              onClick={async () => {
                if (activeGroup === "ARCHIVED" && selectedAccIds.length === 0 && archivedAccounts.length === 0) {
                  toast.warning("Kho lưu trữ đang trống.");
                  return;
                }
                const exportIds = selectedAccIds.length > 0 ? selectedAccIds : displayedAccounts.map((a) => a.id);
                if (activeGroup !== "all" && exportIds.length === 0) {
                  toast.warning("Không có tài khoản nào trong danh sách hiện tại để xuất.");
                  return;
                }
                if (!confirm("⚠️ Xuất tệp Excel (.csv) chứa thông tin đăng nhập và Cookie (plaintext). Tiếp tục tải xuống?")) return;
                const archParam = activeGroup === "ARCHIVED" ? "&archived=true" : activeGroup === "all" ? "&archived=false" : "";
                const q = selectedAccIds.length > 0 || activeGroup !== "all" ? `&account_ids=${exportIds.join(",")}` : "";
                try {
                  await downloadAuthenticatedFile(
                    `${API_BASE}/accounts/export?format=csv${archParam}${q}`,
                    `tiktok_accounts_${new Date().toISOString().slice(0, 10)}.csv`
                  );
                } catch (err: any) {
                  toast.error(err?.message || "Lỗi xuất Excel");
                }
              }}
              disabled={accounts.length === 0}
              className="flex items-center gap-1.5 px-3 py-2.5 rounded-lg bg-emerald-900/70 hover:bg-emerald-800/80 disabled:opacity-50 text-emerald-200 text-xs font-bold border border-emerald-700/60 transition"
              title="Xuất file Excel (.csv UTF-8) đầy đủ toàn bộ các trường"
            >
              Xuất Excel
            </button>

            {/* Nút Mở 10 trình duyệt xếp lưới lắp đầy màn hình */}
            <button
              onClick={handleBulkOpenManual}
              disabled={isBulkOpening || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-indigo-600 via-purple-600 to-pink-600 hover:from-indigo-500 hover:to-pink-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-purple-600/25 transition border border-purple-400/30"
              title="Tự động mở tối đa 10 tài khoản xếp đều 5 cột x 2 hàng lấp đầy màn hình 1920x1080"
            >
              <LayoutGrid className="w-4 h-4 text-purple-200" />
              {isBulkOpening ? (
                <span className="flex items-center gap-1.5">
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" /> Đang mở lưới...
                </span>
              ) : (
                "Mở 10 Cửa Sổ Lắp Màn Hình"
              )}
            </button>

            {/* Nút Đóng Tất Cả Trình Duyệt (Hiện rõ khi có session đang mở) */}
            {activeManualSessions.length > 0 && (
              <button
                onClick={handleBulkCloseManual}
                disabled={isBulkClosing}
                className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-50 text-white text-xs font-bold shadow-lg shadow-rose-600/30 transition border border-rose-400/40 animate-pulse"
                title="Đóng toàn bộ các trình duyệt đang mở và lưu cookie mới"
              >
                <SquareX className="w-4 h-4" />
                {isBulkClosing ? "Đang đóng..." : `Đóng Tất Cả (${activeManualSessions.length})`}
              </button>
            )}

            {/* Nút Kiểm Tra Trạng Thái Hàng Loạt */}
            <button
              onClick={() => handleBulkCheckStatus(false)}
              disabled={isCheckingStatus || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-sky-600 to-blue-600 hover:from-sky-500 hover:to-blue-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-sky-600/20 transition border border-sky-400/30"
              title="Quét trạng thái thực tế của tất cả tài khoản (LIVE / EXPIRED / CAPTCHA / NET_ERROR)"
            >
              <Activity className={`w-4 h-4 text-sky-200 ${isCheckingStatus ? "animate-spin" : ""}`} />
              {isCheckingStatus ? "Đang quét trạng thái..." : "Kiểm Tra Trạng Thái"}
            </button>

            {/* Nút Check AVT / BIO thực tế */}
            <button
              onClick={() => handleCheckProfileAssets(selectedAccIds.length > 0)}
              disabled={isCheckingAssets || displayedAccounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-cyan-200 text-xs font-bold border border-cyan-500/30 transition"
              title="Kiểm tra thực tế trên TikTok xem tài khoản đã có Avatar và Bio hay chưa"
            >
              <Camera className={`w-4 h-4 text-cyan-300 ${isCheckingAssets ? "animate-spin" : ""}`} />
              {isCheckingAssets ? "Đang check AVT/BIO..." : "Check AVT / BIO"}
            </button>

            {/* Nút Ẩn Clip Riêng Tư Trực Tiếp */}
            <button
              onClick={() => setShowHidePrivateModal(true)}
              disabled={Boolean(hideStatus?.running) || activeAccounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-amber-300 text-xs font-bold border border-amber-500/30 transition"
              title="Mở trình duyệt chạy trực tiếp để ẩn các clip 0 view / view thấp hoặc bị cảnh báo vi phạm sang Riêng tư"
            >
              <EyeOff className="w-4 h-4 text-amber-400" />
              <span>Ẩn Clip Riêng Tư</span>
            </button>

            {/* Nút Tự Động Xử Lý Expired */}
            {accounts.some(a => a.cookie_status === "EXPIRED") && (
              <button
                onClick={() => handleBulkAutoRelogin()}
                disabled={isAutoRelogining}
                className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-rose-600 via-pink-600 to-amber-600 hover:from-rose-500 hover:to-amber-500 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-rose-600/30 transition border border-rose-400/40 animate-pulse"
                title="Tự động điền Username/Password đăng nhập lại cho toàn bộ các nick bị EXPIRED (nếu có Captcha chỉ việc kéo ghép hình)"
              >
                <KeyRound className={`w-4 h-4 text-amber-200 ${isAutoRelogining ? "animate-spin" : ""}`} />
                {isAutoRelogining ? "Đang xử lý đăng nhập..." : `Xử Lý Expired (${accounts.filter(a => a.cookie_status === "EXPIRED").length})`}
              </button>
            )}

            {/* Nút Chuẩn hóa Antidetect không mất Cookie */}
            <button
              onClick={() => handleAntidetectSync()}
              disabled={isSyncingAntidetect || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-emerald-700 to-teal-700 hover:from-emerald-600 hover:to-teal-600 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-emerald-600/20 transition border border-emerald-500/40"
              title="Bổ sung UA/Sec-CH-UA/ClientRects/MediaDevices & đồng bộ WebRTC/Timezone khớp Proxy cho tất cả nick mà GIỮ NGUYÊN Cookie & Profile"
            >
              <ShieldCheck className={`w-4 h-4 text-emerald-200 ${isSyncingAntidetect ? "animate-spin" : ""}`} />
              {isSyncingAntidetect ? "Đang chuẩn hóa..." : "🛡️ Chuẩn hóa Antidetect (Giữ Cookie)"}
            </button>

            {/* Nút Tạo mới Profile & Cấp vân tay sâu CDP */}
            <button
              onClick={handleRecreateProfilesDeep}
              disabled={isRecreatingProfiles || accounts.length === 0}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-gradient-to-r from-cyan-600 to-blue-700 hover:from-cyan-500 hover:to-blue-600 disabled:opacity-50 text-white text-xs font-bold shadow-md shadow-cyan-600/25 transition border border-cyan-400/30"
              title="Xóa sạch dữ liệu cũ, cấp mới 100% vân tay phần cứng sâu (GPU RTX, vi nhiễu Canvas 2D, AudioContext, CPU/RAM, Cổng CDP 922x)"
            >
              <Cpu className={`w-4 h-4 text-cyan-200 ${isRecreatingProfiles ? "animate-spin" : ""}`} />
              {isRecreatingProfiles ? "Đang tạo Profile..." : "⚡ Reset & Cấp Vân Tay Mới"}
            </button>

            {/* Nút Dọn dẹp & Mở khóa Trình duyệt */}
            <button
              onClick={handleCleanupLocks}
              disabled={isCleaningLocks}
              className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 text-xs font-semibold transition border border-slate-700 shadow-sm"
              title="Đóng tiến trình trình duyệt bị treo để giải phóng tài nguyên"
            >
              <Wrench className={`w-3.5 h-3.5 text-amber-400 ${isCleaningLocks ? "animate-spin" : ""}`} />
              {isCleaningLocks ? "Đang dọn dẹp..." : "Dọn dẹp & Mở khóa"}
            </button>

            <button
              onClick={() => {
                setTargetBulkSlots([]);
                setShowBulkModal(true);
              }}
              className="flex items-center gap-2 px-3 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-semibold shadow-md shadow-pink-600/20 transition"
            >
              <FileText className="w-3.5 h-3.5" /> Nhập Hàng Loạt
            </button>

            <button
              onClick={() => {
                setTargetSingleSlot(null);
                setShowAddModal(true);
              }}
              className="flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition border border-slate-700/60"
            >
              <Plus className="w-3.5 h-3.5 text-pink-400" /> Thêm Từng Acc
            </button>

            <input
              ref={zipFileInputRef}
              type="file"
              accept=".zip"
              className="hidden"
              onChange={handleImportZipFile}
            />
            <button
              onClick={() => zipFileInputRef.current?.click()}
              disabled={isImportingZip}
              className="flex items-center gap-2 px-3 py-2 rounded-lg bg-sky-950/80 hover:bg-sky-900 text-sky-200 text-xs font-semibold transition border border-sky-700/60 disabled:opacity-50"
              title="Nhập lại tài khoản kèm Cookie + Vân tay + Chrome Profile từ file .ZIP đã xuất"
            >
              <ArchiveRestore className={`w-3.5 h-3.5 text-sky-400 ${isImportingZip ? "animate-spin" : ""}`} />
              {isImportingZip ? "Đang nhập ZIP..." : "Nhập .ZIP"}
            </button>
          </div>

          <div className="flex items-center gap-2.5">
            {activeManualSessions.length > 0 && (
              <div className="flex items-center gap-1.5">
                <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-indigo-950/80 text-indigo-300 border border-indigo-700/60">
                  <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping"></span>
                  Đang mở {activeManualSessions.length} cửa sổ
                </span>
                <button
                  onClick={handleCheckManualSessions}
                  disabled={isCheckingStatus}
                  className="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold bg-emerald-950/80 hover:bg-emerald-900/80 text-emerald-300 border border-emerald-700/60 transition shadow-sm"
                  title="Quét tức thì trạng thái 10 cửa sổ đang mở trên màn hình (0ms - không tốn CPU)"
                >
                  <Activity className={`w-3 h-3 text-emerald-400 ${isCheckingStatus ? "animate-spin" : ""}`} />
                  Quét {activeManualSessions.length} Cửa Sổ
                </button>
              </div>
            )}
            {activeAccounts.some(isMissingAvtOrBio) && (
              <button
                onClick={() => {
                  const missingIds = activeAccounts.filter(isMissingAvtOrBio).map((a) => a.id);
                  setSelectedAccIds(missingIds);
                  toast.info(`Đã chọn ${missingIds.length} nick thiếu AVT hoặc BIO. Bấm "Setup Profile" và tick "Chỉ set phần còn thiếu" để bổ sung!`);
                }}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-cyan-950/80 hover:bg-cyan-900/80 text-cyan-300 border border-cyan-700/60 text-xs font-medium transition shadow-sm"
                title="Chọn nhanh tất cả tài khoản chưa có Avatar hoặc Bio để Set bổ sung"
              >
                <Camera className="w-3 h-3 text-cyan-400" /> Thiếu AVT/BIO ({activeAccounts.filter(isMissingAvtOrBio).length})
              </button>
            )}
            {accounts.some(a => ["EXPIRED", "CAPTCHA", "NET_ERROR"].includes(a.cookie_status)) && (
              <button
                onClick={handleSelectErrorAccounts}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-amber-950/80 hover:bg-amber-900/80 text-amber-300 border border-amber-700/60 text-xs font-medium transition shadow-sm"
                title="Tự động chọn các tài khoản bị lỗi hoặc bị logout"
              >
                <AlertTriangle className="w-3 h-3 text-amber-400" /> Chọn nick lỗi ({accounts.filter(a => ["EXPIRED", "CAPTCHA", "NET_ERROR"].includes(a.cookie_status)).length})
              </button>
            )}
            <span className="text-xs text-slate-400 font-mono">
              Đang xem: {displayedAccounts.length} / {activeGroup === "ARCHIVED" ? archivedAccounts.length : activeAccounts.length} nick
            </span>
          </div>
        </div>

        {/* Danh mục cụm 10 tài khoản (#1-10, #11-20, #21-30...) */}
        <div className="flex flex-wrap items-center gap-2">
          {groupNumbers.map((grp) => {
            const startId = (grp - 1) * 10 + 1;
            const endId = grp * 10;
            const countInGroup = activeAccounts.filter((a) => Math.ceil((getAccountSlot(a) || 1) / 10) === grp).length;
            const isActive = activeGroup === grp;
            return (
              <button
                key={grp}
                onClick={() => {
                  setActiveGroup(grp);
                  setSelectedAccIds([]);
                  setSelectedEmptySlots([]);
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition flex items-center gap-1.5 ${
                  isActive
                    ? "bg-pink-600/90 text-white border-pink-400 shadow-md shadow-pink-600/20"
                    : "bg-slate-900/80 text-slate-300 border-slate-800 hover:border-slate-700 hover:text-white"
                }`}
              >
                <span>Nhóm {grp} (#{startId}–#{endId})</span>
                <span className={`px-1.5 py-0.2 rounded text-[10px] font-mono ${isActive ? "bg-pink-800/80 text-pink-100" : "bg-slate-800 text-slate-400"}`}>
                  {countInGroup}
                </span>
              </button>
            );
          })}
          <button
            onClick={() => {
              setActiveGroup("READY");
              setSelectedAccIds([]);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition flex items-center gap-1.5 ${
              activeGroup === "READY"
                ? "bg-emerald-600/90 text-white border-emerald-400 shadow-md shadow-emerald-600/20"
                : "bg-emerald-950/40 text-emerald-300 border-emerald-800/60 hover:border-emerald-600"
            }`}
          >
            <span>✓ Sẵn sàng đăng (READY)</span>
            <span className={`px-1.5 py-0.2 rounded text-[10px] font-mono ${activeGroup === "READY" ? "bg-emerald-800 text-emerald-100" : "bg-emerald-950 text-emerald-400"}`}>
              {readyAccountsCount}
            </span>
          </button>
          <button
            onClick={() => {
              setActiveGroup("WARMUP");
              setSelectedAccIds([]);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition flex items-center gap-1.5 ${
              activeGroup === "WARMUP"
                ? "bg-amber-600/90 text-white border-amber-400 shadow-md shadow-amber-600/20"
                : "bg-amber-950/40 text-amber-300 border-amber-800/60 hover:border-amber-600"
            }`}
          >
            <span>⏳ Cần nuôi thêm (WARMUP)</span>
            <span className={`px-1.5 py-0.2 rounded text-[10px] font-mono ${activeGroup === "WARMUP" ? "bg-amber-800 text-amber-100" : "bg-amber-950 text-amber-400"}`}>
              {warmupAccountsCount}
            </span>
          </button>
          <button
            onClick={() => {
              setActiveGroup("all");
              setSelectedAccIds([]);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition flex items-center gap-1.5 ${
              activeGroup === "all"
                ? "bg-indigo-600/90 text-white border-indigo-400 shadow-md shadow-indigo-600/20"
                : "bg-slate-900/80 text-slate-300 border-slate-800 hover:border-slate-700 hover:text-white"
            }`}
          >
            <span>Tất cả</span>
            <span className={`px-1.5 py-0.2 rounded text-[10px] font-mono ${activeGroup === "all" ? "bg-indigo-800/80 text-indigo-100" : "bg-slate-800 text-slate-400"}`}>
              {activeAccounts.length}
            </span>
          </button>
          <button
            onClick={() => {
              setActiveGroup("ARCHIVED");
              setSelectedAccIds([]);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition flex items-center gap-1.5 ${
              activeGroup === "ARCHIVED"
                ? "bg-slate-600 text-white border-slate-400 shadow-md shadow-slate-600/20"
                : "bg-slate-950/80 text-slate-400 border-slate-800 hover:border-slate-600 hover:text-slate-200"
            }`}
            title="Kho lưu trữ tài khoản riêng — các nick đã cất vào đây sẽ không chạy tự động, có thể khôi phục dùng lại bất cứ lúc nào"
          >
            <Archive className="w-3.5 h-3.5" />
            <span>Kho lưu trữ</span>
            <span className={`px-1.5 py-0.2 rounded text-[10px] font-mono ${activeGroup === "ARCHIVED" ? "bg-slate-800 text-slate-100" : "bg-slate-900 text-slate-500"}`}>
              {archivedAccounts.length}
            </span>
          </button>

          {/* Thanh tìm kiếm & lọc Cookie nhanh */}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Tìm #ID, @username, lô, ghi chú..."
                className="pl-8 pr-3 py-1.5 w-56 rounded-lg bg-slate-900 border border-slate-800 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-pink-500"
              />
            </div>
            <select
              value={cookieStatusFilter}
              onChange={(e) => setCookieStatusFilter(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-xs text-slate-200 focus:outline-none focus:border-pink-500"
              title="Lọc theo trạng thái Cookie"
            >
              <option value="ALL">Tất cả Cookie</option>
              <option value="LIVE_OK">🟢 LIVE / VALID</option>
              <option value="EXPIRED">🔴 EXPIRED</option>
              <option value="CAPTCHA">🟡 CAPTCHA</option>
              <option value="NET_ERROR">⚪ NET_ERROR</option>
              <option value="UNCHECKED">⏳ UNCHECKED</option>
            </select>
          </div>
        </div>

        {/* Selected Accounts Bulk Action Bar */}
        {selectedAccIds.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl bg-pink-950/40 border border-pink-500/40 shadow-lg backdrop-blur-sm animate-in fade-in slide-in-from-top-2 duration-200">
            <div className="flex items-center gap-2 text-xs font-semibold text-pink-200">
              <span className="w-2.5 h-2.5 rounded-full bg-pink-400 animate-pulse"></span>
              Đã chọn: <b className="text-white text-sm font-mono">{selectedAccIds.length}</b> / {accounts.length} nick
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {/* Nút Chạy FYP đã chọn */}
              <button
                onClick={() => handleOpenFypModal()}
                disabled={isBulkFypRunning}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-orange-600 hover:bg-orange-500 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Lướt FYP cho các tài khoản đã chọn"
              >
                <Flame className="w-3.5 h-3.5" /> Chạy FYP ({selectedAccIds.length})
              </button>

              {/* Nút Dừng FYP đã chọn */}
              <button
                onClick={handleBulkStopFyp}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold shadow-sm transition"
                title="Dừng phiên lướt FYP cho các tài khoản đã chọn"
              >
                <Square className="w-3 h-3 fill-current" /> Dừng FYP ({selectedAccIds.length})
              </button>

              {/* Nút Setup Profile đã chọn */}
              <button
                onClick={() => handleOpenSetupModal()}
                disabled={isBulkSetupRunning}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-teal-600 hover:bg-teal-500 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Đổi Avatar, Tên, Bio cho các tài khoản đã chọn"
              >
                <UserCheck className="w-3.5 h-3.5" /> Setup Profile ({selectedAccIds.length})
              </button>

              {/* Nút Kiểm tra Trạng thái đã chọn */}
              <button
                onClick={() => handleBulkCheckStatus(true)}
                disabled={isCheckingStatus}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Quét trạng thái đăng nhập của các nick đã chọn"
              >
                <Activity className={`w-3.5 h-3.5 ${isCheckingStatus ? "animate-spin" : ""}`} /> Kiểm tra ({selectedAccIds.length})
              </button>

              {/* Nút Đăng nhập lại các nick đã chọn */}
              <button
                onClick={() => handleBulkAutoRelogin(selectedAccIds)}
                disabled={isAutoRelogining}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-500 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Tự động đăng nhập lại bằng User/Pass cho các nick đã chọn"
              >
                <KeyRound className="w-3.5 h-3.5" /> Đăng nhập lại ({selectedAccIds.length})
              </button>

              {/* Nút Chuẩn hóa Vân tay / Chuyển Engine cho các nick đã chọn */}
              <button
                onClick={() => handleAntidetectSync()}
                disabled={isSyncingAntidetect}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Đồng bộ vân tay sâu + WebRTC/Timezone khớp Proxy (giữ nguyên Cookie)"
              >
                <ShieldCheck className="w-3.5 h-3.5" /> Chuẩn hóa FP ({selectedAccIds.length})
              </button>

              <button
                onClick={() => handleAntidetectSync("CAMOUFOX_CPP")}
                disabled={isSyncingAntidetect}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-purple-700 hover:bg-purple-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Chuyển các tài khoản đã chọn sang nhân Camoufox C++ Firefox"
              >
                🦊 Camoufox C++ ({selectedAccIds.length})
              </button>

              <button
                onClick={() => handleAntidetectSync("PATCHRIGHT")}
                disabled={isSyncingAntidetect}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-700 hover:bg-amber-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Chuyển các tài khoản đã chọn sang nhân Patchright Chromium CDP"
              >
                ⚡ Chrome CDP ({selectedAccIds.length})
              </button>

              {/* Nút Cấp vân tay sâu cho các nick đã chọn */}
              <button
                onClick={handleRecreateProfilesDeep}
                disabled={isRecreatingProfiles}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-700 hover:bg-cyan-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Tạo mới profile và cấp vân tay sâu cho các nick đã chọn"
              >
                <Cpu className="w-3.5 h-3.5 text-cyan-200" /> Reset Profile ({selectedAccIds.length})
              </button>

              {activeGroup !== "ARCHIVED" && (
                <button
                  onClick={() => setShowHidePrivateModal(true)}
                  disabled={Boolean(hideStatus?.running)}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-700/80 hover:bg-amber-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                  title="Ẩn các clip view thấp / vi phạm sang Riêng tư cho các nick đã chọn"
                >
                  <EyeOff className="w-3.5 h-3.5" /> Ẩn clip riêng tư ({selectedAccIds.length})
                </button>
              )}

              <button
                onClick={() => handleOpenResetPwdModal(selectedAccIds)}
                disabled={Boolean(resetPwdStatus?.running)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-violet-700 hover:bg-violet-600 disabled:opacity-50 text-white text-xs font-semibold shadow-sm transition"
                title="Đổi mật khẩu TikTok qua luồng Quên mật khẩu (chạy tuần tự từng acc)"
              >
                <Lock className="w-3.5 h-3.5" /> Đổi mật khẩu ({selectedAccIds.length})
              </button>

              {/* Nút Chuyển vào Kho lưu trữ / Khôi phục ra dùng */}
              {activeGroup === "ARCHIVED" ? (
                <button
                  onClick={() => handleBulkArchiveSelected(false)}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white text-xs font-semibold shadow-sm transition"
                  title="Đem các tài khoản đã chọn ra khỏi kho lưu trữ để dùng lại"
                >
                  <ArchiveRestore className="w-3.5 h-3.5" /> Khôi phục ra dùng ({selectedAccIds.length})
                </button>
              ) : (
                <button
                  onClick={() => handleBulkArchiveSelected(true)}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 text-amber-200 border border-amber-500/30 text-xs font-semibold shadow-sm transition"
                  title="Chuyển các tài khoản đã chọn vào kho lưu trữ riêng (sau này đem ra dùng sau)"
                >
                  <Archive className="w-3.5 h-3.5 text-amber-300" /> Lưu trữ ({selectedAccIds.length})
                </button>
              )}

              {/* Nút Xóa nick đã chọn */}
              <button
                onClick={handleBulkDeleteSelected}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-rose-950 text-slate-300 hover:text-rose-300 text-xs font-medium border border-slate-700 hover:border-rose-800 transition"
                title="Xóa các tài khoản đã chọn"
              >
                <Trash2 className="w-3.5 h-3.5" /> Xóa ({selectedAccIds.length})
              </button>

              {/* Nút Bỏ chọn */}
              <button
                onClick={() => setSelectedAccIds([])}
                className="text-xs text-slate-400 hover:text-white px-2.5 py-1.5 rounded hover:bg-slate-800 transition"
              >
                Bỏ chọn
              </button>
            </div>
          </div>
        )}

        {/* Banner & nút Xuất TXT / Excel riêng cho Kho lưu trữ */}
        {activeGroup === "ARCHIVED" && (
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 rounded-xl bg-slate-900/90 border border-slate-700/80 shadow">
            <div className="flex items-center gap-2.5 text-xs text-slate-300">
              <Archive className="w-4 h-4 text-amber-400" />
              <span>
                Đang xem <b className="text-white">Kho lưu trữ tài khoản riêng</b> ({archivedAccounts.length} nick). Các tài khoản này được cách ly khỏi lịch đăng tự động.
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={async () => {
                  if (!confirm("⚠️ Xuất tệp TXT kho lưu trữ (plaintext). Tiếp tục?")) return;
                  const exportIds = selectedAccIds.length > 0 ? selectedAccIds : archivedAccounts.map((a) => a.id);
                  const q = exportIds.length > 0 ? `&account_ids=${exportIds.join(",")}` : "";
                  try {
                    await downloadAuthenticatedFile(
                      `${API_BASE}/accounts/export?format=txt&archived=true${q}`,
                      `tiktok_archived_${new Date().toISOString().slice(0, 10)}.txt`
                    );
                  } catch (err: any) {
                    toast.error(err?.message || "Lỗi xuất TXT Kho");
                  }
                }}
                disabled={archivedAccounts.length === 0}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-bold border border-slate-600 transition"
              >
                <FileText className="w-3.5 h-3.5 text-slate-300" />
                {selectedAccIds.length > 0 ? `Xuất TXT đã chọn (${selectedAccIds.length})` : `Xuất TXT Kho (${archivedAccounts.length})`}
              </button>
              <button
                onClick={async () => {
                  if (!confirm("⚠️ Xuất tệp Excel kho lưu trữ (plaintext). Tiếp tục?")) return;
                  const exportIds = selectedAccIds.length > 0 ? selectedAccIds : archivedAccounts.map((a) => a.id);
                  const q = exportIds.length > 0 ? `&account_ids=${exportIds.join(",")}` : "";
                  try {
                    await downloadAuthenticatedFile(
                      `${API_BASE}/accounts/export?format=csv&archived=true${q}`,
                      `tiktok_archived_${new Date().toISOString().slice(0, 10)}.csv`
                    );
                  } catch (err: any) {
                    toast.error(err?.message || "Lỗi xuất Excel Kho");
                  }
                }}
                disabled={archivedAccounts.length === 0}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-800/80 hover:bg-emerald-700 disabled:opacity-40 text-emerald-100 text-xs font-bold border border-emerald-600/60 transition"
              >
                <FileText className="w-3.5 h-3.5 text-emerald-300" />
                {selectedAccIds.length > 0 ? `Xuất Excel đã chọn (${selectedAccIds.length})` : `Xuất Excel Kho (${archivedAccounts.length})`}
              </button>
            </div>
          </div>
        )}

        {/* Empty Slot Bulk Selection Bar */}
        {selectedEmptySlots.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-gradient-to-r from-emerald-950/80 via-slate-900 to-slate-900 border border-emerald-500/40 shadow-lg">
            <div className="flex items-center gap-2.5">
              <span className="inline-flex items-center justify-center px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-500 text-white">
                {selectedEmptySlots.length}
              </span>
              <span className="text-xs font-medium text-emerald-200">
                slot trống đang chọn:{" "}
                <span className="font-mono text-white">
                  {[...selectedEmptySlots].sort((a, b) => a - b).map((s) => `#${s}`).join(", ")}
                </span>
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  setTargetBulkSlots([...selectedEmptySlots].sort((a, b) => a - b));
                  setShowBulkModal(true);
                }}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold shadow-sm transition"
              >
                <Plus className="w-3.5 h-3.5" /> Thêm acc vào {selectedEmptySlots.length} slot đã chọn
              </button>
              <button
                onClick={() => setSelectedEmptySlots([])}
                className="text-xs text-slate-400 hover:text-white px-2.5 py-1.5 rounded hover:bg-slate-800 transition"
              >
                Bỏ chọn slot
              </button>
            </div>
          </div>
        )}

        {/* Tiến trình Ẩn Clip Riêng Tư Trực Tiếp */}
        {hideStatus?.running && (
          <div className="bg-amber-950/30 border border-amber-500/40 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-xs font-bold text-amber-300">
                <RefreshCw className="w-4 h-4 animate-spin" />
                <span>
                  Đang ẩn clip riêng tư trực tiếp: Kênh {hideStatus.processed_accounts}/{hideStatus.total_accounts}
                  {hideStatus.current_account_id ? ` (Acc #${getSlotById(hideStatus.current_account_id)})` : ""}
                </span>
                <span className="font-mono text-emerald-400">• Đã ẩn: {hideStatus.hidden_count}</span>
                {hideStatus.failed_count > 0 && (
                  <span className="font-mono text-rose-400">• Lỗi: {hideStatus.failed_count}</span>
                )}
              </div>
              {Array.isArray(hideStatus.logs) && hideStatus.logs.length > 0 && (() => {
                const lastLog = hideStatus.logs[hideStatus.logs.length - 1];
                const logText =
                  typeof lastLog === "string"
                    ? lastLog
                    : lastLog?.message ||
                      `Acc #${getSlotById(lastLog?.account_id || 0)}: ẩn ${lastLog?.hidden_count || 0}, lỗi ${lastLog?.failed_count || 0}${lastLog?.error ? ` (${lastLog.error})` : ""}`;
                return <p className="text-[11px] font-mono text-slate-300">{logText}</p>;
              })()}
            </div>
            <button
              onClick={handleStopHidePrivate}
              disabled={Boolean(hideStatus.stop_requested)}
              className="px-3 py-1.5 bg-rose-600 hover:bg-rose-500 text-white font-bold text-xs rounded-lg flex items-center gap-1.5 transition disabled:opacity-50"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
              <span>{hideStatus.stop_requested ? "Đang dừng..." : "Dừng ẩn clip"}</span>
            </button>
          </div>
        )}

        {/* Tiến trình Đổi Mật Khẩu (Quên mật khẩu) */}
        {resetPwdStatus?.running && (
          <div className="bg-violet-950/30 border border-violet-500/40 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-xs font-bold text-violet-300">
                <RefreshCw className="w-4 h-4 animate-spin" />
                <span>
                  Đang đổi mật khẩu (Quên mật khẩu): Acc {resetPwdStatus.processed}/{resetPwdStatus.total}
                  {resetPwdStatus.current_account_id ? ` (Acc #${getSlotById(resetPwdStatus.current_account_id)})` : ""}
                </span>
                <span className="font-mono text-emerald-400">• Thành công: {resetPwdStatus.succeeded}</span>
                {resetPwdStatus.failed > 0 && (
                  <span className="font-mono text-rose-400">• Lỗi: {resetPwdStatus.failed}</span>
                )}
              </div>
              {Array.isArray(resetPwdStatus.logs) && resetPwdStatus.logs.length > 0 && (
                <p className="text-[11px] font-mono text-slate-300">
                  {String(resetPwdStatus.logs[resetPwdStatus.logs.length - 1])}
                </p>
              )}
            </div>
            <button
              onClick={handleStopResetPwd}
              disabled={Boolean(resetPwdStatus.stop_requested)}
              className="px-3 py-1.5 bg-rose-600 hover:bg-rose-500 text-white font-bold text-xs rounded-lg flex items-center gap-1.5 transition disabled:opacity-50"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
              <span>{resetPwdStatus.stop_requested ? "Đang dừng..." : "Dừng đổi MK"}</span>
            </button>
          </div>
        )}

        {/* Thanh Đồng bộ Nhiều Cửa Sổ (hiện tự động khi đang mở >= 2 cửa sổ TikTok) */}
        {(activeManualSessions.length >= 2 || winSyncActive) && (
          <div className="bg-slate-900/90 border border-indigo-500/40 rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3 shadow-lg">
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30 font-bold">
                <MonitorPlay className="w-3.5 h-3.5" />
                Đồng bộ {activeManualSessions.length} Cửa sổ TikTok
              </span>
              <select
                value={winSyncMasterId}
                onChange={(e) => {
                  setWinSyncMasterId(e.target.value);
                  setWinSyncSlaveIds(activeManualSessions.map((id) => `acc_${id}`).filter((sid) => sid !== e.target.value));
                }}
                disabled={winSyncActive}
                className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-white"
              >
                {activeManualSessions.map((id) => {
                  const found = accounts.find((a) => a.id === id);
                  const slot = found ? getAccountSlot(found) : id;
                  return (
                    <option key={id} value={`acc_${id}`}>
                      Master: #{slot} {found?.username ? `@${found.username}` : ""}
                    </option>
                  );
                })}
              </select>
              <select
                value={winSyncMode}
                onChange={(e) => setWinSyncMode(e.target.value as "cdp_dom" | "win32_os")}
                disabled={winSyncActive}
                className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
              >
                <option value="cdp_dom">CDP DOM Sync (Click / Nhập / Scroll)</option>
                <option value="win32_os">Win32 OS Tọa độ</option>
              </select>
              <button
                type="button"
                onClick={handleToggleWindowSync}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold inline-flex items-center gap-1.5 transition ${
                  winSyncActive
                    ? "bg-rose-600 hover:bg-rose-500 text-white"
                    : "bg-indigo-600 hover:bg-indigo-500 text-white"
                }`}
              >
                {winSyncActive ? <><Square className="w-3 h-3 fill-current" /> Dừng Sync</> : <><Play className="w-3 h-3 fill-current" /> Bật Sync ({winSyncSlaveIds.length} Slave)</>}
              </button>
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              <input
                type="text"
                value={winSyncUrl}
                onChange={(e) => setWinSyncUrl(e.target.value)}
                placeholder="https://www.tiktok.com"
                className="px-2.5 py-1.5 w-48 rounded-lg bg-slate-950 border border-slate-800 font-mono text-white"
              />
              <button
                type="button"
                onClick={() =>
                  syncBroadcastUrl(winSyncUrl)
                    .then(() => toast.success("Đã chuyển URL toàn bộ cửa sổ"))
                    .catch((err: any) => toast.error(err?.message || "Lỗi đồng bộ URL"))
                }
                className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 font-medium"
              >
                Mở URL
              </button>
              <button
                type="button"
                onClick={() =>
                  syncBroadcastReload()
                    .then(() => toast.success("Đã Reload toàn bộ cửa sổ"))
                    .catch((err: any) => toast.error(err?.message || "Lỗi Reload đồng bộ"))
                }
                className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200"
                title="Reload đồng bộ tất cả cửa sổ"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* Accounts Table */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
          <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/60 text-slate-400 border-b border-slate-800">
              <tr>
                <th className="p-3 w-8 text-center">
                  <input 
                    type="checkbox"
                    checked={displayedAccounts.length > 0 && displayedAccounts.every(a => selectedAccIds.includes(a.id))}
                    onChange={(e) => {
                      if (e.target.checked) {
                        setSelectedAccIds(displayedAccounts.map(a => a.id));
                      } else {
                        setSelectedAccIds([]);
                      }
                    }}
                    title="Chọn tất cả / Bỏ chọn tất cả"
                    className="w-4 h-4 rounded border-slate-700 bg-slate-900 text-pink-500 focus:ring-0 cursor-pointer"
                  />
                </th>
                <th className="p-3">ID</th>
                <th className="p-3">Kênh & Username</th>
                <th className="p-3">Lô (Batch)</th>
                <th className="p-3">Proxy VN</th>
                <th className="p-3">Cookie</th>
                <th className="p-3 min-w-[220px]">Tiến trình & Hoạt động (Live Status)</th>
                <th className="p-3 whitespace-nowrap">Followers | Tim</th>
                <th className="p-3 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {(() => {
                const showFixedSlots =
                  typeof activeGroup === "number" &&
                  !searchQuery.trim() &&
                  cookieStatusFilter === "ALL";
                const startSlot = typeof activeGroup === "number" ? (activeGroup - 1) * 10 + 1 : 1;
                const endSlot =
                  typeof activeGroup === "number"
                    ? Math.min(activeGroup * 10, Math.max(maxAccountSlot, 10))
                    : 0;
                const slotNumbers = showFixedSlots && endSlot >= startSlot
                  ? Array.from({ length: endSlot - startSlot + 1 }, (_, i) => startSlot + i)
                  : [];

                const accBySlot = new Map<number, any[]>();
                displayedAccounts.forEach((a) => {
                  const s = getAccountSlot(a);
                  const list = accBySlot.get(s) || [];
                  list.push(a);
                  accBySlot.set(s, list);
                });

                type SlotRow = { type: "account"; acc: any } | { type: "empty"; slot: number };
                const rowsToRender: SlotRow[] = showFixedSlots
                  ? slotNumbers.flatMap<SlotRow>((s) => {
                      const list = accBySlot.get(s);
                      return list && list.length > 0
                        ? list.map<SlotRow>((acc) => ({ type: "account", acc }))
                        : [{ type: "empty", slot: s }];
                    })
                  : displayedAccounts.map<SlotRow>((acc) => ({ type: "account", acc }));

                if (rowsToRender.length === 0) {
                  return (
                    <tr>
                      <td colSpan={9} className="p-8 text-center text-slate-500">
                        {accounts.length === 0 ? (
                          <>Chưa có tài khoản nào. Hãy bấm <b>"Nhập Hàng Loạt"</b> để nạp danh sách tài khoản!</>
                        ) : activeGroup === "ARCHIVED" ? (
                          <>Kho lưu trữ đang trống.</>
                        ) : (
                          <>Nhóm này chưa có tài khoản nào.</>
                        )}
                      </td>
                    </tr>
                  );
                }

                return rowsToRender.map((row) => {
                  if (row.type === "empty") {
                    const slotNum = row.slot;
                    const isSlotChecked = selectedEmptySlots.includes(slotNum);
                    return (
                      <tr
                        key={`empty-slot-${slotNum}`}
                        className={`transition border-dashed ${
                          isSlotChecked
                            ? "bg-emerald-950/20 border-l-2 border-emerald-500"
                            : "bg-slate-950/30 hover:bg-slate-900/50"
                        }`}
                      >
                        <td className="p-3 w-8 text-center">
                          <input
                            type="checkbox"
                            checked={isSlotChecked}
                            onChange={(e) => {
                              if (e.target.checked) {
                                setSelectedEmptySlots((prev) => [...prev, slotNum]);
                              } else {
                                setSelectedEmptySlots((prev) => prev.filter((s) => s !== slotNum));
                              }
                            }}
                            title={`Chọn Slot #${slotNum} trống`}
                            className="w-4 h-4 rounded border-slate-700 bg-slate-900 text-emerald-500 focus:ring-0 cursor-pointer"
                          />
                        </td>
                        <td className="p-3 font-mono text-slate-500">#{slotNum}</td>
                        <td colSpan={6} className="p-3">
                          <div className="flex items-center gap-2 text-slate-500">
                            <span className="px-2 py-0.5 rounded bg-slate-800/80 border border-slate-700/60 text-[10px] font-mono text-slate-400">
                              SLOT TRỐNG
                            </span>
                            <span className="text-xs italic">
                              Vị trí #{slotNum} đang trống (đã lưu trữ hoặc chưa nạp nick)
                            </span>
                          </div>
                        </td>
                        <td className="p-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              onClick={() => {
                                setTargetSingleSlot(slotNum);
                                setShowAddModal(true);
                              }}
                              className="px-2.5 py-1 rounded-lg bg-emerald-900/50 hover:bg-emerald-700/70 text-emerald-200 border border-emerald-700/50 text-[11px] font-semibold inline-flex items-center gap-1 transition"
                              title={`Thêm 1 tài khoản mới vào đúng Slot #${slotNum}`}
                            >
                              <Plus className="w-3 h-3" /> Thêm acc lẻ
                            </button>
                            <button
                              onClick={() => {
                                setTargetBulkSlots([slotNum]);
                                setShowBulkModal(true);
                              }}
                              className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 text-[11px] font-medium inline-flex items-center gap-1 transition"
                              title={`Nhập hàng loạt bắt đầu từ Slot #${slotNum}`}
                            >
                              <FileText className="w-3 h-3" /> Nhập text
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  }

                  const acc = row.acc;
                  const slotDisplay = getAccountSlot(acc);
                  const isOpen = activeManualSessions.includes(acc.id);
                  const isSelected = selectedAccIds.includes(acc.id);
                  return (
                    <tr 
                      key={acc.id} 
                      className={`hover:bg-slate-800/40 transition ${
                        isSelected 
                          ? "bg-pink-950/20 border-l-2 border-pink-500" 
                          : isOpen 
                          ? "bg-indigo-950/20 border-l-2 border-indigo-500" 
                          : ""
                      }`}
                    >
                      <td className="p-3 w-8 text-center" onClick={(e) => e.stopPropagation()}>
                        <input 
                          type="checkbox"
                          checked={isSelected}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setSelectedAccIds(prev => [...prev, acc.id]);
                            } else {
                              setSelectedAccIds(prev => prev.filter(id => id !== acc.id));
                            }
                          }}
                          className="w-4 h-4 rounded border-slate-700 bg-slate-900 text-pink-500 focus:ring-0 cursor-pointer"
                        />
                      </td>
                      <td className="p-3 font-mono text-slate-500" title={acc.id !== slotDisplay ? `DB ID: #${acc.id}` : undefined}>
                        #{slotDisplay}
                      </td>
                      <td className="p-3">
                        {acc.username ? (
                          <a
                            href={`https://www.tiktok.com/@${encodeURIComponent(String(acc.username).replace(/^@/, ""))}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            title={`Mở kênh trên TikTok: https://www.tiktok.com/@${String(acc.username).replace(/^@/, "")}`}
                            className="group/link block w-fit"
                          >
                            <div className="font-medium text-white group-hover/link:text-pink-400 transition flex items-center gap-1.5">
                              <span>{acc.display_name || "Chưa có tên kênh"}</span>
                              <ExternalLink className="w-3 h-3 opacity-0 group-hover/link:opacity-100 text-pink-400 transition-opacity" />
                              {isOpen && (
                                <span className="w-2 h-2 rounded-full bg-emerald-400" title="Cửa sổ đang mở"></span>
                              )}
                            </div>
                            <div className="text-[11px] text-pink-400 group-hover/link:underline font-mono">
                              @{acc.username.replace(/^@/, "")}
                            </div>
                          </a>
                        ) : (
                          <>
                            <button
                              type="button"
                              onClick={() => setDetailAccount(acc)}
                              className="font-medium text-white hover:text-pink-400 transition flex items-center gap-1.5 text-left"
                              title="Mở bảng chi tiết / Chỉnh sửa"
                            >
                              {acc.display_name || "Chưa có tên kênh"}
                              {isOpen && (
                                <span className="w-2 h-2 rounded-full bg-emerald-400" title="Cửa sổ đang mở"></span>
                              )}
                            </button>
                            <div className="text-[11px] text-slate-500 font-mono">
                              Chưa đặt ID TikTok
                            </div>
                          </>
                        )}
                        <div className="mt-1 flex flex-wrap items-center gap-1">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${
                              acc.has_avatar === true || (acc.has_avatar == null && acc.avatar_path)
                                ? "bg-emerald-950/60 text-emerald-300 border-emerald-700/50"
                                : acc.has_avatar === false
                                ? "bg-rose-950/60 text-rose-300 border-rose-700/50"
                                : "bg-slate-900 text-slate-400 border-slate-700/60"
                            }`}
                            title={
                              acc.has_avatar === true
                                ? "Đã có Avatar trên TikTok"
                                : acc.has_avatar === false
                                ? "Chưa có Avatar thật trên TikTok"
                                : "Chưa check thực tế trên TikTok"
                            }
                          >
                            {acc.has_avatar === true || (acc.has_avatar == null && acc.avatar_path) ? "AVT ✓" : acc.has_avatar === false ? "Thiếu AVT" : "AVT ?"}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${
                              acc.has_bio === true || (acc.has_bio == null && acc.bio)
                                ? "bg-emerald-950/60 text-emerald-300 border-emerald-700/50"
                                : acc.has_bio === false
                                ? "bg-amber-950/60 text-amber-300 border-amber-700/50"
                                : "bg-slate-900 text-slate-400 border-slate-700/60"
                            }`}
                            title={
                              acc.has_bio === true
                                ? "Đã có Bio trên TikTok"
                                : acc.has_bio === false
                                ? "Chưa có Bio trên TikTok"
                                : "Chưa check thực tế trên TikTok"
                            }
                          >
                            {acc.has_bio === true || (acc.has_bio == null && acc.bio) ? "BIO ✓" : acc.has_bio === false ? "Thiếu BIO" : "BIO ?"}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center gap-1.5 flex-wrap">
                          <button
                            onClick={async (e) => {
                              e.stopPropagation();
                              try {
                                const nextGroup = (acc.readiness_group || "WARMUP") === "READY" ? "WARMUP" : "READY";
                                await setAccountReadinessGroup(acc.id, nextGroup);
                                toast.success(`Đã chuyển Acc #${acc.id} sang nhóm ${nextGroup}`);
                                await loadData();
                              } catch (err: any) {
                                toast.error(err?.message || "Lỗi chuyển nhóm tài khoản");
                              }
                            }}
                            title={acc.readiness_reason || "Bấm để chuyển tay giữa READY và WARMUP"}
                            className={`px-1.5 py-0.5 rounded text-[10px] font-bold border transition ${
                              (acc.readiness_group || "WARMUP") === "READY"
                                ? "bg-emerald-950/80 text-emerald-400 border-emerald-700/60 hover:bg-emerald-900/80"
                                : "bg-amber-950/80 text-amber-400 border-amber-700/60 hover:bg-amber-900/80"
                            }`}
                          >
                            {(acc.readiness_group || "WARMUP") === "READY" ? "✓ READY" : "⏳ WARMUP"}
                          </button>
                          {acc.niche_id && (() => {
                            const matchedNiche = niches.find((n) => n.id === acc.niche_id);
                            return matchedNiche ? (
                              <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-fuchsia-950/70 text-fuchsia-300 border border-fuchsia-800/60">
                                {matchedNiche.name}
                              </span>
                            ) : null;
                          })()}
                        </div>
                      </td>
                      <td className="p-3 font-mono text-slate-400">{acc.batch_name || "-"}</td>
                      <td className="p-3">
                        <div className="flex flex-col gap-1.5">
                          <select
                            value={acc.proxy_id ?? ""}
                            onChange={(e) => handleAssignProxyToAccount(acc.id, e.target.value ? Number(e.target.value) : null)}
                            className={`w-full max-w-[170px] bg-slate-950/90 border rounded-lg px-2 py-1 text-[11px] font-mono focus:outline-none focus:border-pink-500 cursor-pointer transition ${
                              acc.proxy_id
                                ? "border-emerald-700/60 text-emerald-400"
                                : "border-slate-800 text-slate-400"
                            }`}
                            title="Chọn / Gán Proxy VN cho tài khoản này"
                          >
                            <option value="" className="bg-slate-900 text-slate-400">
                              -- Chưa gắn Proxy --
                            </option>
                            {proxies.map((p) => (
                              <option key={p.id} value={p.id} className="bg-slate-900 text-slate-200">
                                #{p.id} {p.host}:{p.port} {p.status === "ALIVE" ? "🟢" : ""}
                              </option>
                            ))}
                          </select>
                          {(() => {
                            const px = acc.proxy_id ? proxyById.get(Number(acc.proxy_id)) : null;
                            const sharedCnt = acc.proxy_id ? (proxyUsageCounts[Number(acc.proxy_id)] || 0) : 0;
                            const isCamoufox = acc.browser_engine === "CAMOUFOX_CPP";
                            const fpOk = Boolean(acc.fingerprint_depth_ok) && (acc.fingerprint_risk_score ?? 0) === 0;
                            return (
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span
                                  className={`w-fit inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold border ${
                                    isCamoufox
                                      ? "bg-purple-950/80 text-purple-300 border-purple-600/70"
                                      : "bg-amber-950/80 text-amber-300 border-amber-600/70"
                                  }`}
                                  title={isCamoufox ? "Camoufox C++ Patched Firefox" : "Patchright Chromium CDP Stealth"}
                                >
                                  {isCamoufox ? "🦊 Camoufox C++" : "⚡ Chrome"}
                                </span>
                                <span
                                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border w-fit ${
                                    fpOk
                                      ? "bg-emerald-950/80 text-emerald-300 border-emerald-700/60"
                                      : "bg-amber-950/80 text-amber-300 border-amber-700/60"
                                  }`}
                                  title={`Risk Score vân tay: ${acc.fingerprint_risk_score ?? 0}/100 • CDP Port: ${acc.debug_port || (9222 + acc.id)}`}
                                >
                                  <Cpu className="w-2.5 h-2.5" />
                                  {fpOk ? "FP Sâu ✓" : acc.fingerprint_depth_ok ? `Risk ${acc.fingerprint_risk_score}` : "FP Cũ"}
                                </span>
                                {px && px.last_trust_grade && (
                                  <span
                                    className={`inline-flex items-center px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border ${
                                      px.status === "DIRTY_IP" || px.last_trust_grade === "SPAM"
                                        ? "bg-rose-950/90 text-rose-300 border-rose-600/70"
                                        : px.last_trust_grade === "CLEAN"
                                        ? "bg-emerald-950/70 text-emerald-300 border-emerald-700/50"
                                        : "bg-amber-950/70 text-amber-300 border-amber-700/50"
                                    }`}
                                    title={`${px.last_ip_type || ""} • Fraud Score: ${px.last_fraud_score ?? 0}/100`}
                                  >
                                    {px.status === "DIRTY_IP" || px.last_trust_grade === "SPAM"
                                      ? `IP BẨN (${px.last_fraud_score ?? 0})`
                                      : `${px.last_trust_grade} (${px.last_fraud_score ?? 0})`}
                                  </span>
                                )}
                                {sharedCnt >= 2 && (
                                  <span
                                    className={`inline-flex items-center px-1.5 py-0.5 rounded text-[9px] font-mono border ${
                                      sharedCnt >= 3
                                        ? "bg-rose-950/70 text-rose-300 border-rose-700/60"
                                        : "bg-slate-900 text-slate-300 border-slate-700"
                                    }`}
                                    title={`Có ${sharedCnt} tài khoản dùng chung Proxy #${acc.proxy_id} (bộ giãn nhịp tự động tách giờ)`}
                                  >
                                    {sharedCnt}/IP
                                  </span>
                                )}
                              </div>
                            );
                          })()}
                        </div>
                      </td>
                      <td className="p-3">
                        {(() => {
                          const status = acc.cookie_status;
                          if (status === "LIVE" || status === "VALID") {
                            return (
                              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-950 text-emerald-400 border border-emerald-800 flex items-center gap-1 w-fit">
                                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                                {status === "LIVE" ? "LIVE" : "VALID"}
                              </span>
                            );
                          }
                          if (status === "EXPIRED") {
                            return (
                              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-950 text-rose-400 border border-rose-800 flex items-center gap-1 w-fit" title="Tài khoản đã bị đăng xuất trên trình duyệt">
                                <span className="w-1.5 h-1.5 rounded-full bg-rose-400"></span>
                                EXPIRED
                              </span>
                            );
                          }
                          if (status === "CAPTCHA") {
                            return (
                              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-950 text-amber-300 border border-amber-800 flex items-center gap-1 w-fit animate-pulse" title="Trình duyệt đang dừng ở màn hình giải Captcha ghép hình">
                                <span className="w-1.5 h-1.5 rounded-full bg-amber-400"></span>
                                CAPTCHA
                              </span>
                            );
                          }
                          if (status === "NET_ERROR") {
                            return (
                              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300 border border-slate-700 flex items-center gap-1 w-fit" title="Không thể kết nối (Proxy die hoặc mất mạng)">
                                <span className="w-1.5 h-1.5 rounded-full bg-slate-400"></span>
                                NET_ERROR
                              </span>
                            );
                          }
                          return (
                            <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-slate-900 text-slate-400 border border-slate-800">
                              {status || "MỚI"}
                            </span>
                          );
                        })()}
                      </td>
                      <td className="p-3">
                        {(() => {
                          const live = liveStatuses[String(acc.id)] || { state: "IDLE", message: "Rảnh rỗi", progress: 0 };
                          const isFyp = live.state === "RUNNING_FYP";
                          const isSetup = live.state === "RUNNING_SETUP";
                          const isWarmup = live.state === "RUNNING_WARMUP";
                          const isUpload = live.state === "RUNNING_UPLOAD";
                          const isManualPostWait = live.state === "AWAITING_MANUAL_POST";
                          const isCooldownFyp = live.state === "COOLDOWN_FYP";
                          const isCheck = live.state === "RUNNING_CHECK";
                          const isLogin = live.state === "RUNNING_LOGIN";
                          const isPausedHuman = live.state === "PAUSED_HUMAN";
                          const isGenericRunning = live.state === "RUNNING";
                          const isManual = live.state === "MANUAL_TAKEOVER" || isOpen;
                          const isErr = live.state === "ERROR";

                          if (isUpload || isManualPostWait || isCooldownFyp) {
                            const remSec = live.extra?.remaining_seconds;
                            return (
                              <div className="space-y-1 max-w-[230px]">
                                <div className="flex items-center justify-between gap-1">
                                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border animate-pulse ${
                                    isManualPostWait
                                      ? "bg-amber-950 text-amber-300 border-amber-500/60"
                                      : isCooldownFyp
                                      ? "bg-cyan-950 text-cyan-300 border-cyan-500/60"
                                      : "bg-pink-950 text-pink-300 border-pink-500/60"
                                  }`}>
                                    <Upload className="w-3 h-3" />
                                    {isManualPostWait ? "Chờ bấm Đăng" : isCooldownFyp ? "Hạ nhiệt FYP" : "Đang Đăng bài"}
                                  </span>
                                  {typeof remSec === "number" ? (
                                    <span className="text-[10px] font-mono text-cyan-300 font-bold">{remSec}s</span>
                                  ) : (
                                    <span className="text-[10px] font-mono text-pink-400 font-bold">{live.progress || 0}%</span>
                                  )}
                                </div>
                                <div className="text-[11px] text-slate-200 font-medium truncate" title={live.message}>
                                  {live.message}
                                </div>
                              </div>
                            );
                          }

                          if (isCheck || isLogin || isPausedHuman || isGenericRunning) {
                            return (
                              <div className="space-y-1 max-w-[230px]">
                                <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border animate-pulse ${
                                  isPausedHuman
                                    ? "bg-amber-950 text-amber-300 border-amber-500/70"
                                    : isLogin
                                    ? "bg-fuchsia-950 text-fuchsia-300 border-fuchsia-500/60"
                                    : "bg-sky-950 text-sky-300 border-sky-500/60"
                                }`}>
                                  <Activity className="w-3 h-3" />
                                  {isPausedHuman
                                    ? "Chờ kéo Captcha"
                                    : isLogin
                                    ? "Đang Đăng nhập"
                                    : isCheck
                                    ? "Đang Kiểm tra"
                                    : "Đang thực thi"}
                                </span>
                                <div className="text-[11px] text-slate-200 truncate" title={live.message}>
                                  {live.message}
                                </div>
                              </div>
                            );
                          }

                          if (isFyp) {
                            return (
                              <div className="space-y-1 max-w-[230px]">
                                <div className="flex items-center justify-between gap-1">
                                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-950 text-amber-300 border border-amber-500/60 animate-pulse">
                                    <Flame className="w-3 h-3 text-amber-400" /> Đang lướt FYP
                                  </span>
                                  <span className="text-[10px] font-mono text-amber-400 font-bold">{live.progress || 0}%</span>
                                </div>
                                <div className="text-[11px] text-amber-100 font-medium truncate" title={live.message}>
                                  {live.message}
                                </div>
                                <div className="w-full bg-slate-800 rounded-full h-1.5 overflow-hidden">
                                  <div 
                                    className="bg-gradient-to-r from-amber-500 to-orange-500 h-1.5 rounded-full transition-all duration-300" 
                                    style={{ width: `${Math.max(5, Math.min(100, live.progress || 0))}%` }}
                                  />
                                </div>
                              </div>
                            );
                          }

                          if (isSetup) {
                            return (
                              <div className="space-y-1 max-w-[230px]">
                                <div className="flex items-center justify-between gap-1">
                                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-950 text-emerald-300 border border-emerald-500/60 animate-pulse">
                                    <Sparkles className="w-3 h-3 text-emerald-400" /> Đang Setup Profile
                                  </span>
                                  <span className="text-[10px] font-mono text-emerald-400 font-bold">{live.progress || 0}%</span>
                                </div>
                                <div className="text-[11px] text-emerald-100 font-medium truncate" title={live.message}>
                                  {live.message}
                                </div>
                                <div className="w-full bg-slate-800 rounded-full h-1.5 overflow-hidden">
                                  <div 
                                    className="bg-gradient-to-r from-teal-500 to-emerald-500 h-1.5 rounded-full transition-all duration-300" 
                                    style={{ width: `${Math.max(5, Math.min(100, live.progress || 0))}%` }}
                                  />
                                </div>
                              </div>
                            );
                          }

                          if (isWarmup) {
                            return (
                              <div className="space-y-1 max-w-[230px]">
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-blue-950 text-blue-300 border border-blue-500/60 animate-pulse">
                                  <Activity className="w-3 h-3 text-blue-400" /> Đang Warm-up
                                </span>
                                <div className="text-[11px] text-blue-200 truncate">{live.message}</div>
                              </div>
                            );
                          }

                          if (isManual) {
                            return (
                              <div className="space-y-1">
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-indigo-950 text-indigo-300 border border-indigo-700">
                                  <MonitorPlay className="w-3 h-3 text-emerald-400" /> Can thiệp thủ công
                                </span>
                                {activeSessionsDetails[String(acc.id)]?.real_ip && (
                                  <div className="text-[10px] font-mono text-emerald-400 flex items-center gap-1 font-semibold">
                                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                                    IP: {activeSessionsDetails[String(acc.id)].real_ip} ({activeSessionsDetails[String(acc.id)].country})
                                  </div>
                                )}
                              </div>
                            );
                          }

                          if (isErr) {
                            return (
                              <div className="space-y-0.5 max-w-[230px]">
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-bold bg-rose-950 text-rose-300 border border-rose-800">
                                  <AlertTriangle className="w-3 h-3 text-rose-400" /> Gặp lỗi
                                </span>
                                <div className="text-[10px] text-rose-300 truncate" title={live.message}>
                                  {live.message}
                                </div>
                              </div>
                            );
                          }

                          // Default IDLE
                          return (
                            <div className="space-y-0.5 max-w-[230px]">
                              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-slate-800/80 text-slate-400 border border-slate-700/50">
                                <CheckCircle2 className="w-2.5 h-2.5 text-slate-500" /> Rảnh rỗi
                              </span>
                              {live.last_action && (
                                <div className="text-[10px] text-slate-400 truncate" title={live.last_action}>
                                  {live.last_action}
                                </div>
                              )}
                            </div>
                          );
                        })()}
                      </td>
                      <td className="p-3 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <span 
                            className="inline-flex items-center gap-1 text-[11px] font-bold text-slate-200" 
                            title={`Followers: ${acc.followers_count || 0}`}
                          >
                            <Users className="w-3.5 h-3.5 text-sky-400" />
                            {acc.followers_count?.toLocaleString("vi-VN") || 0}
                          </span>
                          <span className="text-slate-600 font-light">|</span>
                          <span 
                            className="inline-flex items-center gap-1 text-[11px] font-bold text-pink-400" 
                            title={`Lượt thích (Tim): ${acc.total_likes || 0}`}
                          >
                            <Heart className="w-3.5 h-3.5 text-pink-500 fill-pink-500/20" />
                            {acc.total_likes?.toLocaleString("vi-VN") || 0}
                          </span>
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
                          {acc.status}
                        </div>
                      </td>
                      <td className="p-3 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          {/* Nút Lướt / Dừng FYP */}
                          {liveStatuses[String(acc.id)]?.state === "RUNNING_FYP" ? (
                            <button
                              onClick={() => handleStopFyp(acc.id)}
                              title="Dừng phiên lướt FYP cho tài khoản này"
                              className="px-2 py-1 rounded bg-rose-600 hover:bg-rose-500 text-white font-bold text-[11px] flex items-center gap-1 shadow-sm transition animate-pulse"
                            >
                              <Square className="w-3 h-3 fill-current" /> Dừng
                            </button>
                          ) : (
                            <button
                              onClick={() => handleOpenFypModal(acc.id)}
                              title="Chạy lướt feeds tự nhiên (FYP Engagement)"
                              className="p-1.5 rounded hover:bg-amber-950/60 text-slate-400 hover:text-amber-400 transition"
                            >
                              <Flame className="w-3.5 h-3.5" />
                            </button>
                          )}

                          {/* Nút Cập nhật Profile */}
                          <button
                            onClick={() => handleOpenSetupModal(acc)}
                            title="Cập nhật Profile (Avatar, Tên, Bio)"
                            className="p-1.5 rounded hover:bg-emerald-950/60 text-slate-400 hover:text-emerald-400 transition"
                          >
                            <UserCheck className="w-3.5 h-3.5" />
                          </button>

                          {/* Nút Kiểm tra Session */}
                          <button
                            onClick={() => handleVerifySession(acc.id)}
                            title="Kiểm tra Cookie & Session Alive"
                            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-emerald-400 transition"
                          >
                            <Key className="w-3.5 h-3.5" />
                          </button>

                          {/* Nút Đổi mật khẩu qua Quên mật khẩu */}
                          <button
                            onClick={() => handleOpenResetPwdModal([acc.id])}
                            disabled={Boolean(resetPwdStatus?.running)}
                            title="Đổi mật khẩu TikTok qua Quên mật khẩu (Forgot Password)"
                            className="p-1.5 rounded hover:bg-violet-950/60 text-slate-400 hover:text-violet-400 transition disabled:opacity-40"
                          >
                            <Lock className="w-3.5 h-3.5" />
                          </button>

                          {/* Nút Tự động Đăng nhập lại nếu bị EXPIRED */}
                          {acc.cookie_status === "EXPIRED" && (
                            <button
                              onClick={() => handleAutoReloginSingle(acc.id)}
                              disabled={isAutoRelogining}
                              title="Tự động điền Username/Password đăng nhập lại tài khoản này (kèm hỗ trợ kéo Captcha)"
                              className="p-1.5 rounded bg-rose-950/80 hover:bg-rose-900 text-rose-300 border border-rose-700/60 transition shadow-sm animate-pulse"
                            >
                              <KeyRound className={`w-3.5 h-3.5 text-rose-400 ${isAutoRelogining ? "animate-spin" : ""}`} />
                            </button>
                          )}

                          {/* Nút Kiểm tra Trạng thái chi tiết (Live / Expired / Captcha / NetError) */}
                          <button
                            onClick={() => handleCheckSingleStatus(acc.id)}
                            title="Quét trạng thái đăng nhập, Captcha hoặc lỗi mạng của tài khoản"
                            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-sky-400 transition"
                          >
                            <Activity className="w-3.5 h-3.5" />
                          </button>

                          {/* Nút Quét chỉ số kênh (Followers & Tim) */}
                          <button
                            onClick={() => handleScrapeStats(acc.id)}
                            title="Quét lại Followers, Lượt thích (Tim) từ TikTok"
                            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-sky-400 transition"
                          >
                            <BarChart3 className="w-3.5 h-3.5" />
                          </button>

                          {/* Nút Mở / Đóng Can thiệp */}
                          {isOpen ? (
                            <button
                              onClick={() => handleCloseManual(acc.id)}
                              title="Lưu cookie & Đóng cửa sổ này"
                              className="px-2 py-1 rounded bg-rose-950/80 hover:bg-rose-900 text-rose-300 border border-rose-700/60 text-[11px] font-medium flex items-center gap-1 transition"
                            >
                              <SquareX className="w-3 h-3" /> Đóng
                            </button>
                          ) : (
                            <button
                              onClick={() => handleManualTakeover(acc.id)}
                              title="Mở trình duyệt Can thiệp Thủ công"
                              className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-sky-400 transition"
                            >
                              <ExternalLink className="w-3.5 h-3.5" />
                            </button>
                          )}

                          {/* Nút Chi tiết & Cài đặt (Drawer) */}
                          <button
                            onClick={() => setDetailAccount(acc)}
                            title="Chi tiết Acc, gán Ngách, Warmup 3 ngày & xuất Handover Pack"
                            className="p-1.5 rounded hover:bg-pink-950/60 text-slate-400 hover:text-pink-400 transition"
                          >
                            <SlidersHorizontal className="w-3.5 h-3.5" />
                          </button>

                          <button
                            onClick={() => handleDelete(acc.id)}
                            title="Xóa tài khoản"
                            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-rose-400 transition"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              })()}
            </tbody>
          </table>
          </div>
        </div>

        {/* Account Detail Slide-Over Drawer (v2.0) */}
        <AccountDetailDrawer
          account={detailAccount}
          proxies={proxies}
          niches={niches}
          onClose={() => setDetailAccount(null)}
          onUpdated={loadData}
        />

        {/* BIG UPDATE: Action Execution Modal (Trực tiếp vs Chạy ngầm) */}
        <ActionExecutionModal
          isOpen={actionModalOpen}
          onClose={() => {
            if (!actionModalLoading) setActionModalOpen(false);
          }}
          title={actionModalData.title}
          actionType={actionModalData.actionType}
          targetCount={actionModalData.targetCount}
          targetAccountNames={actionModalData.targetAccountNames}
          activeWindowsCount={activeManualSessions.length}
          isLoading={actionModalLoading}
          onConfirm={actionModalData.onConfirm}
        />



        {/* Modal: Single Add */}
        {showAddModal && (
          <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
            <div className="bg-slate-900 border border-slate-800 rounded-xl max-w-lg w-full p-6 space-y-4 shadow-2xl">
              <h3 className="text-base font-semibold text-white flex items-center gap-2">
                <Plus className="w-4 h-4 text-pink-500" />
                {targetSingleSlot ? `Thêm Tài Khoản Mới vào Slot #${targetSingleSlot}` : "Thêm Từng Tài khoản & Nạp Cookie"}
              </h3>

              <form onSubmit={handleCreateAccount} className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-slate-300">Username (tùy chọn):</label>
                    <input
                      type="text"
                      value={username}
                      onChange={(e) => setUsername(e.target.value)}
                      placeholder="vd: channel_review_01"
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-slate-300">Tên lô (Batch):</label>
                    <input
                      type="text"
                      value={batchName}
                      onChange={(e) => setBatchName(e.target.value)}
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-slate-300">Trình duyệt giả lập:</label>
                    <select
                      value={browserEngine}
                      onChange={(e) => setBrowserEngine(e.target.value)}
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    >
                      <option value="PATCHRIGHT">Patchright (Chromium CDP Stealth)</option>
                      <option value="CAMOUFOX_CPP">Camoufox C++ (Patched Firefox)</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-xs font-medium text-slate-300">Gán Proxy VN:</label>
                    <select
                      value={proxyId ?? ""}
                      onChange={(e) => setProxyId(e.target.value ? Number(e.target.value) : undefined)}
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    >
                      <option value="">-- Chưa gán proxy --</option>
                      {proxies.map((p) => (
                        <option key={p.id} value={p.id}>
                          #{p.id} - {p.name} ({p.host}:{p.port})
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <label className="text-xs font-medium text-slate-300">
                    Cookie TikTok (JSON Array / EditThisCookie / Netscape / Header string):
                  </label>
                  <textarea
                    rows={5}
                    value={cookieRaw}
                    onChange={(e) => setCookieRaw(e.target.value)}
                    placeholder='Dán chuỗi cookie tại đây... vd: [{"name":"sessionid", "value":"..."}, {"name":"ttwid", "value":"..."}]'
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs font-mono text-white placeholder-slate-600 focus:outline-none focus:border-pink-500"
                  />
                  <p className="text-[11px] text-slate-500 mt-1">
                    * Cookie sẽ được mã hóa Fernet (AES-128-CBC + HMAC-SHA256) an toàn và tự động kiểm tra phiên sống.
                  </p>
                </div>

                <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
                  <button
                    type="button"
                    onClick={() => setShowAddModal(false)}
                    className="px-4 py-2 rounded-lg bg-slate-800 text-slate-300 hover:bg-slate-700 text-xs font-medium transition"
                  >
                    Hủy bỏ
                  </button>
                  <button
                    type="submit"
                    className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-semibold shadow-md shadow-pink-600/20 transition"
                  >
                    Lưu & Khởi tạo Profile
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}

        {/* Modal: Bulk Import */}
        {showBulkModal && (
          <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
            <div className="bg-slate-900 border border-slate-800 rounded-xl max-w-xl w-full p-6 space-y-4 shadow-2xl">
              <h3 className="text-base font-semibold text-white flex items-center gap-2">
                <FileText className="w-4 h-4 text-pink-500" />
                {targetBulkSlots.length > 0
                  ? `Nhập Tài Khoản vào Slot (${targetBulkSlots.map((s) => `#${s}`).join(", ")})`
                  : "Nhập Hàng Loạt Tài Khoản TikTok (Bulk Import)"}
              </h3>
              <p className="text-xs text-slate-400">
                Hỗ trợ định dạng chuẩn: <code className="text-pink-300 font-mono"># ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE</code>
              </p>

              <form onSubmit={handleBulkImportAccounts} className="space-y-4">
                <div className="grid grid-cols-3 gap-3">
                  <div>
                    <label className="text-xs font-medium text-slate-300">Tên lô (Batch Name):</label>
                    <input
                      type="text"
                      value={bulkBatchName}
                      onChange={(e) => setBulkBatchName(e.target.value)}
                      placeholder="vd: Lô_20_11"
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-slate-300">Nhân Antidetect:</label>
                    <select
                      value={bulkBrowserEngine}
                      onChange={(e) => setBulkBrowserEngine(e.target.value)}
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    >
                      <option value="PATCHRIGHT">Patchright Chromium</option>
                      <option value="CAMOUFOX_CPP">Camoufox C++ Firefox</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-xs font-medium text-slate-300">Phân bổ Proxy VN:</label>
                    <div className="mt-2 flex items-center gap-2">
                      <input
                        type="checkbox"
                        id="autoProxyCheck"
                        checked={bulkAutoProxy}
                        onChange={(e) => setBulkAutoProxy(e.target.checked)}
                        className="w-4 h-4 rounded border-slate-700 bg-slate-950 text-pink-500 focus:ring-0 cursor-pointer"
                      />
                      <label htmlFor="autoProxyCheck" className="text-xs text-slate-300 cursor-pointer select-none">
                        Tự động chia đều cho các Proxy VN Sống (Round-robin)
                      </label>
                    </div>
                  </div>
                </div>

                {!bulkAutoProxy && (
                  <div>
                    <label className="text-xs font-medium text-slate-300">Chọn 1 Proxy cố định cho cả lô:</label>
                    <select
                      value={bulkSpecificProxyId ?? ""}
                      onChange={(e) => setBulkSpecificProxyId(e.target.value ? Number(e.target.value) : undefined)}
                      className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-pink-500"
                    >
                      <option value="">-- Không dùng proxy --</option>
                      {proxies.map((p) => (
                        <option key={p.id} value={p.id}>
                          #{p.id} - {p.name} ({p.host}:{p.port})
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                <div>
                  <label className="text-xs font-medium text-slate-300">
                    Dán danh sách tài khoản (Mỗi dòng 1 acc):
                  </label>
                  <textarea
                    rows={8}
                    required
                    value={bulkText}
                    onChange={(e) => setBulkText(e.target.value)}
                    placeholder={`# ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE\n1|example_user_01|ExamplePass123!|user01@example.com|EmailPass123!|JBSWY3DPEHPK3PXP|00000000000000000000000000000000|msToken=...;sessionid=...`}
                    className="mt-1 w-full bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs font-mono text-white placeholder-slate-600 focus:outline-none focus:border-pink-500"
                  />
                  <div className="text-[11px] text-slate-400 mt-1 space-y-0.5">
                    <p>• Nhận diện chuẩn 8 cột phân tách bằng <code className="text-pink-400 font-mono">|</code>, tự động bỏ qua dòng tiêu đề.</p>
                    <p>• Tự động bóc tách và ưu tiên lưu <strong className="text-purple-300">Cookie SessionID</strong> cho từng nick.</p>
                    <p>• Hỗ trợ cả Cookie chuỗi HTTP Header lẫn Cookie JSON Array / Base64.</p>
                    <p>• Tự động gán dấu vân tay phần cứng chuyên sâu và phân bổ Proxy VN (Round-robin).</p>
                  </div>
                </div>

                <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
                  <button
                    type="button"
                    onClick={() => setShowBulkModal(false)}
                    className="px-4 py-2 rounded-lg bg-slate-800 text-slate-300 hover:bg-slate-700 text-xs font-medium transition"
                  >
                    Hủy bỏ
                  </button>
                  <button
                    type="submit"
                    className="px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-semibold shadow-md shadow-pink-600/20 transition"
                  >
                    Nhập và Khởi tạo Toàn bộ
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}
        {/* Modal: Ẩn Clip Riêng Tư Trực Tiếp */}
        {showHidePrivateModal && (
          <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
            <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full overflow-hidden shadow-2xl">
              <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <EyeOff className="w-4 h-4 text-amber-400" />
                  <h3 className="font-bold text-white text-sm">Ẩn Clip Riêng Tư (Chạy trực tiếp)</h3>
                </div>
                <button
                  onClick={() => setShowHidePrivateModal(false)}
                  className="p-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="p-4 space-y-4 text-xs">
                <div className="px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-300">
                  Phạm vi:{" "}
                  <b className="text-amber-300">
                    {selectedAccIds.length > 0
                      ? `${selectedAccIds.length} tài khoản đang chọn`
                      : `Toàn bộ ${activeAccounts.length} tài khoản đang hoạt động`}
                  </b>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Hệ thống sẽ tự mở TikTok Studio Content (nếu chưa có dữ liệu cache sẽ tự quét live), lọc và chuyển các clip khớp điều kiện sang <b>Chỉ mình tôi</b>.
                  </div>
                </div>

                <div className="space-y-2.5 bg-slate-950/60 border border-slate-800 rounded-xl p-3">
                  <label className="flex items-start gap-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={hideIncludeLowViews}
                      onChange={(e) => setHideIncludeLowViews(e.target.checked)}
                      className="mt-0.5 rounded border-slate-600 bg-slate-900 text-amber-500 focus:ring-amber-500"
                    />
                    <div>
                      <div className="font-semibold text-slate-200">Clip view thấp / 0 view</div>
                      <div className="text-slate-400 text-[11px]">
                        Chỉ ẩn nếu clip đang Public, view ≤ ngưỡng và đã đăng đủ số giờ tối thiểu.
                      </div>
                    </div>
                  </label>

                  {hideIncludeLowViews && (
                    <div className="grid grid-cols-2 gap-3 pl-6 pt-1">
                      <div>
                        <label className="block text-slate-400 text-[11px] mb-1">View tối đa (≤)</label>
                        <input
                          type="number"
                          min={0}
                          max={100000}
                          value={hideMaxViews}
                          onChange={(e) => setHideMaxViews(Number(e.target.value))}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white focus:outline-none"
                        />
                        <div className="flex items-center gap-1 mt-1.5">
                          {[50, 100, 200, 500].map((v) => (
                            <button
                              key={v}
                              type="button"
                              onClick={() => setHideMaxViews(v)}
                              className={`px-1.5 py-0.5 rounded text-[10px] border transition ${
                                hideMaxViews === v
                                  ? "bg-amber-600/25 border-amber-500 text-amber-300 font-semibold"
                                  : "bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200"
                              }`}
                            >
                              ≤{v}
                            </button>
                          ))}
                        </div>
                      </div>
                      <div>
                        <label className="block text-slate-400 text-[11px] mb-1">
                          Đã đăng ít nhất (giờ)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={8760}
                          value={hideMinAgeHours}
                          onChange={(e) => setHideMinAgeHours(Number(e.target.value))}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white focus:outline-none"
                        />
                        <div className="flex items-center gap-1 mt-1.5">
                          {[0, 12, 24].map((h) => (
                            <button
                              key={h}
                              type="button"
                              onClick={() => setHideMinAgeHours(h)}
                              className={`px-1.5 py-0.5 rounded text-[10px] border transition ${
                                hideMinAgeHours === h
                                  ? "bg-amber-600/25 border-amber-500 text-amber-300 font-semibold"
                                  : "bg-slate-900 border-slate-700 text-slate-400 hover:text-slate-200"
                              }`}
                            >
                              {h === 0 ? "0h (Mọi clip)" : `${h}h`}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}

                  <label className="flex items-start gap-2.5 cursor-pointer pt-1">
                    <input
                      type="checkbox"
                      checked={hideIncludeRestricted}
                      onChange={(e) => setHideIncludeRestricted(e.target.checked)}
                      className="mt-0.5 rounded border-slate-600 bg-slate-900 text-amber-500 focus:ring-amber-500"
                    />
                    <div>
                      <div className="font-semibold text-slate-200">
                        Clip bị cảnh báo Vi phạm / Không phải nguyên tác
                      </div>
                      <div className="text-slate-400 text-[11px]">
                        Tự động chuyển riêng tư các clip bị TikTok Studio gắn cờ hạn chế hiển thị.
                      </div>
                    </div>
                  </label>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold text-slate-300">
                    Chế độ hiển thị: <span className="text-emerald-400">Chạy trực tiếp (hiện cửa sổ trình duyệt)</span>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => setHideMonitor("primary")}
                      className={`px-3 py-2 rounded-lg text-xs font-semibold border transition ${
                        hideMonitor === "primary"
                          ? "bg-amber-600/20 border-amber-500 text-amber-300"
                          : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Màn hình chính
                    </button>
                    <button
                      type="button"
                      onClick={() => setHideMonitor("secondary")}
                      className={`px-3 py-2 rounded-lg text-xs font-semibold border transition ${
                        hideMonitor === "secondary"
                          ? "bg-amber-600/20 border-amber-500 text-amber-300"
                          : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Màn hình phụ
                    </button>
                  </div>
                </div>
              </div>

              <div className="p-4 border-t border-slate-800 flex items-center justify-end gap-2">
                <button
                  onClick={() => setShowHidePrivateModal(false)}
                  className="px-3.5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium rounded-lg transition"
                >
                  Hủy
                </button>
                <button
                  onClick={handleStartHidePrivate}
                  className="px-4 py-2 bg-amber-600 hover:bg-amber-500 text-white text-xs font-bold rounded-lg flex items-center gap-1.5 transition"
                >
                  <EyeOff className="w-3.5 h-3.5" />
                  <span>Bắt đầu Ẩn Riêng Tư</span>
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Modal: Đổi Mật Khẩu qua Quên Mật Khẩu */}
        {showResetPwdModal && (
          <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
            <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full overflow-hidden shadow-2xl">
              <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Lock className="w-4 h-4 text-violet-400" />
                  <h3 className="font-bold text-white text-sm">Đổi Mật Khẩu (Quên mật khẩu)</h3>
                </div>
                <button
                  onClick={() => setShowResetPwdModal(false)}
                  className="p-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="p-4 space-y-4 text-xs">
                <div className="px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-300">
                  Phạm vi:{" "}
                  <b className="text-violet-300">
                    {resetPwdTargetIds.length === 1
                      ? `Acc #${getSlotById(resetPwdTargetIds[0])}`
                      : `${resetPwdTargetIds.length} tài khoản (chạy tuần tự từng acc)`}
                  </b>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    Trình duyệt sẽ mở trực tiếp trang <b>Quên mật khẩu</b>. Nếu acc có Hotmail/Outlook trong DB, hệ thống tự điền Email & đọc OTP; nếu thiếu Email hoặc dính Captcha, bạn thao tác bổ sung ngay trên trình duyệt.
                  </div>
                </div>

                <div>
                  <label className="block text-slate-300 font-semibold mb-1">
                    Mật khẩu mới (tùy chọn)
                  </label>
                  <input
                    type="text"
                    value={resetPwdCustom}
                    onChange={(e) => setResetPwdCustom(e.target.value)}
                    placeholder="Bỏ trống để tự sinh mật khẩu mạnh ngẫu nhiên riêng từng acc..."
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white focus:outline-none focus:border-violet-500"
                  />
                  <p className="text-[11px] text-slate-500 mt-1">
                    Nếu nhập tay: 8–20 ký tự gồm chữ, số và ký tự đặc biệt (VD: <code>@ # $ ! % &amp; *</code>).
                  </p>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold text-slate-300">Màn hình hiển thị</div>
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => setResetPwdMonitor("primary")}
                      className={`px-3 py-2 rounded-lg text-xs font-semibold border transition ${
                        resetPwdMonitor === "primary"
                          ? "bg-violet-600/20 border-violet-500 text-violet-300"
                          : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Màn hình chính
                    </button>
                    <button
                      type="button"
                      onClick={() => setResetPwdMonitor("secondary")}
                      className={`px-3 py-2 rounded-lg text-xs font-semibold border transition ${
                        resetPwdMonitor === "secondary"
                          ? "bg-violet-600/20 border-violet-500 text-violet-300"
                          : "bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Màn hình phụ
                    </button>
                  </div>
                </div>

                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={resetPwdAutoRelogin}
                    onChange={(e) => setResetPwdAutoRelogin(e.target.checked)}
                    className="rounded border-slate-600 bg-slate-900 text-violet-500 focus:ring-violet-500"
                  />
                  <span>Tự động đăng nhập lại lấy Cookie LIVE sau khi đổi xong</span>
                </label>
              </div>

              <div className="p-4 border-t border-slate-800 flex items-center justify-end gap-2">
                <button
                  onClick={() => setShowResetPwdModal(false)}
                  className="px-3.5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium rounded-lg transition"
                >
                  Hủy
                </button>
                <button
                  onClick={handleStartResetPwd}
                  className="px-4 py-2 bg-violet-600 hover:bg-violet-500 text-white text-xs font-bold rounded-lg flex items-center gap-1.5 transition"
                >
                  <Lock className="w-3.5 h-3.5" />
                  <span>Bắt đầu Đổi Mật Khẩu</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
