import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { RiAddLine, RiDatabase2Line, RiRefreshLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { api, toast, uploadDataset } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { formatDate } from "@/lib/format";
import type { Dataset } from "@/types";

export default function DatasetsPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [query, setQuery] = useState("");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [ingesting, setIngesting] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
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

      {isLoading ? (
        <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">加载数据集…</div></Surface>
      ) : filtered.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((dataset) => (
            <Link key={dataset.id} to={`/datasets/${dataset.id}`} className="group block min-w-0">
              <Surface className="h-full overflow-hidden p-0 transition hover:ring-1 hover:ring-border-secondary">
                <div className="relative aspect-[16/9] overflow-hidden bg-background-primary-default">
                  {dataset.latest_version?.preview_rgb_url ? (
                    <img src={dataset.latest_version.preview_rgb_url} alt={dataset.name} className="size-full object-cover transition duration-300 group-hover:scale-[1.02]" />
                  ) : (
                    <div className="flex size-full items-center justify-center text-foreground-icon-secondary"><RiDatabase2Line className="size-8" /></div>
                  )}
                  <div className="absolute left-3 top-3 flex gap-1">
                    <StatusChip status={dataset.latest_version?.status || "ready"} />
                  </div>
                  <div className="absolute right-3 top-3 flex gap-1">
                    <Chip variant="caption" color="neutral">v{dataset.latest_version?.version ?? 1}</Chip>
                    {dataset.builtin && <Chip variant="caption" color="blue">内置</Chip>}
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
                    <span>{formatDate(dataset.updated_at)}</span>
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
          description="扫描源目录或上传 .mat / .npy / .tif 数据集。"
          action={<Button leadingIcon={RiUploadCloud2Line} onClick={() => setUploadOpen(true)}>上传数据集</Button>}
        />
      )}

      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} onDone={() => queryClient.invalidateQueries()} />
    </AppFrame>
  );
}

function UploadDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState(0);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const submit = async () => {
    if (!name.trim() || !files.length) {
      toast("请填写名称并选择文件");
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
      <ModalHeader title="上传数据集" description="支持 .mat、.npy、.npz、.tif 和官方 split 掩膜；平台自动识别 cube 与 GT。" />
      <ModalBody className="flex flex-col gap-4">
        <Input label="数据集名称" placeholder="例如 WHU-Hi-HanChuan" value={name} onChange={setName} />
        <button
          type="button"
          className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-border-secondary bg-background-primary-default px-6 py-10 text-center outline-none hover:bg-background-primary-hover"
          onClick={() => inputRef.current?.click()}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => { event.preventDefault(); setFiles(Array.from(event.dataTransfer.files)); }}
        >
          <RiUploadCloud2Line className="mb-2 size-7 text-accent-400" />
          <span className="text-body-large-medium text-text-primary">拖拽文件到这里，或点击选择</span>
          <span className="mt-1 text-body-regular text-text-tertiary">可多选 cube、GT、split 文件</span>
          <input ref={inputRef} type="file" multiple className="hidden" onChange={(event) => setFiles(Array.from(event.target.files || []))} />
        </button>
        {files.length > 0 && (
          <div className="flex flex-col gap-1 rounded-xl bg-background-primary-default p-3">
            {files.map((file) => (
              <div key={file.name} className="flex justify-between gap-3 text-caption-1-medium">
                <span className="truncate text-text-secondary">{file.name}</span>
                <span className="shrink-0 font-mono text-text-tertiary">{(file.size / 1024 / 1024).toFixed(1)} MB</span>
              </div>
            ))}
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
