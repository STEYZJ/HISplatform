import { useState } from "react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Textarea } from "@/components/base/textarea/textarea";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { PAPER_PARTITION_OPTIONS, PAPER_STATUS_OPTIONS, parseTagsInput, tagsToInput } from "@/src/components/papers/meta";
import type { Paper, PaperStatus } from "@/types";

export function PaperEditDialog({
  open,
  paper,
  onClose,
  onDone,
}: {
  open: boolean;
  paper: Paper | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const [title, setTitle] = useState(paper?.title ?? "");
  const [authors, setAuthors] = useState(paper?.authors ?? "");
  const [venue, setVenue] = useState(paper?.venue ?? "");
  const [year, setYear] = useState(paper?.year ? String(paper.year) : "");
  const [doi, setDoi] = useState(paper?.doi ?? "");
  const [url, setUrl] = useState(paper?.url ?? "");
  const [tags, setTags] = useState(tagsToInput(paper?.tags));
  const [status, setStatus] = useState<PaperStatus>(paper?.status ?? "unread");
  const [partition, setPartition] = useState(paper?.partition ?? "");
  const [partitionTouched, setPartitionTouched] = useState(false);
  const [abstract, setAbstract] = useState(paper?.abstract ?? "");
  const [notes, setNotes] = useState(paper?.notes ?? "");
  const [loading, setLoading] = useState(false);

  const submit = async () => {
    if (!paper) return;
    if (!title.trim()) {
      toast("标题不能为空");
      return;
    }
    const trimmedYear = year.trim();
    if (trimmedYear && !/^\d{4}$/.test(trimmedYear)) {
      toast("年份需为四位数字");
      return;
    }
    setLoading(true);
    try {
      const payload: Record<string, unknown> = {
        title: title.trim(),
        authors,
        venue,
        year: trimmedYear ? Number(trimmedYear) : null,
        doi,
        url,
        abstract,
        notes,
        status,
        tags: parseTagsInput(tags),
      };
      if (partitionTouched) payload.partition = partition;
      await api.updatePaper(paper.id, payload);
      toast("论文信息已保存");
      onDone();
      onClose();
    } catch (error) {
      toast(`保存失败：${(error as Error).message}`);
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
      <ModalHeader title="编辑论文信息" description="修改元数据、标签和阅读状态。" />
      <ModalBody className="flex flex-col gap-4">
        <Input label="标题" value={title} onChange={setTitle} />
        <Input label="作者" placeholder="用逗号分隔" value={authors} onChange={setAuthors} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="期刊 / 会议" value={venue} onChange={setVenue} />
          <Input label="年份" inputMode="numeric" value={year} onChange={setYear} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="DOI" placeholder="例如 10.1109/TGRS.2024.xxxx" value={doi} onChange={setDoi} />
          <Input label="链接" placeholder="https://…" value={url} onChange={setUrl} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="标签" placeholder="用逗号分隔" value={tags} onChange={setTags} />
          <Select
            label="分区"
            selectedKey={partition || "none"}
            onSelectionChange={(key) => {
              setPartition(String(key) === "none" ? "" : String(key));
              setPartitionTouched(true);
            }}
          >
            {PAPER_PARTITION_OPTIONS.map((option) => (
              <SelectItem key={option.id} id={option.id}>{option.label}</SelectItem>
            ))}
          </Select>
        </div>
        <Select
          label="阅读状态"
          selectedKey={status}
          onSelectionChange={(key) => setStatus(String(key) as PaperStatus)}
        >
          {PAPER_STATUS_OPTIONS.map((option) => (
            <SelectItem key={option.id} id={option.id}>{option.label}</SelectItem>
          ))}
        </Select>
        <Textarea label="摘要" rows={3} value={abstract} onChange={setAbstract} />
        <Textarea label="备注" rows={3} value={notes} onChange={setNotes} />
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose} disabled={loading}>取消</Button>
        <Button onClick={submit} disabled={loading}>{loading ? "保存中…" : "保存"}</Button>
      </ModalFooter>
    </Modal>
  );
}
