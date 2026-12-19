import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { RiDatabase2Line, RiRefreshLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { api, MAX_UPLOAD_BYTES, UPLOAD_LIMIT_LABEL, toast, uploadDataset } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState, ErrorState, StatusChip, Surface } from "@/src/components/ui";
import { formatDate } from "@/lib/format";

export default function DatasetsPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [query, setQuery] = useState("");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [ingesting, setIngesting] = useState(false);
  const { data, isLoading, isError, error, refetch } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const filtered = useMemo(
    () => (data || []).filter((item) => `${item.name} ${item.slug}`.toLowerCase().includes(query.toLowerCase())),
    [data, query],
  );

  const ingest = async () => {
    if (!window.confirm("扫描源数据目录并入库全部数据集？已有数据集会跳过。")) return;
    setIngesting(true);
    try {
      const result = await api.ingestDatasets();
      toast(`扫描完成，新增 ${result.results.filter((item) => item.status === "ok").length} 个数据集`);
      queryClient.invalidateQueries();
    } catch (error) {
      toast(`扫描失败：${(error as Error).message}`);
    } finally {
      setIngesting(false);
    }
  };

  return (
    <AppFrame
      title="数据集"
      eyebrow="数据集"
      actions={canEdit ? (
        <>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={ingest} disabled={ingesting}>
            {ingesting ? "扫描中…" : "扫描源目录"}
          </Button>
          <Button leadingIcon={RiUploadCloud2Line} onClick={() => setUploadOpen(true)}>上传数据集</Button>
        </>
      ) : undefined}
    >
      <Surface className="flex flex-wrap items-end gap-3">
        <Input
          aria-label="搜索数据集"
          placeholder="搜索数据集名称或 slug"
          className="min-w-[260px] flex-1"
          value={query}
          onChange={(value) => setQuery(value)}
          leadingIcon={RiSearchLine}
        />
        <span className="ms-auto text-body-regular text-text-tertiary"><span className="font-mono text-text-primary">{filtered.length}</span> 个数据集</span>
      </Surface>

      {isError ? (
        <Surface>
          <ErrorState title="加载数据集失败" error={error} onRetry={() => refetch()} />
        </Surface>
      ) : isLoading ? (
        <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">加载数据集…</div></Surface>
      ) : filtered.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((dataset) => (
            <Link key={dataset.id} to={`/datasets/${dataset.id}`} className="block min-w-0">
              <Surface className="h-full overflow-hidden p-0 transition hover:bg-background-secondary-hover">
                <div className="relative aspect-[16/9] overflow-hidden bg-background-primary-default">
                  {dataset.latest_version?.preview_rgb_url ? (
                    <img src={dataset.latest_version.preview_rgb_url} alt={dataset.name} className="size-full object-cover" />
                  ) : (
                    <div className="flex size-full items-center justify-center text-foreground-icon-secondary"><RiDatabase2Line className="size-8" /></div>
                  )}
                  <div className="absolute left-3 top-3 flex gap-1">
                    <StatusChip domain="dataset_status" status={dataset.latest_version?.status || "ready"} />
                  </div>
                </div>
                <div className="flex flex-col gap-3 p-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="truncate text-title-3-semibold text-text-primary">{dataset.name}</div>
                      <div className="truncate font-mono text-caption-2-regular text-text-tertiary">{dataset.slug}</div>
                    </div>
                    <div className="text-right">
                      <div className="font-mono text-title-2-medium text-text-primary">{dataset.latest_version?.classes ?? "—"}</div>
                      <div className="text-caption-2-medium text-text-tertiary">类别</div>
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {[
                      ["形状", dataset.latest_version?.shape?.join("×") || "—"],
                      ["波段", String(dataset.latest_version?.bands ?? "—")],
                      ["划分", String(dataset.latest_version?.splits.length ?? 0)],
                    ].map(([label, value]) => (
                      <div key={label} className="rounded-lg bg-background-primary-default px-2 py-1.5 text-center">
                        <div className="truncate font-mono text-caption-1-medium text-text-primary">{value}</div>
                        <div className="text-caption-2-medium text-text-tertiary">{label}</div>
                      </div>
                    ))}
                  </div>
                  <div className="flex items-center justify-between text-caption-2-regular text-text-tertiary">
                    <span>{dataset.latest_version?.labeled_pixels?.toLocaleString()} 标注像素</span>
                    <span>发布于 {formatDate(dataset.created_at)}</span>
                  </div>
                </div>
              </Surface>
            </Link>
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<RiDatabase2Line className="size-6" />}
          title={query ? "没有匹配的数据集" : "还没有数据集"}
          description="扫描源目录或上传 .mat / .npy / .tif 数据集，也可上传压缩包。"
          action={canEdit ? <Button leadingIcon={RiUploadCloud2Line} onClick={() => setUploadOpen(true)}>上传数据集</Button> : undefined}
        />
      )}

      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} onDone={() => queryClient.invalidateQueries()} />
    </AppFrame>
  );
}

const DATASET_UPLOAD_ACCEPT =
  ".mat,.npy,.npz,.tif,.tiff,.hdr,.img,.txt,.csv,.json,.zip,.tar,.gz,.tgz,.bz2,.tbz2,.xz,.txz";

const ARCHIVE_PATTERN = /\.(zip|tar|tar\.gz|tgz|tar\.bz2|tbz2|tar\.xz|txz)$/i;

function formatFileSize(bytes: number) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function UploadDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState(0);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const archiveCount = files.filter((file) => ARCHIVE_PATTERN.test(file.name)).length;

  const submit = async () => {
    if (!name.trim() || !files.length) {
      toast("请填写名称并选择文件");
      return;
    }
    const oversized = files.find((file) => file.size > MAX_UPLOAD_BYTES);
    if (oversized) {
      toast(`文件 ${oversized.name} 超过 ${UPLOAD_LIMIT_LABEL} 上限`);
      return;
    }
    setLoading(true);
    try {
      await uploadDataset(name.trim(), "", files, setProgress);
      toast("数据集已入库");
      onDone();
      onClose();
      setName("");
      setFiles([]);
      setProgress(0);
    } catch (error) {
      toast(`上传失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal isOpen={open} onOpenChange={(value) => { if (!value) onClose(); }} size="lg">
      <ModalHeader title="上传数据集" description="支持 .mat、.npy、.npz、.tif 和官方 split 掩膜，也支持 .zip / .tar.gz 等压缩包；平台自动解压并识别 cube 与 GT。" />
      <ModalBody className="flex flex-col gap-4">
        <Input label="数据集名称" placeholder="例如 WHU-Hi-HanChuan" value={name} onChange={setName} />
        <button
          type="button"
          className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-separator-border bg-background-primary-default px-6 py-10 text-center outline-none transition hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          onClick={() => inputRef.current?.click()}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => { event.preventDefault(); setFiles(Array.from(event.dataTransfer.files)); }}
        >
          <RiUploadCloud2Line className="mb-2 size-7 text-accent-400" />
          <span className="text-body-large-medium text-text-primary">拖拽文件到这里，或点击选择</span>
          <span className="mt-1 text-body-regular text-text-tertiary">可多选 cube、GT、split 文件，也可直接拖入压缩包</span>
          <input ref={inputRef} type="file" accept={DATASET_UPLOAD_ACCEPT} multiple className="hidden" onChange={(event) => setFiles(Array.from(event.target.files || []))} />
        </button>
        {files.length > 0 && (
          <div className="flex flex-col gap-1 rounded-xl bg-background-primary-default p-3">
            {files.map((file) => (
              <div key={file.name} className="flex justify-between gap-3 text-caption-1-medium">
                <span className="truncate text-text-secondary">{file.name}</span>
                <span className="shrink-0 font-mono text-text-tertiary">{formatFileSize(file.size)}</span>
              </div>
            ))}
            {archiveCount > 0 && (
              <div className="mt-1 text-caption-2-regular text-text-tertiary">
                {archiveCount} 个压缩包将在上传后自动解压，并识别其中的 cube 与 GT（单个最大 {UPLOAD_LIMIT_LABEL}）。
              </div>
            )}
          </div>
        )}
        {loading && <div className="text-body-regular text-text-tertiary">上传中… {progress}%</div>}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose} disabled={loading}>取消</Button>
        <Button onClick={submit} disabled={loading}>上传并入库</Button>
      </ModalFooter>
    </Modal>
  );
}
