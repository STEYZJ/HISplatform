import { useRef, useState } from "react";
import { RiFilePdf2Line, RiFileZipLine, RiUploadCloud2Line } from "@remixicon/react";
import { inspectPaper, uploadPaper, uploadPaperArchive, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { formatBytes } from "@/lib/format";
import { PAPER_STATUS_OPTIONS } from "@/src/components/papers/meta";
import type { PaperStatus } from "@/types";

const ARCHIVE_PATTERN = /\.(zip|tar|tar\.gz|tgz|tar\.bz2|tbz2|tar\.xz|txz)$/i;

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
  const [inspecting, setInspecting] = useState(false);
  const [autoFilled, setAutoFilled] = useState(false);
  const [autoEnrich, setAutoEnrich] = useState(true);
  const inputRef = useRef<HTMLInputElement>(null);

  const isArchive = Boolean(file && ARCHIVE_PATTERN.test(file.name));

  const reset = () => {
    setFile(null);
    setTitle("");
    setAuthors("");
    setVenue("");
    setYear("");
    setTags("");
    setStatus("unread");
    setProgress(0);
    setInspecting(false);
    setAutoFilled(false);
  };

  const chooseFile = (next: File | undefined) => {
    if (!next) return;
    const pdfFile = next.name.toLowerCase().endsWith(".pdf");
    const archiveFile = ARCHIVE_PATTERN.test(next.name);
    if (!pdfFile && !archiveFile) {
      toast("请选择 PDF 或 .zip / .tar 压缩包");
      return;
    }
    setFile(next);
    setProgress(0);
    setAutoFilled(false);
    if (archiveFile) {
      setTitle("");
      setAuthors("");
      setVenue("");
      setYear("");
      setInspecting(false);
      return;
    }
    setInspecting(true);
    inspectPaper(next)
      .then((meta) => {
        setTitle((current) => (current.trim() ? current : meta.title || ""));
        setAuthors((current) => (current.trim() ? current : meta.authors || ""));
        setVenue((current) => (current.trim() ? current : meta.venue || ""));
        setYear((current) => (current.trim() ? current : meta.year ? String(meta.year) : ""));
        setAutoFilled(Boolean(meta.title || meta.authors || meta.venue || meta.year));
      })
      .catch(() => {
        setTitle((current) => (
          current.trim() ? current : next.name.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ").trim()
        ));
      })
      .finally(() => setInspecting(false));
  };

  const submit = async () => {
    if (!file) {
      toast("请选择 PDF 或压缩包");
      return;
    }
    if (inspecting) {
      toast("正在识别 PDF 信息，请稍候");
      return;
    }
    setLoading(true);
    setProgress(0);
    try {
      if (isArchive) {
        const result = await uploadPaperArchive({ file, status, tags }, setProgress);
        const parts = [`已导入 ${result.imported} 篇`];
        if (result.skipped) parts.push(`跳过 ${result.skipped} 篇重复`);
        toast(parts.join("，"));
        if (result.errors.length) toast(`有 ${result.errors.length} 个文件导入失败`);
      } else {
        await uploadPaper({ file, title, authors, venue, year, tags, status, auto_enrich: autoEnrich }, setProgress);
        toast("论文已加入论文库");
      }
      onDone();
      onClose();
      reset();
    } catch (error) {
      const message = (error as Error).message;
      toast(message.includes("已在库中") ? `${message}，未重复添加` : `上传失败：${message}`);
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
        description="支持单个 PDF，或包含多篇 PDF 的 ZIP / TAR 压缩包；标题、作者、期刊、年份和 DOI 会自动识别。"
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
            {file ? "点击可重新选择文件" : "拖拽 PDF 或压缩包到这里，或点击选择"}
          </span>
          <span className="mt-1 text-body-regular text-text-tertiary">
            {file ? formatBytes(file.size) : "单个 PDF 最大 200 MB，压缩包最大 1 GB"}
          </span>
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,.zip,.tar,.tar.gz,.tgz,.tar.bz2,.tbz2,.tar.xz,.txz,application/pdf,application/zip,application/x-tar,application/gzip"
            className="hidden"
            onChange={(event) => chooseFile(event.target.files?.[0])}
          />
        </button>

        {file && (
          <div className="flex items-center gap-2 rounded-xl bg-background-primary-default px-3 py-2 text-caption-1-medium text-text-secondary">
            {isArchive ? (
              <RiFileZipLine className="size-4 shrink-0 text-status-yellow-text" />
            ) : (
              <RiFilePdf2Line className="size-4 shrink-0 text-status-rose-text" />
            )}
            <span className="min-w-0 flex-1 truncate">{file.name}</span>
            <span className="shrink-0 font-mono text-text-tertiary">{formatBytes(file.size)}</span>
          </div>
        )}

        {isArchive ? (
          <div className="rounded-xl bg-background-primary-default p-3 text-body-regular text-text-secondary">
            将自动解压并识别压缩包内每篇 PDF 的标题、作者、期刊、年份和 DOI；同名或同标题论文会自动跳过。
          </div>
        ) : (
          <>
            {inspecting ? (
              <div className="text-caption-1-medium text-text-tertiary">正在识别 PDF 信息…</div>
            ) : autoFilled ? (
              <div className="text-caption-1-medium text-text-tertiary">已从 PDF 自动识别标题、作者、期刊和年份，可修改。</div>
            ) : null}
            <Input label="标题" placeholder="留空则自动识别" value={title} onChange={setTitle} />
            <Input label="作者" placeholder="用逗号分隔" value={authors} onChange={setAuthors} />
            <div className="grid gap-3 sm:grid-cols-2">
              <Input label="期刊 / 会议" placeholder="例如 IEEE TGRS" value={venue} onChange={setVenue} />
              <Input label="年份" placeholder="例如 2024" inputMode="numeric" value={year} onChange={setYear} />
            </div>
          </>
        )}

        {!isArchive && (
          <Checkbox
            size="sm"
            isSelected={autoEnrich}
            onChange={setAutoEnrich}
          >
            联网补全 DOI、摘要、期刊和分区（Crossref / arXiv，只用空白字段）
          </Checkbox>
        )}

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
        <Button onClick={submit} disabled={loading || !file || inspecting}>
          {loading ? "上传中…" : isArchive ? "解压并入库" : "上传并入库"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
