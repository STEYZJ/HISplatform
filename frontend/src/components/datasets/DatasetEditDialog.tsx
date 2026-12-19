import { useState } from "react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import type { Dataset } from "@/types";

function classNamesToInput(dataset: Dataset): string {
  const names = (dataset.latest_version?.class_names?.length ? dataset.latest_version.class_names : dataset.class_names) || [];
  return names.join("\n");
}

function parseClassNames(value: string): string[] {
  return value
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function DatasetEditDialog({
  open,
  dataset,
  onClose,
  onSaved,
}: {
  open: boolean;
  dataset: Dataset;
  onClose: () => void;
  onSaved: (updated: Dataset) => void;
}) {
  const [name, setName] = useState(dataset.name);
  const [description, setDescription] = useState(dataset.description || "");
  const [notes, setNotes] = useState(dataset.notes || "");
  const [patchSize, setPatchSize] = useState(String(dataset.default_patch_size ?? 13));
  const [classNames, setClassNames] = useState(() => classNamesToInput(dataset));
  const [syncedDataset, setSyncedDataset] = useState(dataset);
  const [busy, setBusy] = useState(false);

  if (syncedDataset !== dataset) {
    setSyncedDataset(dataset);
    setName(dataset.name);
    setDescription(dataset.description || "");
    setNotes(dataset.notes || "");
    setPatchSize(String(dataset.default_patch_size ?? 13));
    setClassNames(classNamesToInput(dataset));
  }

  const expectedClasses = dataset.latest_version?.classes ?? null;
  const parsedClassNames = parseClassNames(classNames);
  const classCountError = expectedClasses && parsedClassNames.length !== expectedClasses
    ? `需要 ${expectedClasses} 个类别名称，当前 ${parsedClassNames.length} 个`
    : null;

  const submit = async () => {
    if (busy) return;
    if (!name.trim()) {
      toast("数据集名称不能为空");
      return;
    }
    const patch = Number(patchSize);
    if (!Number.isInteger(patch) || patch < 1 || patch > 127) {
      toast("默认切片大小需为 1–127 的整数");
      return;
    }
    if (!parsedClassNames.length) {
      toast("请填写类别名称（每行一个）");
      return;
    }
    if (classCountError) {
      toast(classCountError);
      return;
    }
    setBusy(true);
    try {
      const updated = await api.patchDataset(dataset.id, {
        name: name.trim(),
        description,
        notes,
        default_patch_size: patch,
        class_names: parsedClassNames,
      });
      toast("数据集信息已保存");
      onSaved(updated);
      onClose();
    } catch (error) {
      toast.error(`保存失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal isOpen={open} onOpenChange={(value) => { if (!value && !busy) onClose(); }} size="lg">
      <ModalHeader title="编辑数据集" description={`${dataset.slug} · 修改名称、说明、默认切片和类别名称。`} />
      <ModalBody className="flex flex-col gap-4">
        <Input label="数据集名称" value={name} onChange={setName} isDisabled={busy} />
        <Textarea label="描述" rows={2} value={description} onChange={setDescription} isDisabled={busy} />
        <Textarea label="备注" rows={3} value={notes} onChange={setNotes} isDisabled={busy} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input
            label="默认切片大小"
            type="number"
            min={1}
            max={127}
            step={1}
            value={patchSize}
            onChange={setPatchSize}
            hint="原生模型训练默认使用的 patch size（1–127）"
            isDisabled={busy}
          />
          <div className="rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
            类别名称会同步到最新版本；请保持顺序与类别 ID 一致。
          </div>
        </div>
        <Textarea
          label="类别名称"
          rows={Math.max(4, Math.min(12, parsedClassNames.length || 4))}
          value={classNames}
          onChange={setClassNames}
          hint={classCountError ?? (expectedClasses ? `每行一个，共 ${expectedClasses} 个类别` : "每行一个类别名称")}
          isInvalid={Boolean(classCountError)}
          isDisabled={busy}
        />
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose} disabled={busy}>取消</Button>
        <Button onClick={() => void submit()} disabled={busy || !name.trim() || Boolean(classCountError)}>
          {busy ? "保存中…" : "保存"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
