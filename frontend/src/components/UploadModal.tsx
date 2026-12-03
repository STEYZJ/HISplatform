import { useEffect, useRef, useState } from "react";
import { UploadCloud } from "lucide-react";
import { toast } from "sonner";
import { uploadDataset } from "../api/client";
import type { Dataset } from "../types";
import { Modal, Progress, Spinner } from "./ui";

export function UploadModal({
  open,
  onClose,
  onUploaded,
  initialFiles,
}: {
  open: boolean;
  onClose: () => void;
  onUploaded: (dataset: Dataset) => void;
  initialFiles?: File[];
}) {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState(0);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open && initialFiles?.length) setFiles(initialFiles);
  }, [open, initialFiles]);

  const submit = async () => {
    if (!name.trim()) {
      toast.error("请填写数据集名称");
      return;
    }
    if (!files.length) {
      toast.error("请选择文件");
      return;
    }
    setLoading(true);
    setProgress(0);
    try {
      const dataset = await uploadDataset(name.trim(), slug.trim(), files, setProgress);
      toast.success("数据集已入库", { description: `${dataset.name} · ${dataset.latest_version?.classes ?? 0} 类` });
      onUploaded(dataset);
      onClose();
      setName("");
      setSlug("");
      setFiles([]);
      setProgress(0);
    } catch (error) {
      toast.error("上传失败", { description: (error as Error).message });
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="上传数据集">
      <div className="space-y-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label className="label">数据集名称 *</label>
            <input className="input" value={name} onChange={(event) => setName(event.target.value)} placeholder="例如 WHU-Hi-HanChuan" />
          </div>
          <div>
            <label className="label">Slug（可选）</label>
            <input className="input" value={slug} onChange={(event) => setSlug(event.target.value)} placeholder="自动生成" />
          </div>
        </div>
        <div>
          <label className="label">数据文件</label>
          <div
            className="flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed border-line bg-panel2/40 px-4 py-8 text-center transition hover:border-cyan/40"
            onClick={() => inputRef.current?.click()}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault();
              setFiles(Array.from(event.dataTransfer.files));
            }}
          >
            <UploadCloud size={22} className="mb-2 text-slate-500" />
            <div className="text-sm text-slate-300">点击选择或拖入 cube / GT / split 文件</div>
            <div className="mt-1 text-[11px] text-slate-500">支持 .mat、.npy、.npz、.tif/.tiff、官方 split 掩膜</div>
            <input
              ref={inputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(event) => setFiles(Array.from(event.target.files || []))}
            />
          </div>
          {files.length > 0 && (
            <div className="mt-2 space-y-1 rounded-lg border border-line/60 bg-panel2/30 p-2">
              {files.map((file) => (
                <div key={file.name} className="flex items-center justify-between text-[11px]">
                  <span className="truncate text-slate-300">{file.name}</span>
                  <span className="mono text-slate-500">{(file.size / 1024 / 1024).toFixed(1)} MB</span>
                </div>
              ))}
            </div>
          )}
        </div>
        {loading && (
          <div className="space-y-2">
            <div className="flex justify-between text-[11px] text-slate-400">
              <span>上传并解析中…</span>
              <span className="mono">{progress}%</span>
            </div>
            <Progress value={progress} />
          </div>
        )}
        <div className="flex justify-end gap-2 border-t border-line/60 pt-4">
          <button className="btn" onClick={onClose} disabled={loading}>
            取消
          </button>
          <button className="btn btn-primary" onClick={submit} disabled={loading}>
            {loading && <Spinner className="h-3.5 w-3.5" />}
            上传并入库
          </button>
        </div>
      </div>
    </Modal>
  );
}
