"use client";

import { useEffect, useState } from "react";
import { Plus, Pencil, Trash2, Tag, RefreshCw, X, Save, Hash, FolderOpen } from "lucide-react";
import { NicheItem, fetchNiches, createNiche, updateNiche, deleteNiche } from "@/lib/api";
import { useToast } from "@/components/ToastContext";

function jsonArrayToLines(raw: string): string {
  try {
    const arr = JSON.parse(raw || "[]");
    if (Array.isArray(arr)) return arr.map((x) => String(x)).join("\n");
  } catch {}
  return "";
}

function linesToJsonArray(text: string): string {
  const items = text
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);
  return JSON.stringify(items, null, 0);
}

function parseJsonCount(raw: string): string[] {
  try {
    const arr = JSON.parse(raw || "[]");
    return Array.isArray(arr) ? arr.map(String) : [];
  } catch {
    return [];
  }
}

export function NichesManager() {
  const toast = useToast();
  const [niches, setNiches] = useState<NicheItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<NicheItem | null>(null);
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("");
  const [keywordsText, setKeywordsText] = useState("");
  const [hashtagsText, setHashtagsText] = useState("");
  const [captionsText, setCaptionsText] = useState("");
  const [biosText, setBiosText] = useState("");
  const [avatarFolder, setAvatarFolder] = useState("");
  const [videoFolder, setVideoFolder] = useState("");

  const load = async () => {
    setLoading(true);
    try {
      const list = await fetchNiches();
      setNiches(list);
    } catch {
      toast.error("Không thể tải danh sách ngách");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const openCreate = () => {
    setEditing(null);
    setName("");
    setKeywordsText("");
    setHashtagsText("");
    setCaptionsText("");
    setBiosText("");
    setAvatarFolder("");
    setVideoFolder("");
    setModalOpen(true);
  };

  const openEdit = (n: NicheItem) => {
    setEditing(n);
    setName(n.name || "");
    setKeywordsText(jsonArrayToLines(n.keywords_json));
    setHashtagsText(jsonArrayToLines(n.hashtag_sets_json));
    setCaptionsText(jsonArrayToLines(n.caption_templates_json));
    setBiosText(jsonArrayToLines(n.bio_templates_json));
    setAvatarFolder(n.avatar_folder_path || "");
    setVideoFolder(n.video_folder_path || "");
    setModalOpen(true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      toast.warning("Vui lòng nhập tên Ngách!");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        keywords_json: linesToJsonArray(keywordsText),
        hashtag_sets_json: linesToJsonArray(hashtagsText),
        caption_templates_json: JSON.stringify(
          captionsText.split("\n").map((s) => s.trim()).filter(Boolean)
        ),
        bio_templates_json: JSON.stringify(
          biosText.split("\n").map((s) => s.trim()).filter(Boolean)
        ),
        avatar_folder_path: avatarFolder.trim() || null,
        video_folder_path: videoFolder.trim() || null,
      };
      if (editing) {
        await updateNiche(editing.id, payload);
        toast.success(`Đã cập nhật Ngách "${payload.name}"`);
      } else {
        await createNiche(payload);
        toast.success(`Đã tạo mới Ngách "${payload.name}"`);
      }
      setModalOpen(false);
      await load();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi lưu thông tin Ngách");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (n: NicheItem) => {
    if (!confirm(`Xác nhận xóa Ngách "${n.name}" (#${n.id})?`)) return;
    try {
      await deleteNiche(n.id);
      toast.success(`Đã xóa Ngách "${n.name}"`);
      await load();
    } catch (err: any) {
      toast.error(err?.message || "Lỗi xóa Ngách");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl border border-slate-800 bg-slate-900/50">
        <div>
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <Tag className="w-4 h-4 text-fuchsia-400" />
            Quản lý Ngách Nội dung (Niches)
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Định nghĩa từ khóa warm-up, bộ hashtag, mẫu caption &amp; tiểu sử bio để gán tự động cho từng tài khoản trong trang Tài khoản.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={load}
            disabled={loading}
            className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium flex items-center gap-1.5 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            Làm mới
          </button>
          <button
            onClick={openCreate}
            className="px-4 py-2 rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 text-white text-xs font-bold flex items-center gap-1.5 shadow-md shadow-fuchsia-600/20 transition"
          >
            <Plus className="w-4 h-4" /> Tạo Ngách Mới
          </button>
        </div>
      </div>

      {niches.length === 0 && !loading ? (
        <div className="p-10 rounded-xl border border-dashed border-slate-800 text-center text-xs text-slate-500">
          Chưa có Ngách nào. Hãy bấm <b>&ldquo;Tạo Ngách Mới&rdquo;</b> để cấu hình từ khóa &amp; bộ hashtag cho dàn kênh.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {niches.map((n) => {
            const keywords = parseJsonCount(n.keywords_json);
            const hashtags = parseJsonCount(n.hashtag_sets_json);
            const captions = parseJsonCount(n.caption_templates_json);
            const bios = parseJsonCount(n.bio_templates_json);
            return (
              <div
                key={n.id}
                className="p-4 rounded-xl border border-slate-800 bg-slate-900/60 hover:border-slate-700 transition flex flex-col justify-between gap-3"
              >
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <span className="text-[10px] font-mono text-slate-500">#{n.id}</span>
                      <h4 className="text-sm font-bold text-white">{n.name}</h4>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        onClick={() => openEdit(n)}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-cyan-400 transition"
                        title="Sửa Ngách"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button
                        onClick={() => handleDelete(n)}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-rose-400 transition"
                        title="Xóa Ngách"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {keywords.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {keywords.slice(0, 6).map((k, i) => (
                        <span
                          key={i}
                          className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 text-[10px] font-mono"
                        >
                          {k}
                        </span>
                      ))}
                      {keywords.length > 6 && (
                        <span className="text-[10px] text-slate-500">+{keywords.length - 6}</span>
                      )}
                    </div>
                  )}

                  {hashtags.length > 0 && (
                    <div className="flex flex-wrap gap-1 text-[10px] text-fuchsia-300">
                      <Hash className="w-3 h-3 mt-0.5 shrink-0" />
                      <span className="line-clamp-2">{hashtags.join(" ")}</span>
                    </div>
                  )}

                  <div className="text-[11px] text-slate-400 flex flex-wrap gap-3 pt-1">
                    <span>Caption mẫu: <b className="text-slate-200">{captions.length}</b></span>
                    <span>Bio mẫu: <b className="text-slate-200">{bios.length}</b></span>
                  </div>

                  {(n.video_folder_path || n.avatar_folder_path) && (
                    <div className="text-[10px] font-mono text-slate-500 space-y-0.5 border-t border-slate-800/80 pt-2">
                      {n.video_folder_path && (
                        <div className="truncate flex items-center gap-1" title={n.video_folder_path}>
                          <FolderOpen className="w-3 h-3 text-amber-400 shrink-0" /> {n.video_folder_path}
                        </div>
                      )}
                      {n.avatar_folder_path && (
                        <div className="truncate" title={n.avatar_folder_path}>
                          Avatar: {n.avatar_folder_path}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal Create/Edit Niche */}
      {modalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-xl rounded-2xl bg-slate-900 border border-slate-800 overflow-hidden shadow-2xl">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between">
              <h3 className="text-sm font-bold text-white flex items-center gap-2">
                <Tag className="w-4 h-4 text-fuchsia-400" />
                {editing ? `Chỉnh sửa Ngách #${editing.id}` : "Tạo Ngách Nội dung Mới"}
              </h3>
              <button onClick={() => setModalOpen(false)} className="text-slate-400 hover:text-white">
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={handleSubmit} className="p-5 space-y-3 text-xs max-h-[80vh] overflow-y-auto">
              <div>
                <label className="block text-slate-300 mb-1 font-medium">Tên Ngách *</label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="VD: Review Phim Trung, Hài Đời Thường, Kiến Thức AI..."
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white focus:outline-none focus:border-fuchsia-500"
                />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label className="block text-slate-300 mb-1 font-medium">Từ khóa Warmup (mỗi dòng 1 từ hoặc cách dấu phẩy)</label>
                  <textarea
                    rows={3}
                    value={keywordsText}
                    onChange={(e) => setKeywordsText(e.target.value)}
                    placeholder={"review phim\nphim hay mỗi ngày\nphim cổ trang"}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-white font-mono focus:outline-none focus:border-fuchsia-500"
                  />
                </div>
                <div>
                  <label className="block text-slate-300 mb-1 font-medium">Bộ Hashtag (mỗi dòng / dấu phẩy)</label>
                  <textarea
                    rows={3}
                    value={hashtagsText}
                    onChange={(e) => setHashtagsText(e.target.value)}
                    placeholder={"#reviewphim\n#phimhay\n#xuhuong"}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-white font-mono focus:outline-none focus:border-fuchsia-500"
                  />
                </div>
              </div>

              <div>
                <label className="block text-slate-300 mb-1 font-medium">Mẫu Caption (mỗi dòng 1 mẫu)</label>
                <textarea
                  rows={2}
                  value={captionsText}
                  onChange={(e) => setCaptionsText(e.target.value)}
                  placeholder="Cái kết không ngờ tới ở cuối tập... #reviewphim"
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-white focus:outline-none focus:border-fuchsia-500"
                />
              </div>

              <div>
                <label className="block text-slate-300 mb-1 font-medium">Mẫu Bio Profile (mỗi dòng 1 mẫu)</label>
                <textarea
                  rows={2}
                  value={biosText}
                  onChange={(e) => setBiosText(e.target.value)}
                  placeholder="Tổng hợp phim hay mỗi ngày 🎬"
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-white focus:outline-none focus:border-fuchsia-500"
                />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label className="block text-slate-300 mb-1 font-medium">Thư mục Video mặc định</label>
                  <input
                    type="text"
                    value={videoFolder}
                    onChange={(e) => setVideoFolder(e.target.value)}
                    placeholder="F:\Youtube Shorts\Niche_01"
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white font-mono focus:outline-none focus:border-fuchsia-500"
                  />
                </div>
                <div>
                  <label className="block text-slate-300 mb-1 font-medium">Thư mục Avatar mặc định</label>
                  <input
                    type="text"
                    value={avatarFolder}
                    onChange={(e) => setAvatarFolder(e.target.value)}
                    placeholder="F:\Avatars\Niche_01"
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white font-mono focus:outline-none focus:border-fuchsia-500"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-3 border-t border-slate-800">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-2 rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 disabled:opacity-50 text-white font-bold flex items-center gap-1.5"
                >
                  {saving ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  {editing ? "Lưu thay đổi" : "Tạo Ngách"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
