import { useCallback, useEffect, useRef, useState } from "react";
import { ADOBE_STOCK_CATEGORIES } from "./constants";
import type { AppSettings, AssetItem, QueueStatus, StreamEvent, TraceMode } from "./types";

type ActivePage = "workspace" | "results";

interface PopupInfo {
  title: string;
  description: string;
  goToResults?: boolean;
}

declare global {
  interface Window {
    pywebview?: {
      api?: {
        save_csv?: () => Promise<{
          ok: boolean;
          path?: string;
          cancelled?: boolean;
          error?: string;
        }>;
        select_images?: () => Promise<{
          ok: boolean;
          count?: number;
          cancelled?: boolean;
          error?: string;
        }>;
      };
    };
  }
}

export default function App() {
  const [activePage, setActivePage] = useState<ActivePage>("workspace");

  const [settings, setSettings] = useState<AppSettings>({
  api_keys: [],
  illustrator_exe: "",
  illustrator_valid: false,
  trace_mode: "COLOR",
  });
  const [queue, setQueue] = useState<QueueStatus>({
    raw_files: [],
    eps_files: [],
    is_processing: false,
  });
  const [items, setItems] = useState<AssetItem[]>([]);
  const [drafts, setDrafts] = useState<
    Record<string, { Title: string; Keywords: string; Category: number }>
  >({});
  const [savingRow, setSavingRow] = useState<Record<string, boolean>>({});
  const [savedToast, setSavedToast] = useState<Record<string, boolean>>({});

  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [isDownloading, setIsDownloading] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [progress, setProgress] = useState(0);
  const [statusMessage, setStatusMessage] = useState(
    "Ready. Drop PNG/JPG files and click Run Batch."
  );
  const [logs, setLogs] = useState<string[]>([]);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [cacheBust, setCacheBust] = useState<number>(Date.now());

  // Modals
  const [popup, setPopup] = useState<PopupInfo | null>(null);
  const [showResetConfirm, setShowResetConfirm] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [showAbout, setShowAbout] = useState(false);

  // Settings Form
  const [keyInput, setKeyInput] = useState("");
  const [editKeys, setEditKeys] = useState<string[]>([]);
  const [editAiPath, setEditAiPath] = useState("");
  const [editTraceMode, setEditTraceMode] = useState<TraceMode>("COLOR");
  const [detectingAi, setDetectingAi] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  const fetchAll = useCallback(async () => {
    try {
      const [sRes, qRes, iRes] = await Promise.all([
        fetch("/api/settings"),
        fetch("/api/queue"),
        fetch("/api/items"),
      ]);
      if (sRes.ok) {
        const sData: AppSettings = await sRes.json();
        setSettings(sData);
      }
      if (qRes.ok) {
        const qData: QueueStatus = await qRes.json();
        setQueue(qData);
      }
      if (iRes.ok) {
        const iData: { items: AssetItem[] } = await iRes.json();
        setItems(iData.items);
        setDrafts((prev) => {
          const next = { ...prev };
          for (const item of iData.items) {
            if (!next[item.Filename]) {
              next[item.Filename] = {
                Title: item.Title,
                Keywords: item.Keywords,
                Category: item.Category,
              };
            }
          }
          return next;
        });
      }
    } catch {
      setErrorBanner("Failed to connect to local application server.");
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  const handleBrowseFiles = async () => {
    if (isUploading) return;
    if (window.pywebview?.api?.select_images) {
      setErrorBanner(null);
      setIsUploading(true);
      try {
        const result = await window.pywebview.api.select_images();
        if (result.cancelled) return;
        if (!result.ok) {
          throw new Error(result.error || "Failed to select images.");
        }
        setStatusMessage(`${result.count} file(s) added to input queue.`);
        setLogs((prev) => [...prev, `Selected ${result.count} image(s).`]);
        setCacheBust(Date.now());
        await fetchAll();
      } catch (e: unknown) {
        setErrorBanner(
          e instanceof Error ? e.message : "Failed to select images."
        );
      } finally {
        setIsUploading(false);
      }
      return;
    }

    fileInputRef.current?.click();
  };

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const valid = Array.from(fileList).filter((f) =>
      /\.(png|jpe?g)$/i.test(f.name)
    );
    if (!valid.length) {
      setErrorBanner("Only .PNG, .JPG, or .JPEG image files are supported.");
      return;
    }

    setErrorBanner(null);
    setIsUploading(true);
    try {
      const form = new FormData();
      valid.forEach((f) => form.append("files", f));
      const res = await fetch("/api/upload", { method: "POST", body: form });
      if (!res.ok) throw new Error("Failed to upload files.");
      const data = await res.json();
      setStatusMessage(`${data.count} file(s) added to input queue.`);
      setLogs((prev) => [...prev, `Uploaded ${data.count} image(s).`]);
      setCacheBust(Date.now());
      await fetchAll();
    } catch (e: unknown) {
      setErrorBanner(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setIsUploading(false);
    }
  };

  const handleStartPipeline = () => {
    if (isProcessing) return;
    if (!settings.api_keys.length || !settings.illustrator_valid) {
      openSettingsModal();
      setErrorBanner(
        "Configure Gemini API Key and Illustrator.exe path in Settings first."
      );
      return;
    }

    setErrorBanner(null);
    setIsProcessing(true);
    setProgress(5);
    setStatusMessage("Initializing color quantization & Illustrator trace...");
    setLogs(["Starting vector automation pipeline..."]);

    const es = new EventSource("/api/process/stream");
    let finishedNormally = false;

    es.onmessage = (event) => {
      try {
        const data: StreamEvent = JSON.parse(event.data);
        if (typeof data.progress === "number") {
          setProgress(data.progress);
        }
        if (data.message) {
          setStatusMessage(data.message);
          setLogs((prev) => [...prev, data.message]);
        }

        if (data.type === "item_done" && data.item) {
          const newItem: AssetItem = { ...data.item, eps_exists: true };
          setItems((prev) => {
            const exists = prev.some((x) => x.Filename === newItem.Filename);
            return exists
              ? prev.map((x) => (x.Filename === newItem.Filename ? newItem : x))
              : [...prev, newItem];
          });
          setDrafts((prev) => ({
            ...prev,
            [newItem.Filename]: {
              Title: newItem.Title,
              Keywords: newItem.Keywords,
              Category: newItem.Category,
            },
          }));
        }

        if (data.type === "complete") {
          finishedNormally = true;
          setProgress(100);
          setStatusMessage("Batch processing completed.");
          setIsProcessing(false);
          es.close();
          setCacheBust(Date.now());
          fetchAll();
          setPopup({
            title: "Batch Processing Complete",
            description:
              "All EPS vectors and SEO metadata are ready. Click OK to open the Results page.",
            goToResults: true,
          });
        }

        if (data.type === "error") {
          finishedNormally = true;
          setErrorBanner(data.message);
          setIsProcessing(false);
          es.close();
          fetchAll();
        }
      } catch {
        // ignore malformed chunk
      }
    };

    es.onerror = () => {
      es.close();
      setIsProcessing(false);
      if (!finishedNormally) {
        fetchAll();
      }
    };
  };

  const handleDownloadCsv = async () => {
    if (isDownloading || items.length === 0) return;
    setIsDownloading(true);
    setErrorBanner(null);
    try {
      const res = await fetch("/api/save-csv", { method: "POST" });
      const data = await res.json();

      if (!res.ok) {
        throw new Error(data.detail || "Failed to save metadata.csv.");
      }

      if (data.status === "cancelled") {
        return;
      }

      setPopup({
        title: "Download Successful",
        description: `Saved to: ${data.path}`,
      });
    } catch (e: unknown) {
      setErrorBanner(e instanceof Error ? e.message : "Failed to save CSV.");
    } finally {
      setIsDownloading(false);
    }
  };

  const handleSaveRow = async (filename: string) => {
    const draft = drafts[filename];
    if (!draft) return;
    setSavingRow((prev) => ({ ...prev, [filename]: true }));
    try {
      const res = await fetch(`/api/items/${encodeURIComponent(filename)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      if (!res.ok) throw new Error("Failed to save metadata changes.");
      setItems((prev) =>
        prev.map((it) => (it.Filename === filename ? { ...it, ...draft } : it))
      );
      setSavedToast((prev) => ({ ...prev, [filename]: true }));
      setTimeout(() => {
        setSavedToast((prev) => ({ ...prev, [filename]: false }));
      }, 1800);
    } catch (e: unknown) {
      setErrorBanner(e instanceof Error ? e.message : "Failed to save changes.");
    } finally {
      setSavingRow((prev) => ({ ...prev, [filename]: false }));
    }
  };

  const handleDeleteRow = async (filename: string) => {
    try {
      const res = await fetch(`/api/items/${encodeURIComponent(filename)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        setItems((prev) => prev.filter((it) => it.Filename !== filename));
        setDrafts((prev) => {
          const copy = { ...prev };
          delete copy[filename];
          return copy;
        });
        fetchAll();
      }
    } catch {
      setErrorBanner("Failed to delete asset.");
    }
  };

  const confirmClearWorkspace = async () => {
    setIsResetting(true);
    try {
      const res = await fetch("/api/clear-workspace", { method: "POST" });
      if (res.ok) {
        setItems([]);
        setDrafts({});
        setLogs([]);
        setProgress(0);
        setStatusMessage("Workspace cleared. Ready for a new batch.");
        setShowResetConfirm(false);
        setActivePage("workspace");
        await fetchAll();
      } else {
        setErrorBanner("Failed to reset workspace.");
        setShowResetConfirm(false);
      }
    } catch {
      setErrorBanner("Failed to reset workspace.");
      setShowResetConfirm(false);
    } finally {
      setIsResetting(false);
    }
  };

  const openSettingsModal = () => {
  setEditKeys(settings.api_keys);
  setEditAiPath(settings.illustrator_exe);
  setEditTraceMode(settings.trace_mode || "COLOR");
  setKeyInput("");
  setShowSettings(true);
};

  const handleAddKey = () => {
    const parsed = keyInput
      .split(",")
      .map((k) => k.trim())
      .filter((k) => k && !editKeys.includes(k));
    if (parsed.length) {
      setEditKeys((prev) => [...prev, ...parsed]);
      setKeyInput("");
    }
  };

  const handleDetectAi = async () => {
    setDetectingAi(true);
    try {
      const res = await fetch("/api/detect-illustrator");
      const data = await res.json();
      if (data.found && data.illustrator_exe) {
        setEditAiPath(data.illustrator_exe);
      } else {
        setErrorBanner(
          "Illustrator.exe not detected automatically. Enter the path manually."
        );
      }
    } finally {
      setDetectingAi(false);
    }
  };

  const handleSaveSettings = async () => {
    setSavingSettings(true);
    try {
      const pendingKeys = keyInput
        .split(",")
        .map((k) => k.trim())
        .filter((k) => k && !editKeys.includes(k));
      const finalKeys = [...editKeys, ...pendingKeys];

      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_keys: finalKeys,
          illustrator_exe: editAiPath,
          trace_mode: editTraceMode,
        }),
      });
      if (res.ok) {
        const updated: AppSettings = await res.json();
        setSettings(updated);
        setShowSettings(false);
        setErrorBanner(null);
      }
    } finally {
      setSavingSettings(false);
    }
  };

  const pendingTraceCount = queue.raw_files.filter(
    (raw) => !queue.eps_files.includes(raw.replace(/\.[^.]+$/, ".eps"))
  ).length;

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#000000] text-white select-none">
      {/* Compact Top Navigation Bar */}
      <header className="h-12 shrink-0 bg-[#000000] border-b border-[#330000] px-4 flex items-center justify-between gap-3">
        {/* Brand */}
        <div className="flex items-center gap-2.5">
                <img
                  src="/logo.png"
                  alt="TracePilot Logo"
                  className="w-8 h-8 object-contain shrink-0"
                />
                <div>
                  <h3 className="font-bold text-sm text-white leading-tight">
                    TracePilot
                  </h3>
                  <span className="text-[11px] font-semibold text-[#FF9A00]">
                    Version 2.0 • Adobe Stock Automation
                  </span>
                </div>
              </div>

        {/* Page Switcher Tabs */}
        <nav className="flex items-center bg-[#000000] p-0.5 rounded-lg border border-[#330000]">
          <button
            type="button"
            onClick={() => setActivePage("workspace")}
            className={`px-3 py-1 rounded-md text-xs font-semibold flex items-center gap-1.5 transition ${
              activePage === "workspace"
                ? "bg-[#FF9A00] text-[#000000]"
                : "text-[#B8A7A4] hover:text-white"
            }`}
          >
            <i className="fa-solid fa-layer-group text-[11px]" />
            <span>Workspace</span>
          </button>

          <button
            type="button"
            onClick={() => setActivePage("results")}
            className={`px-3 py-1 rounded-md text-xs font-semibold flex items-center gap-1.5 transition ${
              activePage === "results"
                ? "bg-[#FF9A00] text-[#000000]"
                : "text-[#B8A7A4] hover:text-white"
            }`}
          >
            <i className="fa-solid fa-table-list text-[11px]" />
            <span>Results</span>
            <span
              className={`px-1.5 py-0.2 rounded text-[10px] font-bold ${
                activePage === "results"
                  ? "bg-[#000000] text-[#FF9A00]"
                  : "bg-[#330000] text-[#FF9A00]"
              }`}
            >
              {items.length}
            </span>
          </button>
        </nav>

        {/* Right Actions */}
        <div className="flex items-center gap-2 shrink-0">
          <div className="px-2.5 py-1 rounded-md bg-[#000000] border border-[#330000] text-[11px] font-medium flex items-center gap-1.5">
            <i
              className={`fa-solid fa-circle text-[7px] ${
                settings.illustrator_valid ? "text-[#FF9A00]" : "text-red-500"
              }`}
            />
            <span className="text-[#D6C7C4]">
              {settings.illustrator_valid ? "Illustrator Ready" : "Illustrator Missing"}
            </span>
          </div>

          <button
            type="button"
            onClick={openSettingsModal}
            className="px-2.5 py-1 rounded-md bg-[#330000] hover:bg-[#4A0808] border border-[#59150C] text-xs font-medium text-white flex items-center gap-1.5 transition"
          >
            <i className="fa-solid fa-gear text-[#FF9A00] text-[11px]" />
            <span>Settings</span>
          </button>

          <button
            type="button"
            onClick={() => setShowResetConfirm(true)}
            disabled={isProcessing}
            className="px-2.5 py-1 rounded-md bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs font-medium text-[#D6C7C4] hover:text-[#FF9A00] flex items-center gap-1.5 disabled:opacity-40 transition"
          >
            <i className="fa-solid fa-rotate-left text-[11px]" />
            <span>Reset</span>
          </button>

          <button
            type="button"
            onClick={() => setShowAbout(true)}
            title="About & Credits"
            className="w-7 h-7 rounded-md bg-[#000000] hover:bg-[#330000] border border-[#330000] text-[#D6C7C4] hover:text-[#FF9A00] flex items-center justify-center transition"
          >
            <i className="fa-solid fa-circle-info text-xs" />
          </button>
        </div>
      </header>

      {/* Compact Error Strip */}
      {errorBanner && (
        <div className="shrink-0 bg-[#330000] border-b border-[#FF9A00]/60 px-4 py-1.5 flex items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 text-[#FF9A00] font-medium truncate">
            <i className="fa-solid fa-triangle-exclamation" />
            <span className="truncate">{errorBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorBanner(null)}
            className="text-[#D6C7C4] hover:text-white shrink-0"
          >
            <i className="fa-solid fa-xmark" />
          </button>
        </div>
      )}

      {/* PAGE 1: COMPACT NON-SCROLLABLE WORKSPACE */}
      {activePage === "workspace" && (
        <main className="flex-1 min-h-0 overflow-hidden bg-[#000000] p-3.5 grid grid-cols-12 gap-3.5">
          {/* Left Panel: Dropzone + Queue + Batch Runner */}
          <div className="col-span-7 flex flex-col gap-3 min-h-0">
            {/* Dropzone */}
            <div
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  handleBrowseFiles();
                }
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragging(false);
                if (e.dataTransfer.files?.length) {
                  handleUploadFiles(e.dataTransfer.files);
                }
              }}
              onClick={handleBrowseFiles}
              className={`flex-1 min-h-0 rounded-xl border border-dashed cursor-pointer flex flex-col items-center justify-center p-5 text-center transition ${
                isDragging
                  ? "bg-[#330000]/40 border-[#FF9A00]"
                  : "bg-[#000000] border-[#4A120A] hover:border-[#FF9A00] hover:bg-[#330000]/15"
              }`}
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".png,.jpg,.jpeg,image/png,image/jpeg"
                className="hidden"
                onChange={(e) => {
                  if (e.target.files?.length) {
                    handleUploadFiles(e.target.files);
                    e.target.value = "";
                  }
                }}
              />

              <div className="w-11 h-11 rounded-lg bg-[#330000] border border-[#FF9A00]/50 text-[#FF9A00] flex items-center justify-center mb-3">
                {isUploading ? (
                  <i className="fa-solid fa-spinner fa-spin text-lg" />
                ) : (
                  <i className="fa-solid fa-cloud-arrow-up text-lg" />
                )}
              </div>

              <p className="font-semibold text-sm text-white">
                Drag &amp; drop PNG / JPG images here
              </p>
              <p className="text-xs text-[#9E8B88] mt-1">
                or click to open File Explorer •{" "}
                {settings.trace_mode === "MONO"
                  ? "Black & White Trace • White Ignored"
                  : "Color Trace • White Background Removed"}
              </p>

              {queue.raw_files.length > 0 && (
                <div className="mt-4 max-w-full px-3 py-1.5 rounded-md bg-[#000000] border border-[#330000] text-[11px] text-[#D6C7C4] truncate">
                  Loaded: {queue.raw_files.slice(0, 4).join(", ")}
                  {queue.raw_files.length > 4
                    ? ` +${queue.raw_files.length - 4} more`
                    : ""}
                </div>
              )}
            </div>

            {/* Compact Control Bar & Progress */}
            <div className="shrink-0 rounded-xl bg-[#000000] border border-[#330000] p-3.5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="px-3 py-1.5 rounded-lg bg-[#000000] border border-[#330000] text-xs">
                    <span className="text-[#9E8B88] mr-1.5">Input:</span>
                    <span className="font-bold text-white">{queue.raw_files.length}</span>
                  </div>
                  <div className="px-3 py-1.5 rounded-lg bg-[#000000] border border-[#330000] text-xs">
                    <span className="text-[#9E8B88] mr-1.5">Queue:</span>
                    <span className="font-bold text-[#FF9A00]">{pendingTraceCount}</span>
                  </div>
                  <div className="px-3 py-1.5 rounded-lg bg-[#000000] border border-[#330000] text-xs">
                    <span className="text-[#9E8B88] mr-1.5">EPS Ready:</span>
                    <span className="font-bold text-white">{queue.eps_files.length}</span>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={handleStartPipeline}
                  disabled={isProcessing || queue.raw_files.length === 0}
                  className="px-5 py-2 rounded-lg bg-[#FF9A00] hover:bg-[#FFB033] text-[#000000] font-bold text-xs flex items-center gap-2 disabled:opacity-35 disabled:pointer-events-none transition"
                >
                  {isProcessing ? (
                    <>
                      <i className="fa-solid fa-spinner fa-spin" />
                      <span>Processing ({progress}%)</span>
                    </>
                  ) : (
                    <>
                      <i className="fa-solid fa-play" />
                      <span>Run Batch</span>
                    </>
                  )}
                </button>
              </div>

              {/* Progress Bar */}
              <div className="space-y-1.5">
                <div className="h-2 w-full rounded-full bg-[#000000] border border-[#330000] overflow-hidden">
                  <div
                    className="h-full bg-[#FF9A00] transition-all duration-300"
                    style={{ width: `${progress}%` }}
                  />
                </div>
                <div className="flex items-center justify-between text-[11px]">
                  <span className="text-[#B8A7A4] truncate">{statusMessage}</span>
                  <span className="font-bold text-[#FF9A00] ml-2 shrink-0">
                    {progress}%
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* Right Panel: Live Execution Console & Results Shortcut */}
          <div className="col-span-5 flex flex-col rounded-xl bg-[#000000] border border-[#330000] overflow-hidden min-h-0">
            <div className="h-9 shrink-0 px-3.5 bg-[#330000] border-b border-[#4D120A] flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <i className="fa-solid fa-terminal text-[#FF9A00] text-[11px]" />
                <span>Execution Log</span>
              </div>
              {items.length > 0 && (
                <button
                  type="button"
                  onClick={() => setActivePage("results")}
                  className="px-2.5 py-0.5 rounded bg-[#FF9A00] text-[#000000] font-bold text-[11px] flex items-center gap-1 hover:bg-[#FFB033] transition"
                >
                  <span>View Results ({items.length})</span>
                  <i className="fa-solid fa-arrow-right text-[10px]" />
                </button>
              )}
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto p-3.5 bg-[#000000] text-xs space-y-1.5 select-text">
              {logs.length === 0 ? (
                <p className="text-[#6E5D5A]">
                  &gt; Waiting for batch execution...
                </p>
              ) : (
                logs.map((line, i) => (
                  <div key={i} className="text-[#D6C7C4] leading-relaxed">
                    <span className="text-[#FF9A00] font-bold mr-1.5">&gt;</span>
                    {line}
                  </div>
                ))
              )}
              <div ref={logEndRef} />
            </div>
          </div>
        </main>
      )}

      {/* PAGE 2: SCROLLABLE RESULTS & METADATA PAGE */}
      {activePage === "results" && (
        <main className="flex-1 min-h-0 flex flex-col overflow-hidden bg-[#000000]">
          {/* Fixed Action Toolbar */}
          <div className="shrink-0 bg-[#000000] border-b border-[#330000] px-4 py-2.5 flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setActivePage("workspace")}
                className="px-3 py-1.5 rounded-lg bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs font-medium text-[#D6C7C4] hover:text-white flex items-center gap-1.5 transition"
              >
                <i className="fa-solid fa-arrow-left text-[#FF9A00] text-[11px]" />
                <span>Back to Workspace</span>
              </button>

              <div className="flex items-center gap-2">
                <span className="text-xs font-bold text-white">
                  Generated Assets
                </span>
                <span className="px-2 py-0.5 rounded bg-[#330000] text-[#FF9A00] text-xs font-bold">
                  {items.length}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => fetch("/api/open-output", { method: "POST" })}
                className="px-3 py-1.5 rounded-lg bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs font-medium text-white flex items-center gap-1.5 transition"
              >
                <i className="fa-solid fa-folder-open text-[#FF9A00]" />
                <span>Open EPS Folder</span>
              </button>

              <button
                type="button"
                onClick={handleDownloadCsv}
                disabled={items.length === 0 || isDownloading}
                className="px-4 py-1.5 rounded-lg bg-[#FF9A00] hover:bg-[#FFB033] text-[#000000] text-xs font-bold flex items-center gap-1.5 disabled:opacity-35 disabled:pointer-events-none transition"
              >
                {isDownloading ? (
                  <i className="fa-solid fa-spinner fa-spin" />
                ) : (
                  <i className="fa-solid fa-download" />
                )}
                <span>Download metadata.csv</span>
              </button>
            </div>
          </div>

          {/* Scrollable Asset Rows */}
          <div className="flex-1 min-h-0 overflow-y-auto p-3.5 space-y-2.5 bg-[#000000] select-text">
            {items.length === 0 ? (
              <div className="h-full rounded-xl bg-[#000000] border border-[#330000] flex flex-col items-center justify-center p-8 text-center">
                <i className="fa-solid fa-box-open text-2xl text-[#FF9A00] mb-2" />
                <p className="text-sm font-semibold text-white">
                  No results available yet
                </p>
                <p className="text-xs text-[#9E8B88] mt-1 mb-4">
                  Upload images and run a batch in the Workspace tab first.
                </p>
                <button
                  type="button"
                  onClick={() => setActivePage("workspace")}
                  className="px-4 py-2 rounded-lg bg-[#FF9A00] text-[#000000] text-xs font-bold"
                >
                  Go to Workspace
                </button>
              </div>
            ) : (
              items.map((item) => {
                const draft = drafts[item.Filename] || {
                  Title: item.Title,
                  Keywords: item.Keywords,
                  Category: item.Category,
                };
                const isDirty =
                  draft.Title !== item.Title ||
                  draft.Keywords !== item.Keywords ||
                  draft.Category !== item.Category;

                const kwCount = draft.Keywords.split(",")
                  .map((k) => k.trim())
                  .filter(Boolean).length;

                return (
                  <div
                    key={item.Filename}
                    className="rounded-xl bg-[#000000] border border-[#330000] p-3 grid grid-cols-12 gap-3 items-start"
                  >
                    {/* Preview */}
                    <div className="col-span-2 flex items-center gap-2.5 min-w-0">
                      <div className="w-16 h-16 rounded-lg bg-white p-1.5 flex items-center justify-center shrink-0 overflow-hidden border border-[#330000]">
                        <img
                          src={`/api/thumbnail/${encodeURIComponent(item.Filename)}?v=${cacheBust}`}
                          alt={item.Filename}
                          className="max-w-full max-h-full object-contain"
                        />
                      </div>
                      <div className="min-w-0">
                        <p
                          className="text-xs font-semibold text-white truncate"
                          title={item.Filename}
                        >
                          {item.Filename}
                        </p>
                        <span className="inline-flex items-center gap-1 mt-1 px-1.5 py-0.5 rounded bg-[#330000] text-[10px] font-semibold text-[#FF9A00]">
                          <i className="fa-solid fa-check text-[9px]" />
                          {item.eps_exists ? "EPS 10" : "Missing"}
                        </span>
                      </div>
                    </div>

                    {/* Title & Category */}
                    <div className="col-span-4 space-y-2">
                      <div>
                        <div className="flex justify-between text-[10px] text-[#9E8B88] mb-0.5">
                          <span>Title</span>
                          <span>{draft.Title.length}/70</span>
                        </div>
                        <input
                          type="text"
                          maxLength={70}
                          value={draft.Title}
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [item.Filename]: { ...draft, Title: e.target.value },
                            }))
                          }
                          className="w-full rounded-lg bg-[#000000] border border-[#3D120A] focus:border-[#FF9A00] px-2.5 py-1.5 text-xs text-white focus:outline-none"
                        />
                      </div>

                      <div>
                        <label className="block text-[10px] text-[#9E8B88] mb-0.5">
                          Category
                        </label>
                        <select
                          value={draft.Category}
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [item.Filename]: {
                                ...draft,
                                Category: Number(e.target.value),
                              },
                            }))
                          }
                          className="w-full rounded-lg bg-[#000000] border border-[#3D120A] focus:border-[#FF9A00] px-2.5 py-1.5 text-xs text-white focus:outline-none"
                        >
                          {ADOBE_STOCK_CATEGORIES.map((cat) => (
                            <option
                              key={cat.id}
                              value={cat.id}
                              className="bg-[#000000] text-white"
                            >
                              {cat.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>

                    {/* Keywords */}
                    <div className="col-span-5">
                      <div className="flex justify-between text-[10px] text-[#9E8B88] mb-0.5">
                        <span>Keywords</span>
                        <span>{kwCount} terms</span>
                      </div>
                      <textarea
                        rows={3}
                        value={draft.Keywords}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [item.Filename]: { ...draft, Keywords: e.target.value },
                          }))
                        }
                        className="w-full rounded-lg bg-[#000000] border border-[#3D120A] focus:border-[#FF9A00] px-2.5 py-1.5 text-xs text-[#E5DAD8] leading-snug focus:outline-none"
                      />
                    </div>

                    {/* Row Actions */}
                    <div className="col-span-1 flex flex-col gap-1.5 pt-3.5">
                      <button
                        type="button"
                        onClick={() => handleSaveRow(item.Filename)}
                        disabled={!isDirty || savingRow[item.Filename]}
                        title="Save changes"
                        className={`w-full py-1.5 rounded-lg text-xs font-bold flex items-center justify-center transition ${
                          savedToast[item.Filename] || isDirty
                            ? "bg-[#FF9A00] text-[#000000] hover:bg-[#FFB033]"
                            : "bg-[#000000] border border-[#330000] text-[#5C4B48] cursor-not-allowed"
                        }`}
                      >
                        <i
                          className={`fa-solid ${
                            savedToast[item.Filename] ? "fa-check" : "fa-floppy-disk"
                          }`}
                        />
                      </button>

                      <button
                        type="button"
                        onClick={() => handleDeleteRow(item.Filename)}
                        title="Delete asset"
                        className="w-full py-1.5 rounded-lg bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs text-red-400 flex items-center justify-center transition"
                      >
                        <i className="fa-solid fa-trash" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </main>
      )}

      {/* Compact Status Footer */}
      <footer className="h-7 shrink-0 bg-[#000000] border-t border-[#330000] px-4 flex items-center justify-between text-[11px] text-[#9E8B88]">
        <span>
          {settings.trace_mode === "MONO"
            ? "Black & White Trace • White Ignored • EPS 10"
            : "Color Trace • White Background Removed • EPS 10"}
        </span>
        <span>
          Created &amp; Engineered by{" "}
          <strong className="text-[#FF9A00] font-semibold">Alip Saefulloh</strong>
        </span>
      </footer>

      {/* Reset Confirmation Modal */}
      {showResetConfirm && (
        <div className="fixed inset-0 z-50 bg-black/85 flex items-center justify-center p-4">
          <div className="w-full max-w-sm rounded-xl bg-[#000000] border border-[#330000] p-5 text-center space-y-4">
            <div className="w-11 h-11 rounded-lg bg-[#330000] border border-[#FF9A00]/50 text-[#FF9A00] flex items-center justify-center mx-auto">
              <i className="fa-solid fa-rotate-left text-lg" />
            </div>
            <div className="space-y-1">
              <h3 className="font-bold text-sm text-white">Reset Workspace?</h3>
              <p className="text-xs text-[#B8A7A4] leading-relaxed">
                All input images, output EPS files, and generated metadata inside the app will be cleared. Files saved in your Downloads folder remain untouched.
              </p>
            </div>
            <div className="grid grid-cols-2 gap-2.5 pt-1">
              <button
                type="button"
                onClick={() => setShowResetConfirm(false)}
                disabled={isResetting}
                className="py-2 rounded-lg bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs font-medium text-white transition"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={confirmClearWorkspace}
                disabled={isResetting}
                className="py-2 rounded-lg bg-red-600 hover:bg-red-700 text-xs font-bold text-white transition disabled:opacity-50"
              >
                {isResetting ? "Resetting..." : "Yes, Reset"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Settings Modal */}
      {showSettings && (
        <div className="fixed inset-0 z-50 bg-black/85 flex items-center justify-center p-4">
          <div className="w-full max-w-lg rounded-xl bg-[#000000] border border-[#330000] p-5 space-y-4">
            <div className="flex items-center justify-between border-b border-[#330000] pb-3">
              <h3 className="font-bold text-sm text-white flex items-center gap-2">
                <i className="fa-solid fa-sliders text-[#FF9A00]" />
                <span>Application Settings</span>
              </h3>
              <button
                type="button"
                onClick={() => setShowSettings(false)}
                className="w-7 h-7 rounded-lg bg-[#000000] border border-[#330000] text-[#B8A7A4] hover:text-white flex items-center justify-center text-xs"
              >
                <i className="fa-solid fa-xmark" />
              </button>
            </div>

            {/* Illustrator Path */}
            <div>
              <label className="block text-xs font-semibold text-[#D6C7C4] mb-1.5">
                Adobe Illustrator.exe Path
              </label>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={editAiPath}
                  onChange={(e) => setEditAiPath(e.target.value)}
                  placeholder="C:\Program Files\Adobe\Adobe Illustrator...\Illustrator.exe"
                  className="flex-1 rounded-lg bg-[#000000] border border-[#3D120A] focus:border-[#FF9A00] px-3 py-2 text-xs text-white focus:outline-none"
                />
                <button
                  type="button"
                  onClick={handleDetectAi}
                  disabled={detectingAi}
                  className="px-3 py-2 rounded-lg bg-[#330000] hover:bg-[#4A0808] border border-[#59150C] text-xs font-semibold text-[#FF9A00] flex items-center gap-1.5 shrink-0 transition"
                >
                  <i
                    className={`fa-solid ${
                      detectingAi ? "fa-spinner fa-spin" : "fa-magnifying-glass"
                    }`}
                  />
                  <span>Detect</span>
                </button>
              </div>
            </div>

            {/* Vector Trace Mode */}
         <div>
           <label className="block text-xs font-semibold text-[#D6C7C4] mb-1.5">
             Vector Trace Mode
           </label>
           <div className="grid grid-cols-2 gap-2.5">
             <button
               type="button"
               onClick={() => setEditTraceMode("COLOR")}
               className={`p-3 rounded-lg border text-left transition ${
                 editTraceMode === "COLOR"
                   ? "bg-[#330000] border-[#FF9A00] text-white"
                   : "bg-[#000000] border-[#330000] hover:border-[#59150C] text-[#B8A7A4]"
               }`}
             >
               <div className="flex items-center justify-between text-xs font-bold">
                 <span className="flex items-center gap-1.5">
                   <i className="fa-solid fa-palette text-[#FF9A00]" />
                   <span>Color Trace</span>
                 </span>
                 {editTraceMode === "COLOR" && (
                   <i className="fa-solid fa-circle-check text-[#FF9A00]" />
                 )}
               </div>
               <p className="text-[11px] text-[#9E8B88] mt-1">
                 Solid flat palette • White removed
               </p>
             </button>

             <button
               type="button"
               onClick={() => setEditTraceMode("MONO")}
               className={`p-3 rounded-lg border text-left transition ${
                 editTraceMode === "MONO"
                   ? "bg-[#330000] border-[#FF9A00] text-white"
                   : "bg-[#000000] border-[#330000] hover:border-[#59150C] text-[#B8A7A4]"
               }`}
             >
               <div className="flex items-center justify-between text-xs font-bold">
                 <span className="flex items-center gap-1.5">
                   <i className="fa-solid fa-circle-half-stroke text-[#FF9A00]" />
                   <span>Black &amp; White</span>
                 </span>
                 {editTraceMode === "MONO" && (
                   <i className="fa-solid fa-circle-check text-[#FF9A00]" />
                 )}
               </div>
               <p className="text-[11px] text-[#9E8B88] mt-1">
                 Pure black ink • White ignored
               </p>
             </button>
           </div>
         </div>

            {/* Gemini API Keys */}
            <div>
              <label className="block text-xs font-semibold text-[#D6C7C4] mb-1.5">
                Gemini API Keys ({editKeys.length} active)
              </label>
              <div className="flex gap-2 mb-2">
                <input
                  type="password"
                  value={keyInput}
                  onChange={(e) => setKeyInput(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleAddKey()}
                  placeholder="Paste AIzaSy... (comma-separated supported)"
                  className="flex-1 rounded-lg bg-[#000000] border border-[#3D120A] focus:border-[#FF9A00] px-3 py-2 text-xs text-white focus:outline-none"
                />
                <button
                  type="button"
                  onClick={handleAddKey}
                  className="px-3.5 py-2 rounded-lg bg-[#330000] hover:bg-[#4A0808] border border-[#59150C] text-xs font-semibold text-[#FF9A00] flex items-center gap-1.5 transition"
                >
                  <i className="fa-solid fa-plus" />
                  <span>Add</span>
                </button>
              </div>

              <div className="max-h-32 overflow-y-auto space-y-1.5">
                {editKeys.length === 0 ? (
                  <p className="text-xs text-[#7D6B68]">
                    No API keys saved yet.
                  </p>
                ) : (
                  editKeys.map((k, idx) => (
                    <div
                      key={k}
                      className="px-3 py-1.5 rounded-lg bg-[#000000] border border-[#330000] flex items-center justify-between text-xs text-[#D6C7C4]"
                    >
                      <span>
                        Key #{idx + 1} • {k.slice(0, 8)}••••{k.slice(-4)}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setEditKeys((prev) => prev.filter((item) => item !== k))
                        }
                        className="text-red-400 hover:text-red-300"
                      >
                        <i className="fa-solid fa-trash" />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-[#330000]">
              <button
                type="button"
                onClick={() => setShowSettings(false)}
                className="px-4 py-2 rounded-lg bg-[#000000] hover:bg-[#330000] border border-[#330000] text-xs font-medium text-white transition"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleSaveSettings}
                disabled={savingSettings}
                className="px-5 py-2 rounded-lg bg-[#FF9A00] hover:bg-[#FFB033] text-[#000000] text-xs font-bold transition"
              >
                {savingSettings ? "Saving..." : "Save Settings"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Notification Popup Modal */}
      {popup && (
        <div className="fixed inset-0 z-50 bg-black/85 flex items-center justify-center p-4">
          <div className="w-full max-w-sm rounded-xl bg-[#000000] border border-[#330000] p-5 text-center space-y-4">
            <div className="w-12 h-12 rounded-lg bg-[#330000] border border-[#FF9A00]/60 text-[#FF9A00] flex items-center justify-center mx-auto">
              <i className="fa-solid fa-circle-check text-xl" />
            </div>
            <div className="space-y-1">
              <h3 className="font-bold text-sm text-white">{popup.title}</h3>
              <p className="text-xs text-[#B8A7A4] leading-relaxed break-words">
                {popup.description}
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                const shouldSwitch = popup.goToResults;
                setPopup(null);
                if (shouldSwitch) {
                  setActivePage("results");
                }
              }}
              className="w-full py-2 rounded-lg bg-[#FF9A00] hover:bg-[#FFB033] text-[#000000] text-xs font-bold transition"
            >
              OK
            </button>
          </div>
        </div>
      )}

      {/* About & Credits Modal */}
      {showAbout && (
        <div className="fixed inset-0 z-50 bg-black/85 flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-xl bg-[#000000] border border-[#330000] p-5 space-y-4">
            <div className="flex items-center justify-between border-b border-[#330000] pb-3">
              <div className="flex items-center gap-2.5">
                <img
                  src="/logo.png"
                  alt="TracePilot"
                  className="w-8 h-8 object-contain shrink-0"
                />
                <div>
                  <h3 className="font-bold text-sm text-white leading-tight">
                    TracePilot
                  </h3>
                  <span className="text-[11px] font-semibold text-[#FF9A00]">
                    Version 2.0 • Desktop Edition
                  </span>
                </div>
              </div>

              <button
                type="button"
                onClick={() => setShowAbout(false)}
                className="w-7 h-7 rounded-lg bg-[#000000] border border-[#330000] text-[#B8A7A4] hover:text-white flex items-center justify-center text-xs"
              >
                <i className="fa-solid fa-xmark" />
              </button>
            </div>

            <p className="text-xs text-[#D6C7C4] leading-relaxed">
              Automated desktop workflow for solid-color quantization, Adobe Illustrator EPS 10 vector tracing, and Gemini AI commercial SEO metadata generation.
            </p>

            <div className="rounded-lg bg-[#000000] border border-[#330000] p-3.5 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[#9E8B88]">Created &amp; Engineered by</span>
                <span className="font-bold text-[#FF9A00]">Alip Saefulloh</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#9E8B88]">Role</span>
                <span className="text-white font-medium">Full-Stack Web Developer</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#9E8B88]">Portfolio</span>
                <span className="text-[#D6C7C4] font-medium">aleeverse.ct.ws</span>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {[
                "Python",
                "FastAPI",
                "PyWebView",
                "React",
                "TypeScript",
                "Tailwind CSS",
                "Gemini AI",
              ].map((tech) => (
                <span
                  key={tech}
                  className="px-2 py-0.5 rounded bg-[#330000] border border-[#4D120A] text-[10px] font-medium text-[#FF9A00]"
                >
                  {tech}
                </span>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setShowAbout(false)}
              className="w-full py-2 rounded-lg bg-[#FF9A00] hover:bg-[#FFB033] text-[#000000] text-xs font-bold transition"
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}