"use client";

import { useEffect, useState, useRef } from "react";
import { Header } from "@/components/Header";
import { useToast } from "@/components/ToastContext";
import { ProxyRhythmWidget } from "@/components/ProxyRhythmWidget";
import {
  fetchProxies,
  fetchAccounts,
  API_BASE,
  apiFetch,
  liveCheckProxiesBatch,
  autoAssignProxiesToChannels,
  fetchExportRawProxies,
  checkSavedProxyTrust,
  checkIpTrust,
  checkAllProxiesTrust,
  updateProxy,
} from "@/lib/api";
import {
  Plus,
  Globe2,
  RefreshCw,
  Trash2,
  ShieldCheck,
  ShieldAlert,
  FileText,
  CheckCircle2,
  AlertCircle,
  Copy,
  Check,
  Play,
  Square,
  Sparkles,
  Rocket,
  Lock,
  Wifi,
  ExternalLink,
  Download,
  Zap,
  X,
  Pencil,
  Search,
} from "lucide-react";

interface LiveCheckItem {
  order: number;
  proxy: string;
  protocol: string;
  live: boolean;
  ip: string;
  country?: string;
  city?: string;
  isp?: string;
  asn?: string;
  latency_ms?: number | null;
  time?: number | null;
  tiktok_ok?: boolean;
  trust?: any;
  error?: string | null;
}

export default function ProxiesPage() {
  const toast = useToast();
  const [activeTab, setActiveTab] = useState<"checker" | "list">("checker");

  // System Proxies state (Tab 2)
  const [proxies, setProxies] = useState<any[]>([]);
  const [accounts, setAccounts] = useState<any[]>([]);
  const [showAddModal, setShowAddModal] = useState(false);
  const [showBulkModal, setShowBulkModal] = useState(false);
  const [checkingAll, setCheckingAll] = useState(false);
  const [checkingAllTrust, setCheckingAllTrust] = useState(false);
  const [checkingProxyId, setCheckingProxyId] = useState<number | null>(null);

  // Edit proxy modal & standalone IP Trust lookup (v2.0)
  const [editingProxy, setEditingProxy] = useState<any | null>(null);
  const [editName, setEditName] = useState("");
  const [editProtocol, setEditProtocol] = useState("HTTP");
  const [editHost, setEditHost] = useState("");
  const [editPort, setEditPort] = useState(8080);
  const [editUsername, setEditUsername] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [editType, setEditType] = useState("VN_STATIC_RESIDENTIAL");
  const [editRotateUrl, setEditRotateUrl] = useState("");
  const [editMaxAccounts, setEditMaxAccounts] = useState(2);
  const [savingEditProxy, setSavingEditProxy] = useState(false);

  const [lookupIp, setLookupIp] = useState("");
  const [lookingUpIp, setLookingUpIp] = useState(false);

  // Single form
  const [name, setName] = useState("");
  const [protocol, setProtocol] = useState("HTTP");
  const [host, setHost] = useState("");
  const [port, setPort] = useState(8080);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [proxyType, setProxyType] = useState("VN_STATIC_RESIDENTIAL");
  const [rotateUrl, setRotateUrl] = useState("");
  const [maxAccounts, setMaxAccounts] = useState(2);
  const [rawQuickPaste, setRawQuickPaste] = useState("");

  // Bulk form
  const [bulkText, setBulkText] = useState("");
  const [bulkProtocol, setBulkProtocol] = useState("HTTP");
  const [bulkType, setBulkType] = useState("VN_STATIC_RESIDENTIAL");
  const [bulkPrefix, setBulkPrefix] = useState("Proxy_VN");
  const [bulkAutoCheck, setBulkAutoCheck] = useState(true);

  // ==========================================
  // LIVE CHECKER STUDIO STATE (Tab 1 - proxycheck.vn)
  // ==========================================
  const [proxyInputText, setProxyInputText] = useState("");
  const [checkerProtocol, setCheckerProtocol] = useState<"HTTP" | "SOCKS5">("HTTP");
  const [checkTikTok, setCheckTikTok] = useState<boolean>(true);
  const [checkTrust, setCheckTrust] = useState<boolean>(true);
  const [concurrency, setConcurrency] = useState<number>(10);

  const [isChecking, setIsChecking] = useState<boolean>(false);
  const [checkResults, setCheckResults] = useState<LiveCheckItem[]>([]);
  const [totalProxies, setTotalProxies] = useState<number>(0);
  const [checkedCount, setCheckedCount] = useState<number>(0);
  const [liveCount, setLiveCount] = useState<number>(0);
  const [cleanCount, setCleanCount] = useState<number>(0);
  const [dieCount, setDieCount] = useState<number>(0);

  // Trust Detail Modal (IPQS + CleanIP + Scamalytics + APIVoid)
  const [trustModalData, setTrustModalData] = useState<{ title: string; proxyStr?: string; trust: any } | null>(null);
  const [loadingTrustId, setLoadingTrustId] = useState<number | null>(null);

  const [isAssigning, setIsAssigning] = useState<boolean>(false);
  const stopRequestedRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);
  const autoRunTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadData = async () => {
    const [prxs, accs] = await Promise.all([fetchProxies(), fetchAccounts()]);
    if (!mountedRef.current) return;
    setProxies(Array.isArray(prxs) ? prxs : []);
    setAccounts(Array.isArray(accs) ? accs : []);
  };

  useEffect(() => {
    mountedRef.current = true;
    loadData();
    return () => {
      mountedRef.current = false;
      stopRequestedRef.current = true;
      if (autoRunTimerRef.current) clearTimeout(autoRunTimerRef.current);
    };
  }, []);

  const handleLookupIpTrust = async (e: React.FormEvent) => {
    e.preventDefault();
    const ip = lookupIp.trim();
    if (!ip) {
      toast.warning("Vui lòng nhập địa chỉ IP cần kiểm tra độ sạch!");
      return;
    }
    setLookingUpIp(true);
    try {
      const res = await checkIpTrust(ip, true);
      if (res?.trust || res?.ip) {
        const trustObj = res.trust || res;
        setTrustModalData({
          title: `Tra cứu Độ Sạch & Trust — IP ${ip}`,
          proxyStr: ip,
          trust: trustObj,
        });
      }
    } catch (err: any) {
      toast.error(err?.message || `Lỗi tra cứu IP ${ip}`);
    } finally {
      setLookingUpIp(false);
    }
  };

  const openEditProxyModal = (p: any) => {
    setEditingProxy(p);
    setEditName(p.name || "");
    setEditProtocol((p.protocol || "HTTP").toUpperCase());
    setEditHost(p.host || "");
    setEditPort(Number(p.port) || 8080);
    setEditUsername(p.username || "");
    setEditPassword("");
    setEditType(p.proxy_type || "VN_STATIC_RESIDENTIAL");
    setEditRotateUrl(p.rotate_url || "");
    setEditMaxAccounts(Number(p.max_accounts) || 2);
  };

  const handleSaveEditProxy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingProxy) return;
    const parsedPort = Number(editPort);
    if (!Number.isInteger(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      toast.warning("Port phải là số nguyên từ 1 đến 65535.");
      return;
    }
    setSavingEditProxy(true);
    try {
      const payload: any = {
        name: editName.trim() || `Proxy_${editHost}`,
        protocol: editProtocol,
        host: editHost.trim(),
        port: parsedPort,
        username: editUsername.trim() || null,
        proxy_type: editType,
        rotate_url: editRotateUrl.trim() || null,
        max_accounts: Math.max(1, Math.min(20, Number(editMaxAccounts) || 2)),
      };
      if (editPassword.trim()) {
        payload.password = editPassword.trim();
      }
      await updateProxy(editingProxy.id, payload);
      toast.success(`Đã cập nhật Proxy #${editingProxy.id}`);
      setEditingProxy(null);
      await loadData();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi cập nhật Proxy");
    } finally {
      setSavingEditProxy(false);
    }
  };

  // --- HÀM CHUẨN HÓA VÀ LỌC TRÙNG ---
  const normalizeInput = (raw: string): string[] => {
    const lines = raw.split(/\r?\n/);
    const seen = new Set<string>();
    const cleaned: string[] = [];

    for (let line of lines) {
      let s = line.replace(/^\uFEFF/, "").trim();
      s = s.replace(/[\u200B-\u200D\u2060\uFEFF]/g, "").trim();
      s = s.replace(/^\s*[•●▪■►▶◆◇\-\*]+\s*/, "").trim();
      s = s.replace(/^\s*#?\d{1,7}\s*(?:[\.\)\|;,\-])\s+/, "").trim();
      // Giữ nguyên tiền tố socks4:// hoặc socks5:// để backend nhận diện đúng giao thức
      s = s.replace(/^(?:http|https):\/\//i, "").trim();

      if (s && !s.startsWith("#") && !seen.has(s)) {
        seen.add(s);
        cleaned.push(s);
      }
    }
    return cleaned;
  };

  // --- NẠP PROXY TỪ KHO HỆ THỐNG VÀO CHECKER ---
  const handleLoadFromVault = async (autoRun: boolean = false) => {
    try {
      const data = await fetchExportRawProxies();
      if (!data.raw_text || data.total === 0) {
        alert("Kho Proxy hiện tại chưa có proxy nào! Bạn có thể thêm proxy vào kho trước.");
        return;
      }
      setProxyInputText(data.raw_text);
      if (autoRun) {
        setActiveTab("checker");
        if (autoRunTimerRef.current) clearTimeout(autoRunTimerRef.current);
        autoRunTimerRef.current = setTimeout(() => {
          if (mountedRef.current) handleStartCheck(data.raw_text);
        }, 80);
      } else {
        alert(`📥 Đã nạp thành công ${data.total} proxy từ Kho vào khung kiểm tra! Bấm 'Bắt đầu check' để kiểm tra.`);
      }
    } catch (err: any) {
      alert(`Lỗi nạp proxy từ kho: ${err.message}`);
    }
  };

  // --- BẮT ĐẦU CHECK BATCH THEO LÔ (TƯƠNG TỰ PROXYCHECK.VN) ---
  const handleStartCheck = async (customText?: string) => {
    const textToUse = typeof customText === "string" ? customText : proxyInputText;
    const cleanList = normalizeInput(textToUse);
    if (cleanList.length === 0) {
      alert("Vui lòng dán danh sách proxy hợp lệ hoặc bấm 'Nạp từ Kho Proxy' để kiểm tra!");
      return;
    }

    // Cập nhật lại khung input đã lọc trùng
    setProxyInputText(cleanList.join("\n"));
    setTotalProxies(cleanList.length);
    setCheckedCount(0);
    setLiveCount(0);
    setCleanCount(0);
    setDieCount(0);

    // Tạo hàng chờ (Waiting Rows)
    const waitingItems: LiveCheckItem[] = cleanList.map((p, idx) => ({
      order: idx,
      proxy: p,
      protocol: checkerProtocol,
      live: false,
      ip: "",
      time: null,
      error: "ĐANG CHỜ KIỂM TRA...",
    }));
    setCheckResults(waitingItems);

    setIsChecking(true);
    stopRequestedRef.current = false;

    // Chia lô kiểm tra (Batch size = 10 cho HTTP, 6 cho SOCKS5)
    const batchSize = checkerProtocol === "SOCKS5" ? 6 : 10;
    const batches: string[][] = [];
    for (let i = 0; i < cleanList.length; i += batchSize) {
      batches.push(cleanList.slice(i, i + batchSize));
    }

    let runningLive = 0;
    let runningClean = 0;
    let runningDie = 0;
    let runningChecked = 0;

    for (let bIdx = 0; bIdx < batches.length; bIdx++) {
      if (stopRequestedRef.current) break;

      const currentBatch = batches[bIdx];
      const startOrder = bIdx * batchSize;

      try {
        const res = await liveCheckProxiesBatch({
          proxies: currentBatch,
          protocol: checkerProtocol,
          check_tiktok: checkTikTok,
          check_trust: checkTrust,
          concurrency: concurrency,
        });

        if (res.data && Array.isArray(res.data)) {
          res.data.forEach((item: any, subIdx: number) => {
            const actualOrder = startOrder + subIdx;
            const isLive = !!item.live;
            if (isLive) {
              runningLive++;
              if (item.trust?.is_clean) runningClean++;
            } else {
              runningDie++;
            }
            runningChecked++;

            setCheckResults((prev) =>
              prev.map((r, idx) =>
                idx === actualOrder
                  ? {
                      ...r,
                      ...item,
                      order: actualOrder,
                    }
                  : r
              )
            );
          });
        }
      } catch (err: any) {
        currentBatch.forEach((_, subIdx) => {
          const actualOrder = startOrder + subIdx;
          runningDie++;
          runningChecked++;
          setCheckResults((prev) =>
            prev.map((r, idx) =>
              idx === actualOrder
                ? {
                    ...r,
                    live: false,
                    error: err.message || "Lỗi mạng",
                  }
                : r
            )
          );
        });
      }

      setCheckedCount(runningChecked);
      setLiveCount(runningLive);
      setCleanCount(runningClean);
      setDieCount(runningDie);
    }

    setIsChecking(false);
  };

  const handleStopCheck = () => {
    stopRequestedRef.current = true;
    setIsChecking(false);
  };

  const handleClearResults = () => {
    setCheckResults([]);
    setTotalProxies(0);
    setCheckedCount(0);
    setLiveCount(0);
    setCleanCount(0);
    setDieCount(0);
    stopRequestedRef.current = true;
    setIsChecking(false);
  };

  // --- COPY VÀ THAO TÁC NHANH ---
  const copyToClipboard = (text: string, title: string) => {
    if (!text.trim()) {
      alert(`Không có danh sách ${title} để sao chép!`);
      return;
    }
    navigator.clipboard.writeText(text);
    alert(`📋 Đã sao chép danh sách ${title} vào bộ nhớ tạm!`);
  };

  const handleCopyLive = () => {
    const list = checkResults.filter((r) => r.live).map((r) => r.proxy).join("\n");
    copyToClipboard(list, "Proxy Hoạt Động (Live)");
  };

  const handleCopyClean = () => {
    const list = checkResults.filter((r) => r.live && r.trust?.is_clean).map((r) => r.proxy).join("\n");
    copyToClipboard(list, "Proxy SẠCH (Score ≤ 25)");
  };

  const handleCopyDie = () => {
    const list = checkResults
      .filter((r) => !r.live && r.error !== "ĐANG CHỜ KIỂM TRA...")
      .map((r) => r.proxy)
      .join("\n");
    copyToClipboard(list, "Proxy Không Hoạt Động (Die)");
  };

  const handleCopyAll = () => {
    const list = checkResults.map((r) => r.proxy).join("\n");
    copyToClipboard(list, "Toàn Bộ Proxy");
  };

  const handleKeepLiveOnly = () => {
    const liveList = checkResults.filter((r) => r.live).map((r) => r.proxy);
    if (liveList.length === 0) {
      alert("Chưa có proxy nào hoạt động để giữ lại!");
      return;
    }
    setProxyInputText(liveList.join("\n"));
    alert(`✅ Đã cập nhật khung nhập, chỉ giữ lại ${liveList.length} proxy hoạt động!`);
  };

  const handleKeepCleanOnly = () => {
    const cleanList = checkResults.filter((r) => r.live && r.trust?.is_clean).map((r) => r.proxy);
    if (cleanList.length === 0) {
      alert("Chưa có proxy SẠCH (Fraud Score ≤ 25) nào để giữ lại!");
      return;
    }
    setProxyInputText(cleanList.join("\n"));
    alert(`🛡️ Đã lọc và chỉ giữ lại ${cleanList.length} Proxy SẠCH (Score ≤ 25) trong khung nhập!`);
  };

  // --- CHECK ĐỘ SẠCH CHO 1 PROXY ĐÃ LƯU TRONG KHO ---
  const handleCheckTrustForSavedProxy = async (proxyObj: any) => {
    setLoadingTrustId(proxyObj.id);
    try {
      const res = await checkSavedProxyTrust(proxyObj.id, false);
      if (res.trust) {
        setTrustModalData({
          title: `Báo cáo Độ Sạch & Trust — Proxy #${proxyObj.id} (${proxyObj.name})`,
          proxyStr: `${proxyObj.host}:${proxyObj.port}`,
          trust: res.trust,
        });
      }
      await loadData();
    } catch (e: any) {
      alert(`❌ Lỗi check độ sạch Proxy #${proxyObj.id}: ${e.message}`);
    } finally {
      setLoadingTrustId(null);
    }
  };

  // --- GÁN TỰ ĐỘNG CHO 10 KÊNH TIKTOK ---
  const handleAutoAssignToChannels = async (onlyClean: boolean = false) => {
    const targetList = onlyClean
      ? checkResults.filter((r) => r.live && r.trust?.is_clean).map((r) => r.proxy)
      : checkResults.filter((r) => r.live).map((r) => r.proxy);
    if (targetList.length === 0) {
      alert(onlyClean ? "Chưa có Proxy SẠCH (Score ≤ 25) nào để gán!" : "Chưa có proxy hoạt động (Live) nào để gán!");
      return;
    }

    if (!confirm(
      `Xác nhận LƯU & GÁN TỰ ĐỘNG ${targetList.length} ${onlyClean ? "Proxy SẠCH (Score ≤ 25)" : "Proxy Live"} cho các kênh TikTok?\n` +
      `• Hệ thống sẽ phân bổ 1:1 cho Kênh #1, Kênh #2, ... theo thứ tự.`
    )) {
      return;
    }

    setIsAssigning(true);
    try {
      const res = await autoAssignProxiesToChannels({
        live_proxies: targetList,
        protocol: checkerProtocol,
        proxy_type: "VN_STATIC_RESIDENTIAL",
      });

      let detailMsg = `✅ ĐÃ GÁN THÀNH CÔNG CHO ${res.assigned_count} KÊNH TIKTOK!\n`;
      if (res.assignments) {
        res.assignments.forEach((a: any) => {
          detailMsg += `\n• Kênh #${a.account_id} (@${a.username}) -> Proxy: ${a.proxy}`;
        });
      }
      alert(detailMsg);
      await loadData();
    } catch (e: any) {
      alert(`❌ Lỗi: ${e.message}`);
    } finally {
      setIsAssigning(false);
    }
  };

  // ==========================================
  // TAB 2 EXISTING HANDLERS
  // ==========================================
  const resetAddForm = () => {
    setName("");
    setProtocol("HTTP");
    setHost("");
    setPort(8080);
    setUsername("");
    setPassword("");
    setProxyType("VN_STATIC_RESIDENTIAL");
    setRotateUrl("");
    setMaxAccounts(2);
    setRawQuickPaste("");
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedPort = Number(port);
    if (!Number.isInteger(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      toast.warning("Port phải là số nguyên từ 1 đến 65535.");
      return;
    }
    try {
      const res = await apiFetch(`${API_BASE}/proxies`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim() || `Proxy_${host.trim()}`,
          protocol,
          host: host.trim(),
          port: parsedPort,
          username: username.trim() || undefined,
          password: password.trim() || undefined,
          proxy_type: proxyType,
          rotate_url: rotateUrl.trim() || undefined,
          max_accounts: Math.max(1, Math.min(20, Number(maxAccounts) || 2)),
          country_code: "VN",
        }),
      });
      if (res.ok) {
        setShowAddModal(false);
        resetAddForm();
        toast.success("Đã thêm Proxy mới!");
        loadData();
      } else {
        const errData = await res.json().catch(() => ({}));
        toast.error(errData?.detail || "Thêm proxy thất bại!");
      }
    } catch {
      toast.error("Lỗi kết nối tới Backend!");
    }
  };

  const handleBulkImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bulkText.trim()) {
      alert("Vui lòng dán danh sách proxy!");
      return;
    }

    try {
      const res = await apiFetch(`${API_BASE}/proxies/bulk-import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_text: bulkText,
          default_protocol: bulkProtocol,
          proxy_type: bulkType,
          name_prefix: bulkPrefix.trim() || "Proxy_VN",
          auto_check: bulkAutoCheck,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        alert(`Nhập thành công!\n- Tổng phân tích: ${data.total_parsed} dòng\n- Đã thêm mới: ${data.imported_count} proxy.`);
        setShowBulkModal(false);
        setBulkText("");
        loadData();
      } else {
        alert(data.detail || "Nhập hàng loạt thất bại!");
      }
    } catch {
      alert("Lỗi kết nối tới Backend!");
    }
  };

  const handleCheckOne = async (id: number) => {
    setCheckingProxyId(id);
    try {
      const res = await apiFetch(`${API_BASE}/proxies/${id}/check`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
      alert(`Kết quả kiểm tra Proxy #${id}:\n- Trạng thái: ${data.message}\n- IP công khai: ${data.public_ip || "Không lấy được"}\n- Quốc gia: ${data.country_code || "N/A"}\n- Độ trễ: ${data.latency_ms != null ? data.latency_ms + "ms" : "N/A"}`);
      loadData();
    } catch (e: any) {
      alert(e?.message || "Lỗi khi kiểm tra proxy!");
    } finally {
      setCheckingProxyId(null);
    }
  };

  const handleCheckAll = async () => {
    setCheckingAll(true);
    try {
      const res = await apiFetch(`${API_BASE}/proxies/check-all`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
      alert(`Đã kiểm tra song song xong ${data.total || proxies.length} proxy:\n- Sống: ${data.alive_count || 0}\n- Chết: ${data.dead_count || 0}`);
      await loadData();
    } catch (e: any) {
      alert(e?.message || "Lỗi kiểm tra toàn bộ proxy!");
    } finally {
      setCheckingAll(false);
    }
  };

  const handleCheckAllTrust = async () => {
    setCheckingAllTrust(true);
    try {
      const data = await checkAllProxiesTrust(true);
      toast.success(
        `Đã quét sạch ${data.total || 0} Proxy: ${data.clean_count || 0} SẠCH | ${data.risky_count || 0} Rủi ro | ${data.spam_count || 0} SPAM`
      );
      await loadData();
    } catch (e: any) {
      toast.error(e?.message || "Lỗi quét độ sạch kho Proxy!");
    } finally {
      setCheckingAllTrust(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!confirm(`Xóa proxy #${id}?`)) return;
    try {
      const res = await apiFetch(`${API_BASE}/proxies/${id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      loadData();
    } catch (e: any) {
      alert(e?.message || `Không thể xóa proxy #${id}`);
    }
  };

  const accountsByProxyId = accounts.reduce((accMap: Record<number, any[]>, a: any) => {
    if (a?.proxy_id) {
      if (!accMap[a.proxy_id]) accMap[a.proxy_id] = [];
      accMap[a.proxy_id].push(a);
    }
    return accMap;
  }, {});

  return (
    <div className="flex-1 flex flex-col">
      <Header
        title="Quản lý Proxy Việt Nam & Live Checker Studio"
        description="Kiểm tra trực tiếp độ sống, IP thật, Nhà mạng (Viettel/FPT/VNPT) và kết nối TikTok Studio"
        onRefresh={loadData}
      />

      <div className="p-6 space-y-6">
        {/* Navigation Sub-Tabs */}
        <div className="flex items-center gap-2 border-b border-slate-800 pb-3">
          <button
            onClick={() => setActiveTab("checker")}
            className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition ${
              activeTab === "checker"
                ? "bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 text-white shadow-lg shadow-pink-600/20"
                : "bg-slate-900 border border-slate-800 text-slate-400 hover:text-slate-200"
            }`}
          >
            <Sparkles className="w-4 h-4 text-amber-300" />
            <span>Kiểm tra Proxy Trực tiếp (Live Checker Engine)</span>
            <span className="text-[10px] bg-black/30 px-2 py-0.5 rounded-full font-mono">
              proxycheck.vn
            </span>
          </button>

          <button
            onClick={() => setActiveTab("list")}
            className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition ${
              activeTab === "list"
                ? "bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 text-white shadow-lg shadow-pink-600/20"
                : "bg-slate-900 border border-slate-800 text-slate-400 hover:text-slate-200"
            }`}
          >
            <Globe2 className="w-4 h-4 text-pink-400" />
            <span>Kho Proxy Hệ Thống & Kênh Gán</span>
            <span className="text-[10px] bg-slate-800 px-2 py-0.5 rounded-full font-mono text-slate-300">
              {proxies.length}
            </span>
          </button>
        </div>

        {/* ============================================================== */}
        {/* TAB 1: LIVE CHECKER STUDIO (Kế thừa & nâng cấp từ proxycheck.vn) */}
        {/* ============================================================== */}
        {activeTab === "checker" && (
          <div className="space-y-6 animate-in fade-in">
            {/* Input & Controls Card */}
            <div className="bg-slate-900 border border-slate-800 p-5 rounded-2xl shadow-xl space-y-4">
              <div>
                <label className="text-xs font-semibold text-slate-300 flex items-center justify-between mb-2">
                  <span className="flex items-center gap-1.5">
                    <FileText className="w-4 h-4 text-pink-400" />
                    Dán danh sách Proxy (Mỗi dòng 1 proxy):
                  </span>
                  <span className="text-[11px] text-slate-500 font-mono">
                    Hỗ trợ: ip:port | ip:port:user:pass | user:pass@ip:port
                  </span>
                </label>
                <textarea
                  value={proxyInputText}
                  onChange={(e) => setProxyInputText(e.target.value)}
                  placeholder={`Mỗi dòng 1 proxy:
103.1.2.3:8080
103.1.2.3:8080:username:password
username:password@103.1.2.3:8080
proxy.domain.vn:9222:user:pass`}
                  rows={6}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3.5 text-xs text-slate-200 font-mono focus:outline-none focus:border-pink-500 resize-y"
                />
              </div>

              {/* Toolbar Controls */}
              <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-slate-800/60">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex items-center gap-1.5 bg-slate-950 px-2.5 py-1.5 rounded-lg border border-slate-800 text-xs">
                    <span className="text-slate-400">Loại:</span>
                    <select
                      value={checkerProtocol}
                      onChange={(e) => setCheckerProtocol(e.target.value as any)}
                      className="bg-transparent text-white font-bold font-mono focus:outline-none cursor-pointer"
                    >
                      <option value="HTTP" className="bg-slate-900">HTTP</option>
                      <option value="SOCKS5" className="bg-slate-900">SOCKS5</option>
                    </select>
                  </div>

                  <label className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={checkTikTok}
                      onChange={(e) => setCheckTikTok(e.target.checked)}
                      className="rounded border-slate-700 text-pink-600 focus:ring-0"
                    />
                    <span className="font-medium">Kiểm tra TikTok</span>
                  </label>

                  <label className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-950 border border-emerald-800/60 text-xs text-emerald-300 cursor-pointer" title="Kế thừa IPQualityScore + CleanIP + Scamalytics + APIVoid (12 Blacklists)">
                    <input
                      type="checkbox"
                      checked={checkTrust}
                      onChange={(e) => setCheckTrust(e.target.checked)}
                      className="rounded border-slate-700 text-emerald-500 focus:ring-0"
                    />
                    <span className="font-bold">🛡️ Check Độ Sạch & Trust</span>
                  </label>

                  <button
                    onClick={() => handleStartCheck()}
                    disabled={isChecking}
                    className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition disabled:opacity-50"
                  >
                    <Play className="w-3.5 h-3.5 fill-current" />
                    <span>Bắt đầu check</span>
                  </button>

                  <button
                    onClick={() => handleLoadFromVault(true)}
                    disabled={isChecking}
                    className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 text-white font-bold text-xs shadow-md shadow-purple-600/20 transition disabled:opacity-50"
                    title="Nạp toàn bộ proxy từ kho và tự động kiểm tra luôn"
                  >
                    <Zap className="w-3.5 h-3.5 fill-current text-amber-300" />
                    <span>⚡ Kiểm tra Kho Proxy ({proxies.length})</span>
                  </button>

                  <button
                    onClick={() => handleLoadFromVault(false)}
                    disabled={isChecking}
                    className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-sky-400 border border-slate-700/60 font-medium text-xs transition disabled:opacity-50"
                    title="Điền danh sách proxy từ kho vào khung mà chưa chạy check ngay"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>Nạp từ Kho ({proxies.length})</span>
                  </button>

                  <button
                    onClick={handleStopCheck}
                    disabled={!isChecking}
                    className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-amber-600/80 hover:bg-amber-500 text-white font-bold text-xs transition disabled:opacity-40"
                  >
                    <Square className="w-3.5 h-3.5 fill-current" />
                    <span>Dừng</span>
                  </button>

                  <button
                    onClick={handleClearResults}
                    className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-rose-900/60 text-slate-300 hover:text-rose-300 text-xs transition"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>Xóa kết quả</span>
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={handleCopyClean}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-emerald-950/60 hover:bg-emerald-900/70 text-emerald-300 border border-emerald-700/40 text-xs font-bold transition"
                  >
                    <ShieldCheck className="w-3.5 h-3.5" />
                    <span>Copy SẠCH ({cleanCount})</span>
                  </button>

                  <button
                    onClick={handleKeepCleanOnly}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-emerald-950/60 hover:bg-emerald-900/70 text-emerald-300 border border-emerald-700/40 text-xs font-bold transition"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>Chỉ giữ SẠCH</span>
                  </button>

                  <button
                    onClick={handleCopyLive}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-emerald-400 text-xs font-medium transition"
                  >
                    <Copy className="w-3 h-3" />
                    <span>Copy Live ({liveCount})</span>
                  </button>

                  <button
                    onClick={handleCopyDie}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-rose-400 text-xs font-medium transition"
                  >
                    <Copy className="w-3 h-3" />
                    <span>Copy Die ({dieCount})</span>
                  </button>

                  <button
                    onClick={handleKeepLiveOnly}
                    className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-sky-400 text-xs font-medium transition"
                  >
                    <Check className="w-3.5 h-3.5" />
                    <span>Giữ lại Live</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Live Stats Row */}
            <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
              <div className="bg-slate-900 border border-slate-800 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-slate-400 font-medium uppercase font-mono">Tổng số</div>
                <div className="text-2xl font-bold text-white mt-0.5">{totalProxies}</div>
              </div>

              <div className="bg-slate-900 border border-slate-800 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-slate-400 font-medium uppercase font-mono">Đã check</div>
                <div className="text-2xl font-bold text-sky-400 mt-0.5">
                  {checkedCount} / {totalProxies}
                </div>
              </div>

              <div className="bg-slate-900 border border-slate-800 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-emerald-400 font-medium uppercase font-mono">Hoạt động (Live)</div>
                <div className="text-2xl font-bold text-emerald-400 mt-0.5">{liveCount}</div>
              </div>

              <div className="bg-slate-900 border border-emerald-500/30 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-emerald-300 font-bold uppercase font-mono">🛡️ SẠCH (≤ 25đ)</div>
                <div className="text-2xl font-bold text-emerald-300 mt-0.5">{cleanCount}</div>
              </div>

              <div className="bg-slate-900 border border-slate-800 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-rose-400 font-medium uppercase font-mono">Không hoạt động (Die)</div>
                <div className="text-2xl font-bold text-rose-400 mt-0.5">{dieCount}</div>
              </div>

              <div className="bg-slate-900 border border-slate-800 p-3.5 rounded-xl text-center">
                <div className="text-[11px] text-amber-400 font-medium uppercase font-mono">Tỷ lệ sống</div>
                <div className="text-2xl font-bold text-amber-400 mt-0.5">
                  {totalProxies > 0 ? Math.round((liveCount / totalProxies) * 100) : 0}%
                </div>
              </div>
            </div>

            {/* Quick 1-Click Action: AUTO ASSIGN TO 10 CHANNELS */}
            {liveCount > 0 && (
              <div className="p-4 rounded-xl border border-pink-500/40 bg-gradient-to-r from-pink-500/20 via-purple-500/15 to-indigo-500/20 flex flex-wrap items-center justify-between gap-4 shadow-lg shadow-pink-500/10">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-pink-600 text-white flex items-center justify-center shrink-0 shadow-md">
                    <Rocket className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-white flex items-center gap-2">
                      Sẵn sàng gán {cleanCount > 0 ? `${cleanCount} Proxy SẠCH / ` : ""}{liveCount} Proxy Live cho 10 Kênh TikTok!
                      <span className="text-[10px] bg-emerald-500/20 text-emerald-300 px-2 py-0.5 rounded-full border border-emerald-500/30">
                        1:1 Độc lập
                      </span>
                    </h3>
                    <p className="text-xs text-slate-300 mt-0.5">
                      Khuyên dùng nút gán Proxy SẠCH (Fraud Score ≤ 25) để tránh dính IP bẩn gây 0 view cho kênh.
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {cleanCount > 0 && (
                    <button
                      onClick={() => handleAutoAssignToChannels(true)}
                      disabled={isAssigning}
                      className="px-5 py-2.5 bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white font-bold text-xs rounded-xl shadow-lg shadow-emerald-600/30 flex items-center gap-2 transition disabled:opacity-50"
                    >
                      <ShieldCheck className="w-4 h-4" />
                      <span>{isAssigning ? "ĐANG GÁN..." : `🛡️ GÁN ${cleanCount} PROXY SẠCH CHO KÊNH`}</span>
                    </button>
                  )}
                  <button
                    onClick={() => handleAutoAssignToChannels(false)}
                    disabled={isAssigning}
                    className="px-5 py-2.5 bg-gradient-to-r from-pink-600 via-rose-600 to-amber-600 hover:from-pink-500 hover:to-amber-500 text-white font-bold text-xs rounded-xl shadow-lg shadow-pink-600/30 flex items-center gap-2 transition disabled:opacity-50"
                  >
                    <Rocket className="w-4 h-4" />
                    <span>{isAssigning ? "ĐANG GÁN..." : `🚀 GÁN TẤT CẢ LIVE (${liveCount})`}</span>
                  </button>
                </div>
              </div>
            )}

            {/* Realtime Results Table */}
            <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-sm">
              <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                <h3 className="text-xs font-semibold text-white flex items-center gap-2">
                  <Wifi className="w-4 h-4 text-emerald-400" />
                  Kết quả Kiểm tra Chi tiết ({checkResults.length})
                </h3>
                {isChecking && (
                  <span className="flex items-center gap-1.5 text-xs text-pink-400">
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    Đang gửi gói tin kiểm tra...
                  </span>
                )}
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950/60 text-slate-400 uppercase font-mono border-b border-slate-800">
                    <tr>
                      <th className="p-3 w-12 text-center">STT</th>
                      <th className="p-3">Proxy (Địa chỉ)</th>
                      <th className="p-3">Loại</th>
                      <th className="p-3">Trạng thái</th>
                      <th className="p-3">IP Thực tế</th>
                      <th className="p-3">Nhà mạng (ISP) & Vị trí</th>
                      <th className="p-3">Độ Sạch & Trust (0-100)</th>
                      <th className="p-3">Phản hồi</th>
                      <th className="p-3">TikTok Studio</th>
                      <th className="p-3">Ghi chú / Lỗi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-sans">
                    {checkResults.length === 0 ? (
                      <tr>
                        <td colSpan={10} className="p-8 text-center text-slate-500">
                          Chưa có kết quả. Dán danh sách proxy vào khung bên trên và bấm "Bắt đầu check"!
                        </td>
                      </tr>
                    ) : (
                      checkResults.map((item, idx) => {
                        const isWaiting = item.error === "ĐANG CHỜ KIỂM TRA...";

                        return (
                          <tr
                            key={idx}
                            className={`hover:bg-slate-800/40 transition ${
                              item.live ? "bg-emerald-950/5" : ""
                            }`}
                          >
                            <td className="p-3 text-center font-mono text-slate-500">
                              {idx + 1}
                            </td>
                            <td className="p-3 font-mono font-medium text-slate-200">
                              {item.proxy}
                            </td>
                            <td className="p-3 font-mono text-slate-400">
                              {item.protocol || checkerProtocol}
                            </td>
                            <td className="p-3">
                              {isWaiting ? (
                                <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-slate-800 text-slate-400 animate-pulse">
                                  ĐANG CHỜ
                                </span>
                              ) : item.live ? (
                                <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                                  HOẠT ĐỘNG
                                </span>
                              ) : (
                                <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-rose-500/10 text-rose-400 border border-rose-500/20">
                                  KHÔNG HOẠT ĐỘNG
                                </span>
                              )}
                            </td>
                            <td className="p-3 font-mono text-slate-300">
                              {item.ip || "-"}
                            </td>
                            <td className="p-3">
                              {item.isp ? (
                                <div>
                                  <div className="font-semibold text-white">
                                    {item.isp}
                                  </div>
                                  <div className="text-[11px] text-slate-400">
                                    {item.city ? `${item.city}, ` : ""}{item.country || "VN"}
                                    {item.asn ? ` (${item.asn})` : ""}
                                  </div>
                                </div>
                              ) : (
                                <span className="text-slate-500">-</span>
                              )}
                            </td>
                            <td className="p-3">
                              {item.trust ? (
                                <button
                                  onClick={() =>
                                    setTrustModalData({
                                      title: `Báo cáo Độ Sạch & Trust — ${item.ip}`,
                                      proxyStr: item.proxy,
                                      trust: item.trust,
                                    })
                                  }
                                  className="text-left group"
                                  title="Bấm để xem chi tiết báo cáo Scamalytics, ProxyCheck.io, IP-API & 12 DNSBL Blacklists"
                                >
                                  <div className="flex items-center gap-1.5">
                                    <span
                                      className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${
                                        item.trust.grade === "CLEAN"
                                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                                          : item.trust.grade === "MEDIUM"
                                          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                                          : item.trust.grade === "RISKY"
                                          ? "bg-orange-500/15 text-orange-300 border-orange-500/30"
                                          : "bg-rose-500/15 text-rose-300 border-rose-500/30"
                                      }`}
                                    >
                                      {item.trust.grade_label} ({item.trust.fraud_score}/100)
                                    </span>
                                  </div>
                                  <div className="text-[10px] text-slate-400 mt-0.5 group-hover:text-pink-300 transition">
                                    {item.trust.ip_type} • BL: {item.trust.blacklists?.listed_count ?? 0}/{item.trust.blacklists?.checked ?? 12} • <span className="underline">Chi tiết</span>
                                  </div>
                                </button>
                              ) : (
                                <span className="text-slate-500">-</span>
                              )}
                            </td>
                            <td className="p-3 font-mono text-slate-300">
                              {item.time !== null && item.time !== undefined
                                ? `${item.time}s`
                                : "-"}
                            </td>
                            <td className="p-3">
                              {isWaiting ? (
                                <span className="text-slate-500">-</span>
                              ) : item.tiktok_ok === true ? (
                                <span className="text-emerald-400 font-bold flex items-center gap-1">
                                  <CheckCircle2 className="w-3.5 h-3.5" /> OK (200)
                                </span>
                              ) : item.tiktok_ok === false && item.live ? (
                                <span className="text-amber-400 font-medium">Bị chặn / 403</span>
                              ) : item.live ? (
                                <span className="text-slate-500">Bỏ qua</span>
                              ) : (
                                <span className="text-slate-500">-</span>
                              )}
                            </td>
                            <td className="p-3 text-[11px] text-rose-400 max-w-[200px] truncate" title={item.error || ""}>
                              {item.live ? "" : item.error || ""}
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
        )}

        {/* ============================================================== */}
        {/* TAB 2: QUẢN LÝ PROXY HỆ THỐNG HIỆN CÓ                           */}
        {/* ============================================================== */}
        {activeTab === "list" && (
          <div className="space-y-6 animate-in fade-in">
            {/* Realtime Proxy Rhythm Widget */}
            <ProxyRhythmWidget />

            {/* Action bar + Standalone IP Trust Lookup */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  onClick={() => setShowBulkModal(true)}
                  className="flex items-center gap-2 px-4 py-2 rounded-lg bg-pink-600 hover:bg-pink-500 text-white text-xs font-semibold shadow-md shadow-pink-600/20 transition"
                >
                  <FileText className="w-4 h-4" /> Thêm Proxy VN Hàng Loạt
                </button>
                <button
                  onClick={() => setShowAddModal(true)}
                  className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition border border-slate-700/60"
                >
                  <Plus className="w-4 h-4 text-pink-400" /> Thêm Từng Proxy
                </button>
                <button
                  onClick={handleCheckAll}
                  disabled={checkingAll}
                  className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium transition"
                >
                  <RefreshCw className={`w-3.5 h-3.5 text-sky-400 ${checkingAll ? "animate-spin" : ""}`} />
                  Kiểm tra tất cả Proxy VN
                </button>
                <button
                  onClick={handleCheckAllTrust}
                  disabled={checkingAllTrust}
                  className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-emerald-900/70 hover:bg-emerald-800 text-emerald-200 border border-emerald-700/60 text-xs font-bold transition disabled:opacity-50"
                  title="Quét Fraud Score, Datacenter & 12 DNSBL Blacklists cho toàn bộ kho Proxy"
                >
                  <ShieldCheck className={`w-3.5 h-3.5 text-emerald-400 ${checkingAllTrust ? "animate-spin" : ""}`} />
                  {checkingAllTrust ? "Đang soi sạch..." : "Quét Sạch (Trust) Tất Cả"}
                </button>
                <button
                  onClick={() => handleLoadFromVault(true)}
                  className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 text-white text-xs font-bold transition shadow-md shadow-purple-600/20"
                >
                  <Zap className="w-3.5 h-3.5 text-amber-300" />
                  Kiểm tra Kho bằng Live Checker ({proxies.length})
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <form onSubmit={handleLookupIpTrust} className="flex items-center gap-1.5">
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={lookupIp}
                      onChange={(e) => setLookupIp(e.target.value)}
                      placeholder="Tra cứu nhanh IP (vd 113.161...)"
                      className="pl-8 pr-3 py-1.5 w-52 rounded-lg bg-slate-900 border border-slate-700 text-xs font-mono text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={lookingUpIp}
                    className="px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-600 disabled:opacity-50 text-white text-xs font-semibold transition"
                  >
                    {lookingUpIp ? "Đang soi..." : "Soi IP Trust"}
                  </button>
                </form>
                <span className="text-xs text-slate-400 font-mono">
                  {proxies.filter((p) => p.status === "ALIVE").length} / {proxies.length} Proxy VN Sống
                </span>
              </div>
            </div>

            {/* Proxies Table */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
              <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-950/60 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="p-3">ID</th>
                    <th className="p-3">Tên gợi nhớ</th>
                    <th className="p-3">Giao thức & Địa chỉ</th>
                    <th className="p-3">Tài khoản xác thực</th>
                    <th className="p-3">Loại Proxy &amp; Kênh gán</th>
                    <th className="p-3">Vùng địa lý</th>
                    <th className="p-3">IP Thực tế</th>
                    <th className="p-3">Độ Sạch & Loại IP</th>
                    <th className="p-3">Ping (ms)</th>
                    <th className="p-3">Trạng thái</th>
                    <th className="p-3 text-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-slate-300">
                  {proxies.length === 0 ? (
                    <tr>
                      <td colSpan={11} className="p-8 text-center text-slate-500">
                        Chưa có proxy nào trong cơ sở dữ liệu. Hãy chuyển qua tab "Kiểm tra Proxy Trực tiếp" để check và gán tự động!
                      </td>
                    </tr>
                  ) : (
                    proxies.map((p) => (
                      <tr key={p.id} className="hover:bg-slate-800/40 transition">
                        <td className="p-3 font-mono text-slate-500">#{p.id}</td>
                        <td className="p-3 font-semibold text-white">{p.name}</td>
                        <td className="p-3 font-mono">
                          <span className="text-pink-400">{p.protocol}://</span>
                          {p.host}:{p.port}
                        </td>
                        <td className="p-3 font-mono text-slate-400">
                          {p.username || <span className="text-slate-600">None</span>}
                        </td>
                        <td className="p-3">
                          {(() => {
                            const assigned = accountsByProxyId[p.id] || [];
                            const maxAcc = p.max_accounts || 2;
                            return (
                              <div className="space-y-1">
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span className="px-2 py-0.5 rounded text-[10px] bg-slate-800 text-slate-300 font-mono">
                                    {p.proxy_type}
                                  </span>
                                  <span
                                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold ${
                                      assigned.length > maxAcc
                                        ? "bg-rose-500/20 text-rose-300"
                                        : assigned.length === maxAcc
                                        ? "bg-amber-500/15 text-amber-300"
                                        : "bg-emerald-500/15 text-emerald-300"
                                    }`}
                                    title="Số kênh đang gán / tối đa"
                                  >
                                    {assigned.length}/{maxAcc} kênh
                                  </span>
                                  {p.rotate_url && (
                                    <span className="px-1.5 py-0.5 rounded text-[10px] bg-sky-500/15 text-sky-300 font-mono" title={p.rotate_url}>
                                      4G Rotate
                                    </span>
                                  )}
                                </div>
                                {assigned.length > 0 && (
                                  <div className="text-[10px] text-slate-400 truncate max-w-[190px]" title={assigned.map((a: any) => `#${a.slot_number || a.id} @${a.username || a.id}`).join(", ")}>
                                    {assigned.map((a: any) => `#${a.slot_number || a.id} @${a.username || a.id}`).join(", ")}
                                  </div>
                                )}
                              </div>
                            );
                          })()}
                        </td>
                        <td className="p-3 font-mono">
                          {p.country_code === "VN" ? "🇻🇳 VN" : p.country_code || "Unknown"}
                        </td>
                        <td className="p-3 font-mono text-slate-300">{p.last_checked_ip || "-"}</td>
                        <td className="p-3">
                          {p.last_trust_grade ? (
                            <div className="space-y-0.5">
                              <span
                                className={`inline-block px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${
                                  p.last_trust_grade === "CLEAN"
                                    ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                                    : p.last_trust_grade === "MEDIUM"
                                    ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                                    : p.last_trust_grade === "RISKY"
                                    ? "bg-orange-500/15 text-orange-300 border-orange-500/30"
                                    : "bg-rose-500/15 text-rose-300 border-rose-500/30"
                                }`}
                              >
                                {p.last_trust_grade} ({p.last_fraud_score ?? 0}/100)
                              </span>
                              <div className="text-[10px] text-slate-400 truncate max-w-[160px]" title={p.last_isp || ""}>
                                {p.last_ip_type || "-"} {p.last_isp ? `• ${p.last_isp}` : ""}
                              </div>
                            </div>
                          ) : (
                            <span className="text-[10px] text-slate-500 italic">Chưa soi IP</span>
                          )}
                        </td>
                        <td className="p-3 font-mono text-slate-300">
                          {p.latency_ms !== null ? `${p.latency_ms}ms` : "-"}
                        </td>
                        <td className="p-3">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                              p.status === "ALIVE"
                                ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                                : p.status === "DIRTY_IP"
                                ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                                : "bg-rose-500/10 text-rose-400 border border-rose-500/20"
                            }`}
                          >
                            {p.status === "DIRTY_IP" ? "IP BẨN (CHẶN)" : p.status}
                          </span>
                        </td>
                        <td className="p-3 text-right space-x-2">
                          <button
                            onClick={() => handleCheckTrustForSavedProxy(p)}
                            disabled={loadingTrustId === p.id}
                            className="px-2.5 py-1 bg-emerald-950/70 hover:bg-emerald-900 text-emerald-300 border border-emerald-700/40 rounded text-xs font-medium transition"
                            title="Kiểm tra điểm sạch, Fraud Score & 12 DNSBL Blacklists"
                          >
                            {loadingTrustId === p.id ? "Đang quét..." : "🛡️ Check Sạch"}
                          </button>
                          <button
                            onClick={() => handleCheckOne(p.id)}
                            disabled={checkingProxyId === p.id}
                            className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-xs transition"
                          >
                            {checkingProxyId === p.id ? "..." : "Kiểm tra"}
                          </button>
                          <button
                            onClick={() => openEditProxyModal(p)}
                            className="px-2.5 py-1 bg-slate-800 hover:bg-cyan-900/60 text-slate-300 hover:text-cyan-300 rounded text-xs transition inline-flex items-center gap-1"
                            title="Sửa thông tin Proxy"
                          >
                            <Pencil className="w-3 h-3" /> Sửa
                          </button>
                          <button
                            onClick={() => handleDelete(p.id)}
                            className="px-2.5 py-1 bg-slate-800 hover:bg-rose-900/60 text-slate-300 hover:text-rose-300 rounded text-xs transition"
                          >
                            Xóa
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Modal Thêm từng Proxy */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-md p-6 space-y-4">
            <h3 className="text-base font-bold text-white">Thêm Proxy Thủ Công</h3>
            <form onSubmit={handleCreate} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Tên gợi nhớ:</label>
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Proxy_VN_01"
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Giao thức:</label>
                  <select
                    value={protocol}
                    onChange={(e) => setProtocol(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  >
                    <option value="HTTP">HTTP</option>
                    <option value="SOCKS5">SOCKS5</option>
                  </select>
                </div>
              </div>
              <div>
                <label className="text-slate-400">Dán nhanh (ip:port:user:pass):</label>
                <input
                  type="text"
                  value={rawQuickPaste}
                  onChange={(e) => {
                    setRawQuickPaste(e.target.value);
                    const parts = e.target.value.trim().split(":");
                    if (parts.length >= 2) {
                      setHost(parts[0].trim());
                      const pNum = parseInt(parts[1].trim(), 10);
                      if (!Number.isNaN(pNum) && pNum >= 1 && pNum <= 65535) {
                        setPort(pNum);
                      }
                      if (parts.length >= 4) {
                        setUsername(parts[2]);
                        setPassword(parts.slice(3).join(":"));
                      }
                    }
                  }}
                  className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  placeholder="103.1.2.3:8080:user:pass"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Host (IP):</label>
                  <input
                    type="text"
                    required
                    value={host}
                    onChange={(e) => setHost(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Port:</label>
                  <input
                    type="number"
                    required
                    value={port}
                    onChange={(e) => setPort(Number(e.target.value))}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Username:</label>
                  <input
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Password:</label>
                  <input
                    type="text"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="text-slate-400">Loại Proxy:</label>
                    <select
                      value={proxyType}
                      onChange={(e) => setProxyType(e.target.value)}
                      className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                    >
                      <option value="VN_STATIC_RESIDENTIAL">VN_STATIC_RESIDENTIAL</option>
                      <option value="VN_MOBILE_4G">VN_MOBILE_4G</option>
                      <option value="VN_ISP">VN_ISP</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-slate-400">Số kênh tối đa / Proxy:</label>
                    <input
                      type="number"
                      min={1}
                      max={20}
                      value={maxAccounts}
                      onChange={(e) => setMaxAccounts(Math.max(1, parseInt(e.target.value, 10) || 2))}
                      className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                    />
                  </div>
                </div>
                <div>
                  <label className="text-slate-400">URL Xoay IP 4G (tùy chọn):</label>
                  <input
                    type="url"
                    value={rotateUrl}
                    onChange={(e) => setRotateUrl(e.target.value)}
                    placeholder="https://..."
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              <div className="flex justify-end gap-2 pt-3">
                <button
                  type="button"
                  onClick={() => {
                    setShowAddModal(false);
                    resetAddForm();
                  }}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 bg-pink-600 hover:bg-pink-500 text-white font-bold rounded-lg"
                >
                  Thêm Proxy
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal Thêm Proxy Hàng Loạt */}
      {showBulkModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-lg p-6 space-y-4">
            <h3 className="text-base font-bold text-white">Thêm Proxy VN Hàng Loạt</h3>
            <form onSubmit={handleBulkImport} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Giao thức mặc định:</label>
                  <select
                    value={bulkProtocol}
                    onChange={(e) => setBulkProtocol(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  >
                    <option value="HTTP">HTTP</option>
                    <option value="SOCKS5">SOCKS5</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400">Tiền tố tên Proxy:</label>
                  <input
                    type="text"
                    value={bulkPrefix}
                    onChange={(e) => setBulkPrefix(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white"
                  />
                </div>
              </div>
              <div>
                <label className="text-slate-400">Danh sách Proxy (Mỗi dòng một proxy):</label>
                <textarea
                  required
                  rows={6}
                  value={bulkText}
                  onChange={(e) => setBulkText(e.target.value)}
                  className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-white font-mono"
                  placeholder="103.1.2.3:8080:user:pass"
                />
              </div>
              <div className="flex justify-end gap-2 pt-3">
                <button
                  type="button"
                  onClick={() => setShowBulkModal(false)}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 bg-pink-600 hover:bg-pink-500 text-white font-bold rounded-lg"
                >
                  Nhập danh sách
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal Chỉnh sửa Proxy (v2.0) */}
      {editingProxy && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-md p-6 space-y-4">
            <h3 className="text-base font-bold text-white">Chỉnh sửa Proxy #{editingProxy.id}</h3>
            <form onSubmit={handleSaveEditProxy} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Tên gợi nhớ:</label>
                  <input
                    type="text"
                    required
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Giao thức:</label>
                  <select
                    value={editProtocol}
                    onChange={(e) => setEditProtocol(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  >
                    <option value="HTTP">HTTP</option>
                    <option value="SOCKS5">SOCKS5</option>
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Host (IP):</label>
                  <input
                    type="text"
                    required
                    value={editHost}
                    onChange={(e) => setEditHost(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Port:</label>
                  <input
                    type="number"
                    required
                    value={editPort}
                    onChange={(e) => setEditPort(Number(e.target.value))}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Username:</label>
                  <input
                    type="text"
                    value={editUsername}
                    onChange={(e) => setEditUsername(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
                <div>
                  <label className="text-slate-400">Password mới (trống = giữ nguyên):</label>
                  <input
                    type="password"
                    value={editPassword}
                    onChange={(e) => setEditPassword(e.target.value)}
                    placeholder="••••••"
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-slate-400">Loại Proxy:</label>
                  <select
                    value={editType}
                    onChange={(e) => setEditType(e.target.value)}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  >
                    <option value="VN_STATIC_RESIDENTIAL">VN_STATIC_RESIDENTIAL</option>
                    <option value="VN_MOBILE_4G">VN_MOBILE_4G</option>
                    <option value="VN_ISP">VN_ISP</option>
                  </select>
                </div>
                <div>
                  <label className="text-slate-400">Số kênh tối đa:</label>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={editMaxAccounts}
                    onChange={(e) => setEditMaxAccounts(Math.max(1, parseInt(e.target.value, 10) || 2))}
                    className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                  />
                </div>
              </div>
              <div>
                <label className="text-slate-400">URL Xoay IP 4G (tùy chọn):</label>
                <input
                  type="url"
                  value={editRotateUrl}
                  onChange={(e) => setEditRotateUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full mt-1 bg-slate-950 border border-slate-800 rounded-lg p-2 text-white font-mono"
                />
              </div>
              <div className="flex justify-end gap-2 pt-3 border-t border-slate-800">
                <button
                  type="button"
                  onClick={() => setEditingProxy(null)}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={savingEditProxy}
                  className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white font-bold rounded-lg"
                >
                  {savingEditProxy ? "Đang lưu..." : "Lưu Proxy"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal Báo cáo Chi tiết Độ Sạch & Trust IP (Kế thừa IPQualityScore + CleanIP + Scamalytics + APIVoid) */}
      {trustModalData && trustModalData.trust && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto shadow-2xl">
            <div className="p-5 border-b border-slate-800 flex items-center justify-between sticky top-0 bg-slate-900/95 backdrop-blur z-10">
              <div className="flex items-center gap-3">
                <div
                  className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ${
                    trustModalData.trust.grade === "CLEAN"
                      ? "bg-emerald-500/20 text-emerald-400"
                      : trustModalData.trust.grade === "MEDIUM"
                      ? "bg-amber-500/20 text-amber-300"
                      : "bg-rose-500/20 text-rose-400"
                  }`}
                >
                  <ShieldCheck className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="font-bold text-white text-sm">{trustModalData.title}</h3>
                  <p className="text-xs text-slate-400 font-mono mt-0.5">
                    IP: {trustModalData.trust.ip} • {trustModalData.trust.isp || "VN ISP"} • {trustModalData.trust.city || trustModalData.trust.country_code}
                  </p>
                </div>
              </div>
              <button
                onClick={() => setTrustModalData(null)}
                className="p-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 space-y-5 text-xs">
              {/* Tổng điểm Fraud Score & Khuyến nghị TikTok */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="bg-slate-950 border border-slate-800 p-4 rounded-xl text-center">
                  <div className="text-[11px] text-slate-400 font-mono uppercase">Fraud Score (Độ Rủi Ro)</div>
                  <div
                    className={`text-4xl font-black font-mono mt-1 ${
                      trustModalData.trust.fraud_score <= 25
                        ? "text-emerald-400"
                        : trustModalData.trust.fraud_score <= 50
                        ? "text-amber-300"
                        : trustModalData.trust.fraud_score <= 75
                        ? "text-orange-400"
                        : "text-rose-400"
                    }`}
                  >
                    {trustModalData.trust.fraud_score}
                    <span className="text-base text-slate-500 font-normal">/100</span>
                  </div>
                  <div className="mt-2">
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${
                        trustModalData.trust.grade === "CLEAN"
                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                          : trustModalData.trust.grade === "MEDIUM"
                          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                          : "bg-rose-500/15 text-rose-300 border-rose-500/30"
                      }`}
                    >
                      {trustModalData.trust.grade_label}
                    </span>
                  </div>
                </div>

                <div className="md:col-span-2 bg-slate-950 border border-slate-800 p-4 rounded-xl flex flex-col justify-between">
                  <div>
                    <div className="text-[11px] text-slate-400 font-mono uppercase">Đánh giá cho hệ thống TikTok</div>
                    <div className="text-sm font-bold text-white mt-1.5">
                      {trustModalData.trust.tiktok_verdict}
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2 mt-3 pt-3 border-t border-slate-800/80 text-[11px]">
                    <div>
                      <span className="text-slate-500">Loại IP:</span>
                      <div className="font-bold text-sky-300">{trustModalData.trust.ip_type}</div>
                    </div>
                    <div>
                      <span className="text-slate-500">Scamalytics:</span>
                      <div className="font-mono font-bold text-white">
                        {trustModalData.trust.sources?.scamalytics?.available
                          ? `${trustModalData.trust.sources.scamalytics.score}/100`
                          : "N/A"}
                      </div>
                    </div>
                    <div>
                      <span className="text-slate-500">ProxyCheck.io Risk:</span>
                      <div className="font-mono font-bold text-white">
                        {trustModalData.trust.sources?.proxycheck_io?.available
                          ? `${trustModalData.trust.sources.proxycheck_io.risk}/100`
                          : "N/A"}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* 6 Cờ An Ninh (Kế thừa IPQualityScore & Scamalytics) */}
              <div>
                <h4 className="font-bold text-slate-300 uppercase font-mono text-[11px] mb-2">
                  Phân tích Cờ Rủi Ro (IPQualityScore / Scamalytics / IP-API)
                </h4>
                <div className="grid grid-cols-2 md:grid-cols-3 gap-2.5">
                  {[
                    { label: "Public / Web Proxy", bad: trustModalData.trust.flags?.is_proxy },
                    { label: "Anonymizing VPN", bad: trustModalData.trust.flags?.is_vpn },
                    { label: "Tor Exit Node", bad: trustModalData.trust.flags?.is_tor },
                    { label: "Datacenter / Hosting", bad: trustModalData.trust.flags?.is_datacenter },
                    { label: "Search Bot / Crawler", bad: trustModalData.trust.flags?.is_bot },
                    { label: "Mạng Di Động (Mobile)", bad: false, info: trustModalData.trust.flags?.is_mobile ? "Có (4G/5G)" : "Cố định (ISP)" },
                  ].map((f, i) => (
                    <div
                      key={i}
                      className={`p-2.5 rounded-lg border flex items-center justify-between ${
                        f.bad
                          ? "border-rose-500/30 bg-rose-950/20 text-rose-300"
                          : "border-slate-800 bg-slate-950/70 text-slate-300"
                      }`}
                    >
                      <span>{f.label}</span>
                      {f.info ? (
                        <span className="font-mono font-bold text-sky-400">{f.info}</span>
                      ) : f.bad ? (
                        <span className="font-mono font-bold text-rose-400">PHÁT HIỆN</span>
                      ) : (
                        <span className="font-mono font-bold text-emerald-400">SẠCH</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Bảng 12 Cơ sở dữ liệu Blacklist (Kế thừa APIVoid DNSBL) */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <h4 className="font-bold text-slate-300 uppercase font-mono text-[11px]">
                    Kiểm tra Blacklist Toàn Cầu (APIVoid DNSBL — {trustModalData.trust.blacklists?.listed_count ?? 0}/{trustModalData.trust.blacklists?.checked ?? 12} bị liệt kê)
                  </h4>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                  {(trustModalData.trust.blacklists?.details || []).map((bl: any, idx: number) => (
                    <div
                      key={idx}
                      className={`px-3 py-2 rounded-lg border flex items-center justify-between text-[11px] ${
                        bl.listed
                          ? "border-rose-500/40 bg-rose-950/30 text-rose-300"
                          : "border-slate-800 bg-slate-950/60 text-slate-300"
                      }`}
                    >
                      <span className="font-medium truncate">{bl.name}</span>
                      <span className={`font-mono font-bold ${bl.listed ? "text-rose-400" : "text-emerald-400"}`}>
                        {bl.listed ? "LISTED" : "OK"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
