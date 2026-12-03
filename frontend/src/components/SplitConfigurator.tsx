import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RiSave3Line } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import type { DatasetVersion } from "@/types";

export type SplitMode = "auto" | "existing" | "preset" | "ratio" | "fixed" | "manual";
type Counts = { train: string; val: string; test: string };

export interface SplitSelection {
  mode: SplitMode;
  splitId: string;
  presetId: string;
  presetConfig: Record<string, unknown>;
  ratios: Counts;
  fixed: Counts;
  manual: Record<string, Counts>;
}

export function emptySplitSelection(): SplitSelection {
  return {
    mode: "auto",
    splitId: "",
    presetId: "",
    presetConfig: {},
    ratios: { train: "10", val: "10", test: "80" },
    fixed: { train: "20", val: "10", test: "" },
    manual: {},
  };
}

export function splitConfigPayload(
  selection: SplitSelection,
  classTotals: Record<string, number> = {},
): Record<string, unknown> | undefined {
  if (selection.mode === "auto" || selection.mode === "existing") return undefined;
  if (selection.mode === "preset") return selection.presetConfig;
  if (selection.mode === "ratio") {
    return {
      method: "ratio",
      train_ratio: Number(selection.ratios.train) / 100,
      val_ratio: Number(selection.ratios.val) / 100,
      test_ratio: Number(selection.ratios.test) / 100,
    };
  }
  if (selection.mode === "fixed") {
    return {
      method: "fixed_count",
      train_count_per_class: Number(selection.fixed.train) || 20,
      val_count_per_class: Number(selection.fixed.val) || 0,
      ...(selection.fixed.test ? { test_count_per_class: Number(selection.fixed.test) } : {}),
    };
  }
  const train: Record<string, number> = {};
  const val: Record<string, number> = {};
  const test: Record<string, number> = {};
  Object.entries(selection.manual).forEach(([classId, counts]) => {
    const trainCount = Number(counts.train) || 0;
    const valCount = Number(counts.val) || 0;
    const total = classTotals[classId];
    const testCount = counts.test === ""
      ? Math.max(0, (total ?? 0) - trainCount - valCount)
      : Number(counts.test) || 0;
    train[classId] = trainCount;
    val[classId] = valCount;
    test[classId] = testCount;
  });
  return { method: "manual_counts", train_counts: train, val_counts: val, test_counts: test };
}

const MODE_LABELS: Record<SplitMode, string> = {
  auto: "自动默认",
  existing: "已有划分",
  preset: "预设",
  ratio: "百分比",
  fixed: "每类固定数量",
  manual: "手动每类",
};

export function SplitConfigurator({
  version,
  datasetSlugs,
  multiple = false,
  modelId,
  modelName,
  selection,
  onChange,
}: {
  version: DatasetVersion;
  datasetSlugs: string[];
  multiple?: boolean;
  modelId: number | null;
  modelName: string;
  selection: SplitSelection;
  onChange: (next: SplitSelection) => void;
}) {
  const queryClient = useQueryClient();
  const [presetName, setPresetName] = useState("");
  const [saving, setSaving] = useState(false);
  const primarySlug = datasetSlugs[0] || "";
  const { data: presets } = useQuery({
    queryKey: ["split-presets", multiple ? "multiple" : primarySlug, modelId],
    queryFn: () => api.splitPresets(multiple
      ? { model_id: modelId || undefined }
      : { dataset_slug: primarySlug || undefined, model_id: modelId || undefined }),
  });
  const availablePresets = useMemo(
    () => (presets?.items || []).filter((preset) => !multiple || (preset.dataset_slug == null && preset.class_counts.length === 0)),
    [presets, multiple],
  );
  const update = (patch: Partial<SplitSelection>) => onChange({ ...selection, ...patch });
  const updateCount = (group: "ratios" | "fixed", key: keyof Counts, value: string) => {
    onChange({ ...selection, [group]: { ...selection[group], [key]: value } });
  };
  const classTotals = version.class_counts || {};
  const classRows = useMemo(() => {
    const ids = Object.keys(classTotals).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
    if (ids.length) {
      return ids.map((classId) => ({
        classId,
        name: version.class_names[classId - 1] ?? `Class ${classId}`,
        total: classTotals[String(classId)] ?? 0,
      }));
    }
    return version.class_names.map((name, index) => ({ classId: index + 1, name, total: 0 }));
  }, [version, classTotals]);

  const manualDefaults = () => {
    const entries: Record<string, Counts> = {};
    classRows.forEach(({ classId, total }) => {
      const train = Math.max(1, Math.min(20, total > 0 ? total - 1 : 20));
      const val = Math.max(0, Math.min(10, total > 0 ? total - train : 0));
      entries[String(classId)] = { train: String(train), val: String(val), test: "" };
    });
    return entries;
  };

  const changeMode = (mode: SplitMode) => {
    if (multiple && (mode === "existing" || mode === "manual")) return;
    const patch: Partial<SplitSelection> = { mode, presetId: "", presetConfig: {} };
    if (mode === "manual") patch.manual = { ...manualDefaults(), ...selection.manual };
    update(patch);
  };

  const applyPreset = (presetId: string) => {
    if (presetId === "none") {
      onChange({ ...selection, mode: "auto", presetId: "", presetConfig: {} });
      return;
    }
    const preset = availablePresets.find((item) => String(item.id) === presetId);
    if (!preset) return;
    if (multiple && (preset.method === "reference" || preset.class_counts.length)) return;
    const config: Record<string, unknown> = { method: preset.method, seed: preset.seed };
    if (preset.train_ratio != null) config.train_ratio = preset.train_ratio;
    if (preset.val_ratio != null) config.val_ratio = preset.val_ratio;
    if (preset.test_ratio != null) config.test_ratio = preset.test_ratio;
    if (preset.train_count_per_class != null) config.train_count_per_class = preset.train_count_per_class;
    if (preset.val_count_per_class != null) config.val_count_per_class = preset.val_count_per_class;
    if (preset.test_count_per_class != null) config.test_count_per_class = preset.test_count_per_class;
    if (preset.class_counts.length) {
      const manual: Record<string, Counts> = { ...manualDefaults() };
      preset.class_counts.forEach((item) => {
        manual[String(item.class_id)] = manual[String(item.class_id)] || { train: "0", val: "0", test: "0" };
        manual[String(item.class_id)][item.split as keyof Counts] = String(item.count);
      });
      onChange({ ...selection, mode: "manual", presetId, presetConfig: config, manual });
      return;
    }
    if (preset.method === "reference") {
      onChange({ ...selection, mode: "preset", presetId, presetConfig: { method: "reference" } });
    } else if (preset.method === "ratio") {
      onChange({
        ...selection,
        mode: "ratio",
        presetId,
        presetConfig: config,
        ratios: {
          train: String(Math.round((preset.train_ratio ?? 0.1) * 100)),
          val: String(Math.round((preset.val_ratio ?? 0) * 100)),
          test: String(Math.round((preset.test_ratio ?? 0.8) * 100)),
        },
      });
    } else {
      onChange({
        ...selection,
        mode: "fixed",
        presetId,
        presetConfig: config,
        fixed: {
          train: String(preset.train_count_per_class ?? 20),
          val: String(preset.val_count_per_class ?? 0),
          test: preset.test_count_per_class == null ? "" : String(preset.test_count_per_class),
        },
      });
    }
  };

  const savePreset = async () => {
    const config = splitConfigPayload(selection, classTotals);
    if (!config) {
      toast("自动或已有划分不需要保存预设");
      return;
    }
    const name = presetName.trim() || `${modelName || "通用"} · ${MODE_LABELS[selection.mode]}`;
    const payload: Record<string, unknown> = {
      name,
      method: config.method,
      scope: modelId ? "model" : "custom",
      dataset_slug: multiple ? null : primarySlug || null,
      model_id: modelId,
      seed: 42,
      ...config,
    };
    if (selection.mode === "manual") {
      const trainCounts = (config.train_counts || {}) as Record<string, number>;
      const valCounts = (config.val_counts || {}) as Record<string, number>;
      const testCounts = (config.test_counts || {}) as Record<string, number>;
      payload.class_counts = Object.keys(trainCounts).flatMap((classId) => [
        { class_id: Number(classId), split: "train", count: trainCounts[classId] },
        { class_id: Number(classId), split: "val", count: valCounts[classId] ?? 0 },
        { class_id: Number(classId), split: "test", count: testCounts[classId] ?? 0 },
      ]);
    }
    setSaving(true);
    try {
      await api.createSplitPreset(payload);
      toast("划分预设已保存");
      setPresetName("");
      queryClient.invalidateQueries({ queryKey: ["split-presets"] });
    } catch (error) {
      toast(`保存失败：${(error as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const manualSummary = classRows.reduce((summary, row) => {
    const counts = selection.manual[String(row.classId)] || { train: "0", val: "0", test: "0" };
    const train = Number(counts.train) || 0;
    const val = Number(counts.val) || 0;
    const test = counts.test === ""
      ? Math.max(0, row.total - train - val)
      : Number(counts.test) || 0;
    return {
      train: summary.train + train,
      val: summary.val + val,
      test: summary.test + test,
    };
  }, { train: 0, val: 0, test: 0 });

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Select label="预设" selectedKey={selection.presetId || "none"} onSelectionChange={(key) => applyPreset(String(key))}>
          <SelectItem id="none">不使用预设</SelectItem>
          {availablePresets.map((preset) => (
            <SelectItem key={preset.id} id={String(preset.id)}>{preset.name}</SelectItem>
          ))}
        </Select>
        <Select
          label="划分方式"
          selectedKey={selection.mode}
          onSelectionChange={(key) => changeMode(String(key) as SplitMode)}
        >
          <SelectItem id="auto">自动默认</SelectItem>
          {!multiple && <SelectItem id="existing">已有划分</SelectItem>}
          <SelectItem id="ratio">百分比</SelectItem>
          <SelectItem id="fixed">每类固定数量</SelectItem>
          {!multiple && <SelectItem id="manual">手动每类</SelectItem>}
          {selection.mode === "preset" && <SelectItem id="preset">预设</SelectItem>}
        </Select>
      </div>

      {!multiple && selection.mode === "existing" && (
        <Select label="已有划分" selectedKey={selection.splitId || (version.splits[0] ? String(version.splits[0].id) : "")} onSelectionChange={(key) => update({ splitId: String(key) })}>
          {version.splits.map((split) => <SelectItem key={split.id} id={String(split.id)}>{split.name}</SelectItem>)}
        </Select>
      )}

      {selection.mode === "preset" && (
        <div className="rounded-xl bg-background-primary-default px-3 py-2 text-caption-1-medium text-text-tertiary">
          使用预设：{availablePresets.find((item) => String(item.id) === selection.presetId)?.name || "自定义预设"}
        </div>
      )}

      {selection.mode === "ratio" && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Input label="训练集 %" type="number" value={selection.ratios.train} onChange={(value) => updateCount("ratios", "train", value)} />
          <Input label="验证集 %" type="number" value={selection.ratios.val} onChange={(value) => updateCount("ratios", "val", value)} />
          <Input label="测试集 %" type="number" value={selection.ratios.test} onChange={(value) => updateCount("ratios", "test", value)} />
        </div>
      )}

      {selection.mode === "fixed" && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Input label="每类训练样本" type="number" value={selection.fixed.train} onChange={(value) => updateCount("fixed", "train", value)} />
          <Input label="每类验证样本" type="number" value={selection.fixed.val} onChange={(value) => updateCount("fixed", "val", value)} />
          <Input label="每类测试样本" type="number" value={selection.fixed.test} onChange={(value) => updateCount("fixed", "test", value)} placeholder="留空表示剩余" />
        </div>
      )}

      {!multiple && selection.mode === "manual" && (
        <div className="flex flex-col gap-2">
          <Table
            aria-label="手动每类划分"
            size="sm"
            className="min-w-[640px] table-fixed"
            containerClassName="w-full overflow-x-auto rounded-xl border border-border-secondary"
          >
            <TableHeader>
              <TableColumn isRowHeader className="w-[46%]">类别</TableColumn>
              <TableColumn className="w-[18%]">训练</TableColumn>
              <TableColumn className="w-[18%]">验证</TableColumn>
              <TableColumn className="w-[18%]">测试</TableColumn>
            </TableHeader>
            <TableBody>
              {classRows.map((row) => {
                const counts = selection.manual[String(row.classId)] || { train: "0", val: "0", test: "0" };
                const trainCount = Number(counts.train) || 0;
                const valCount = Number(counts.val) || 0;
                const testCount = counts.test === ""
                  ? Math.max(0, row.total - trainCount - valCount)
                  : Number(counts.test) || 0;
                const remaining = Math.max(0, row.total - trainCount - valCount - testCount);
                return (
                  <TableRow key={row.classId} id={String(row.classId)}>
                    <TableCell>
                      <div className="text-body-medium text-text-primary">{row.classId} · {row.name}</div>
                      <div className="text-caption-2-regular text-text-tertiary">
                        总数 {row.total || "—"} · {counts.test === ""
                          ? `测试剩余 ${Math.max(0, row.total - trainCount - valCount)}`
                          : `未分配 ${remaining}`}
                      </div>
                    </TableCell>
                    {(["train", "val", "test"] as const).map((split) => (
                      <TableCell key={split}>
                        <Input
                          aria-label={`${row.name} ${split}`}
                          size="small"
                          type="number"
                          value={counts[split]}
                          placeholder={split === "test" ? "剩余" : undefined}
                          onChange={(value) => {
                            const next = { ...selection.manual, [String(row.classId)]: { ...counts, [split]: value } };
                            update({ manual: next });
                          }}
                        />
                      </TableCell>
                    ))}
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-caption-1-medium text-text-tertiary">
            <span>共 {classRows.length} 类，类别名称已自动填入</span>
            <span className="font-mono">
              训练 {manualSummary.train} · 验证 {manualSummary.val} · 测试 {manualSummary.test}
            </span>
          </div>
          <p className="text-caption-2-regular text-text-tertiary">测试集留空表示该类剩余样本；三类合计不能超过该类像素总数。</p>
        </div>
      )}

      {(selection.mode === "ratio" || selection.mode === "fixed" || selection.mode === "manual") && (
        <div className="flex flex-wrap items-end gap-2 rounded-xl bg-background-primary-default p-3">
          <Input label="预设名称" value={presetName} onChange={setPresetName} placeholder={modelId ? `${modelName} · ${MODE_LABELS[selection.mode]}` : `通用 · ${MODE_LABELS[selection.mode]}`} className="min-w-[240px] flex-1" />
          <Button variant="secondary" leadingIcon={RiSave3Line} onClick={savePreset} disabled={saving}>{saving ? "保存中…" : "保存为预设"}</Button>
        </div>
      )}
    </div>
  );
}
