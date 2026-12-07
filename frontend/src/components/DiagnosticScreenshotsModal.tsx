"use client";

import { useEffect, useState } from "react";
import { Camera, RefreshCw, X } from "lucide-react";
import { fetchDiagnosticScreenshotBlobUrl, fetchDiagnosticScreenshots } from "@/lib/api";

interface ScreenshotItem {
  filename: string;
  size_kb: number;
  created_at: number;
}

export function DiagnosticScreenshotsModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [files, setFiles] = useState<ScreenshotItem[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [loadingImg, setLoadingImg] = useState<boolean>(false);

  const loadList = async () => {
    setLoading(true);
    try {
      const res = await fetchDiagnosticScreenshots(30);
      const list: ScreenshotItem[] = res?.screenshots || [];
      setFiles(list);
      if (list.length > 0 && !selectedName) {
        setSelectedName(list[0].filename);
      }
    } catch {
      setFiles([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    loadList();
  }, [open]);

  useEffect(() => {
    if (!open || !selectedName) return;
    let active = true;
    let createdUrl: string | null = null;
    setLoadingImg(true);
    fetchDiagnosticScreenshotBlobUrl(selectedName)
      .then((url) => {
        if (!active) {
          URL.revokeObjectURL(url);
          return;
        }
        createdUrl = url;
        setPreviewUrl(url);
      })
      .catch(() => {
        if (active) setPreviewUrl(null);
      })
      .finally(() => {
        if (active) setLoadingImg(false);
      });
    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [open, selectedName]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-5xl h-[82vh] rounded-2xl border border-slate-700 bg-slate-900 flex flex-col overflow-hidden shadow-2xl">
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2 text-white font-bold text-sm">
            <Camera className="w-4 h-4 text-pink-400" />
            <span>Ảnh chụp chẩn đoán lỗi Upload Studio (data/screenshots)</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={loadList}
              className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              Làm mới
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 flex min-h-0">
          <div className="w-72 border-r border-slate-800 overflow-y-auto divide-y divide-slate-800/70">
            {files.length === 0 ? (
              <div className="p-4 text-xs text-slate-500">Chưa có ảnh chụp lỗi nào.</div>
            ) : (
              files.map((f) => (
                <button
                  key={f.filename}
                  type="button"
                  onClick={() => setSelectedName(f.filename)}
                  className={`w-full text-left p-3 text-xs transition ${
                    selectedName === f.filename
                      ? "bg-pink-500/15 text-white border-l-2 border-pink-500"
                      : "text-slate-300 hover:bg-slate-800/50"
                  }`}
                >
                  <div className="font-mono truncate">{f.filename}</div>
                  <div className="text-[10px] text-slate-500 mt-1 flex justify-between">
                    <span>{f.size_kb} KB</span>
                    <span>{new Date(f.created_at * 1000).toLocaleString("vi-VN")}</span>
                  </div>
                </button>
              ))
            )}
          </div>

          <div className="flex-1 bg-slate-950 flex items-center justify-center p-4 overflow-auto">
            {loadingImg ? (
              <div className="text-xs text-slate-400">Đang tải ảnh chẩn đoán...</div>
            ) : previewUrl ? (
              <img
                src={previewUrl}
                alt={selectedName || "Diagnostic screenshot"}
                className="max-w-full max-h-full rounded-lg border border-slate-800 shadow-lg object-contain"
              />
            ) : (
              <div className="text-xs text-slate-500">Chọn một ảnh chụp lỗi ở danh sách bên trái để xem chi tiết.</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
