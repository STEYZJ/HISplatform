import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Plus, RefreshCw, Search, Upload } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { UploadModal } from "../components/UploadModal";
import { Chip, EmptyState, PageHeader, Panel, Spinner, StatusBadge } from "../components/ui";
import { formatDate } from "../lib/format";

export default function DatasetsPage() {
  const queryClient = useQueryClient();
  const [uploadOpen, setUploadOpen] = useState(false);
  const [droppedFiles, setDroppedFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const [ingesting, setIngesting] = useState(false);
  const [query, setQuery] = useState("");
  const { data, isLoading } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const filtered = useMemo(
    () =>
      (data || []).filter((item) =>
        `${item.name} ${item.slug}`.toLowerCase().includes(query.trim().toLowerCase()),
      ),
    [data, query],
  );

  const ingest = async () => {
    if (!window.confirm("扫描源数据目录并入库全部数据集？已有数据集会跳过。")) return;
    setIngesting(true);
    try {
      const result = await api.ingestDatasets();
      const ok = result.results.filter((item) => item.status === "ok").length;
      toast.success("入库完成", { description: `新增 ${ok} 个数据集` });
      queryClient.invalidateQueries();
    } catch (error) {
      toast.error("入库失败", { description: (error as Error).message });
    } finally {
      setIngesting(false);
    }
  };

  return (
    <div
      className="fade-in relative space-y-5"
      onDragEnter={(event) => {
        event.preventDefault();
        if (event.dataTransfer.types.includes("Files")) {
          dragDepth.current += 1;
          setDragging(true);
        }
      }}
      onDragOver={(event) => event.preventDefault()}
      onDragLeave={(event) => {
        event.preventDefault();
        dragDepth.current = Math.max(0, dragDepth.current - 1);
        if (dragDepth.current === 0) setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        const files = Array.from(event.dataTransfer.files || []);
        if (files.length) {
          setDroppedFiles(files);
          setUploadOpen(true);
        }
      }}
    >
      {dragging && (
        <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-ink/80 p-6 backdrop-blur-sm">
          <div className="flex w-full max-w-xl flex-col items-center rounded-3xl border-2 border-dashed border-cyan/60 bg-panel/95 px-8 py-14 text-center shadow-2xl">
            <Upload size={34} className="mb-4 text-cyan-300" />
            <div className="text-lg font-semibold text-white">松开鼠标，导入数据集</div>
            <div className="mt-2 text-sm text-slate-400">支持 .mat / .npy / .npz / .tif / 官方 split 掩膜，自动识别 cube 与 GT</div>
          </div>
        </div>
      )}
      <PageHeader
        eyebrow="Datasets"
        title="数据集"
        subtitle="所有数据集文件都保存在对象存储中；页面只展示元数据、预览和 split 索引。"
        actions={
          <>
            <button className="btn" onClick={ingest} disabled={ingesting}>
              {ingesting ? <Spinner className="h-3.5 w-3.5" /> : <RefreshCw size={15} />}
              扫描源目录
            </button>
            <button className="btn btn-primary" onClick={() => setUploadOpen(true)}>
              <Upload size={15} /> 上传数据集
            </button>
          </>
        }
      />

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative max-w-md flex-1">
          <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            className="input pl-9"
            placeholder="搜索数据集名称或 slug"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="flex items-center gap-2 text-[11px] text-slate-500">
          <span className="mono tabular text-slate-300">{filtered.length}</span>
          <span>个数据集</span>
        </div>
      </div>

      {isLoading ? (
        <div className="flex h-40 items-center justify-center gap-2 text-sm text-slate-500">
          <Spinner /> 加载数据集…
        </div>
      ) : filtered.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {filtered.map((dataset) => {
            const latest = dataset.latest_version;
            return (
              <Link key={dataset.id} to={`/datasets/${dataset.id}`} className="group">
                <Panel className="h-full overflow-hidden transition group-hover:border-cyan/30 group-hover:shadow-[0_0_30px_rgba(34,211,238,0.08)]">
                  <div className="relative aspect-[16/9] overflow-hidden border-b border-line/60 bg-black/40">
                    {latest?.preview_rgb_url ? (
                      <img
                        src={latest.preview_rgb_url}
                        alt={dataset.name}
                        className="h-full w-full object-cover transition duration-500 group-hover:scale-[1.04]"
                      />
                    ) : (
                      <div className="flex h-full items-center justify-center text-slate-600">
                        <Database size={26} />
                      </div>
                    )}
                    <div className="absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-[#070c18] to-transparent" />
                    <div className="absolute left-3 top-3">
                      {latest && <StatusBadge status={latest.status} />}
                    </div>
                    <div className="absolute bottom-2 right-3 flex gap-1">
                      <Chip tone="slate">v{latest?.version ?? 1}</Chip>
                      {dataset.builtin && <Chip tone="cyan">内置</Chip>}
                    </div>
                  </div>
                  <div className="p-4">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold text-slate-100">{dataset.name}</div>
                        <div className="mono mt-0.5 text-[10px] text-slate-500">{dataset.slug}</div>
                      </div>
                      <div className="text-right">
                        <div className="mono text-lg font-semibold text-cyan-200">{latest?.classes ?? "—"}</div>
                        <div className="text-[9px] uppercase tracking-wider text-slate-500">classes</div>
                      </div>
                    </div>
                    <div className="mt-3 grid grid-cols-3 gap-1.5 text-center">
                      <div className="rounded-lg border border-line/50 bg-panel2/40 px-1 py-1.5">
                        <div className="mono text-[11px] text-slate-200">{latest?.shape?.join("×") || "—"}</div>
                        <div className="text-[9px] text-slate-500">shape</div>
                      </div>
                      <div className="rounded-lg border border-line/50 bg-panel2/40 px-1 py-1.5">
                        <div className="mono text-[11px] text-slate-200">{latest?.bands ?? "—"}</div>
                        <div className="text-[9px] text-slate-500">bands</div>
                      </div>
                      <div className="rounded-lg border border-line/50 bg-panel2/40 px-1 py-1.5">
                        <div className="mono text-[11px] text-slate-200">{latest?.splits.length ?? 0}</div>
                        <div className="text-[9px] text-slate-500">splits</div>
                      </div>
                    </div>
                    <div className="mt-3 flex items-center justify-between text-[10px] text-slate-500">
                      <span>{latest?.labeled_pixels?.toLocaleString()} labeled</span>
                      <span>{formatDate(dataset.updated_at)}</span>
                    </div>
                  </div>
                </Panel>
              </Link>
            );
          })}
        </div>
      ) : (
        <EmptyState
          icon={<Database size={22} />}
          title={query ? "没有匹配的数据集" : "还没有数据集"}
          description={query ? "尝试换一个关键词。" : "可以从源目录批量入库，或上传 .mat/.npy/.tif 文件。"}
          action={
            !query ? (
              <div className="flex gap-2">
                <button className="btn" onClick={ingest}>
                  从源目录入库
                </button>
                <button className="btn btn-primary" onClick={() => setUploadOpen(true)}>
                  <Plus size={14} /> 上传
                </button>
              </div>
            ) : null
          }
        />
      )}

      <UploadModal
        open={uploadOpen}
        onClose={() => {
          setUploadOpen(false);
          setDroppedFiles([]);
        }}
        onUploaded={() => queryClient.invalidateQueries({ queryKey: ["datasets"] })}
        initialFiles={droppedFiles}
      />
    </div>
  );
}
