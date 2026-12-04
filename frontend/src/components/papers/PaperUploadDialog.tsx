import { useRef, useState } from "react";
import { RiFilePdf2Line, RiUploadCloud2Line } from "@remixicon/react";
import { uploadPaper, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { formatBytes } from "@/lib/format";
import { PAPER_STATUS_OPTIONS } from "@/src/components/papers/meta";
import type { PaperStatus } from "@/types";

export function PaperUploadDialog({
  open,
  onClose,
  onDone,
}: {
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [authors, setAuthors] = useState("");
  const [venue, setVenue] = useState("");
  const [year, setYear] = useState("");
  const [tags, setTags] = useState("");
  const [status, setStatus] = useState<PaperStatus>("unread");
  const [progress, setProgress] = useState(0);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const reset = () => {
    setFile(null);
    setTitle("");
    setAuthors("");
    setVenue("");
    setYear("");
    setTags("");
    setStatus("unread");
    setProgress(0);
  };

  const chooseFile = (next: File | undefined) => {
    if (!next) return;
    if (!next.name.toLowerCase().endsWith(".pdf")) {
      toast("请选择 PDF 文件");
      return;
    }
    setFile(next);
    if (!title.trim()) {
      setTitle(next.name.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ").trim());
    }
  };

  const submit = async () => {
    if (!file) {
      toast("请选择 PDF 文件");
      return;
    }
    setLoading(true);
    setProgress(0);
    try {
      await uploadPaper(
        { file, title, authors, venue, year, tags, status },
        setProgress,
      );
      toast("论文已加入论文库");
      onDone();
      onClose();
      reset();
    } catch (error) {
      toast(`上传失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      isOpen={open}
      onOpenChange={(value) => { if (!value && !loading) onClose(); }}
      size="lg"
    >
      <ModalHeader
        title="上传论文"
        description="支持 PDF。标题、期刊、年份和标签都可以稍后修改。"
      />
      <ModalBody className="flex flex-col gap-4">
        <button
          type="button"
          className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-border-secondary bg-background-primary-default px-6 py-9 text-center outline-none transition hover:bg-background-secondary-hover"
          onClick={() => inputRef.current?.click()}
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            chooseFile(event.dataTransfer.files[0]);
          }}
        >
          <RiUploadCloud2Line className="mb-2 size-7 text-accent-400" />
          <span className="text-body-large-medium text-text-primary">
            {file ? file.name : "拖拽 PDF 到这里，或点击选择"}
          </span>
          <span className="mt-1 text-body-regular text-text-tertiary">
            {file ? formatBytes(file.size) : "单个 PDF，最大 200 MB"}
          </span>
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            className="hidden"
            onChange={(event) => chooseFile(event.target.files?.[0])}
          />
        </button>

        {file && (
          <div className="flex items-center gap-2 rounded-xl bg-background-primary-default px-3 py-2 text-caption-1-medium text-text-secondary">
            <RiFilePdf2Line className="size-4 shrink-0 text-status-rose-text" />
            <span className="min-w-0 flex-1 truncate">{file.name}</span>
            <span className="shrink-0 font-mono text-text-tertiary">{formatBytes(file.size)}</span>
          </div>
        )}

        <Input label="标题" placeholder="留空则使用文件名" value={title} onChange={setTitle} />
        <Input label="作者" placeholder="用逗号分隔" value={authors} onChange={setAuthors} />

        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="期刊 / 会议" placeholder="例如 IEEE TGRS" value={venue} onChange={setVenue} />
          <Input label="年份" placeholder="例如 2024" inputMode="numeric" value={year} onChange={setYear} />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="标签" placeholder="用逗号分隔，例如 HSI, Transformer" value={tags} onChange={setTags} />
          <Select
            label="阅读状态"
            selectedKey={status}
            onSelectionChange={(key) => setStatus(String(key) as PaperStatus)}
          >
            {PAPER_STATUS_OPTIONS.map((option) => (
              <SelectItem key={option.id} id={option.id}>{option.label}</SelectItem>
            ))}
          </Select>
        </div>

        {loading && (
          <div className="text-body-regular text-text-tertiary">上传中… {progress}%</div>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose} disabled={loading}>取消</Button>
        <Button onClick={submit} disabled={loading || !file}>
          {loading ? "上传中…" : "上传并入库"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
