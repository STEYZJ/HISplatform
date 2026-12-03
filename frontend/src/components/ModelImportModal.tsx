import { useRef, useState } from "react";
import { PackageOpen, UploadCloud } from "lucide-react";
import { toast } from "sonner";
import { uploadModelPackage } from "../api/client";
import type { ModelInfo } from "../types";
import { Modal, Progress, Spinner } from "./ui";

export function ModelImportModal({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported: (model: ModelInfo) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState(0);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const submit = async () => {
    if (!file) return;
    setLoading(true);
    setProgress(0);
    try {
      const model = await uploadModelPackage(file, setProgress);
      toast.success("模型包已导入", { description: `${model.name} · ${model.slug}` });
      onImported(model);
      setFile(null);
      setProgress(0);
      onClose();
    } catch (error) {
      toast.error("模型包导入失败", { description: (error as Error).message });
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="导入模型包">
      <div className="space-y-4">
        <div className="rounded-xl border border-cyan/20 bg-cyan/5 p-3 text-[11px] leading-5 text-slate-300">
          模型包是一个 <span className="mono text-cyan-200">.zip</span>，根目录包含
          <span className="mono text-cyan-200"> adapter.yaml</span> 和模型代码。平台会安全解压到本地
          <span className="mono text-cyan-200"> var/model_packages/</span>，按清单登记为外部适配器。
          自动生成清单的智能适配将在后续接入 agent。
        </div>
        <div
          className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-line bg-panel2/30 px-5 py-10 text-center transition hover:border-cyan/40"
          onClick={() => inputRef.current?.click()}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            const dropped = event.dataTransfer.files?.[0];
            if (dropped) setFile(dropped);
          }}
        >
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-line bg-panel text-cyan-300">
            <PackageOpen size={22} />
          </div>
          <div className="text-sm font-medium text-slate-200">
            {file ? file.name : "拖拽模型包到这里，或点击选择"}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            {file ? `${(file.size / 1024 / 1024).toFixed(1)} MB` : "zip · 最大 1GB · 需要 adapter.yaml"}
          </div>
          <input
            ref={inputRef}
            type="file"
            accept=".zip"
            className="hidden"
            onChange={(event) => setFile(event.target.files?.[0] || null)}
          />
        </div>
        {loading && (
          <div className="space-y-2">
            <div className="flex justify-between text-[11px] text-slate-400">
              <span>上传并登记中…</span>
              <span className="mono">{progress}%</span>
            </div>
            <Progress value={progress} />
          </div>
        )}
        <div className="flex justify-end gap-2 border-t border-line/60 pt-4">
          <button className="btn" onClick={onClose} disabled={loading}>
            取消
          </button>
          <button className="btn btn-primary" onClick={submit} disabled={!file || loading}>
            {loading ? <Spinner className="h-3.5 w-3.5" /> : <UploadCloud size={15} />}
            导入模型包
          </button>
        </div>
      </div>
    </Modal>
  );
}
