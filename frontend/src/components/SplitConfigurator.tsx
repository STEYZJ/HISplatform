import { useMemo } from "react";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { validateRatioInputs } from "@/lib/params";
import type { DatasetVersion } from "@/types";

export type SplitMode = "auto" | "existing" | "ratio" | "fixed" | "manual";
type Counts = { train: string; val: string; test: string };

const MODE_HINTS: Record<SplitMode, string> = {
  auto: "按数据集的默认协议自动创建划分",
  existing: "使用已经保存的划分",
  ratio: "按每个类别的样本比例划分",
  fixed: "每个类别取固定数量的训练和验证样本",
  manual: "逐类填写训练、验证、测试数量",
};

export interface SplitSelection {
  mode: SplitMode;
  splitId: string;
  ratios: Counts;
  fixed: Counts;
  manual: Record<string, Counts>;
}

// oxlint-disable-next-line react/only-export-components -- split selection helpers are exported alongside the configurator for pages and tests
export function emptySplitSelection(): SplitSelection {
  return {
    mode: "auto",
    splitId: "",
    ratios: { train: "10", val: "10", test: "80" },
    fixed: { train: "20", val: "10", test: "" },
    manual: {},
  };
}

// oxlint-disable-next-line react/only-export-components -- split selection helpers are exported alongside the configurator for pages and tests
export function splitConfigPayload(
  selection: SplitSelection,
  classTotals: Record<string, number> = {},
): Record<string, unknown> | undefined {
  if (selection.mode === "auto" || selection.mode === "existing") return undefined;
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

export function SplitConfigurator({
  version,
  multiple = false,
  selection,
  onChange,
}: {
  version: DatasetVersion;
  multiple?: boolean;
  selection: SplitSelection;
  onChange: (next: SplitSelection) => void;
}) {
  const update = (patch: Partial<SplitSelection>) => onChange({ ...selection, ...patch });
  const updateCount = (group: "ratios" | "fixed", key: keyof Counts, value: string) => {
    onChange({ ...selection, [group]: { ...selection[group], [key]: value } });
  };
  const classTotals = useMemo(() => version.class_counts || {}, [version.class_counts]);
  const classNames = version.class_names;
  const classRows = useMemo(() => {
    const ids = Object.keys(classTotals).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
    if (ids.length) {
      return ids.map((classId) => ({
        classId,
        name: classNames[classId - 1] ?? `类别 ${classId}`,
        total: classTotals[String(classId)] ?? 0,
      }));
    }
    return classNames.map((name, index) => ({ classId: index + 1, name, total: 0 }));
  }, [classTotals, classNames]);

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
    const patch: Partial<SplitSelection> = { mode };
    if (mode === "manual") patch.manual = { ...manualDefaults(), ...selection.manual };
    update(patch);
  };

  const ratioValidation = selection.mode === "ratio"
    ? validateRatioInputs(selection.ratios.train, selection.ratios.val, selection.ratios.test)
    : null;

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
        </Select>
        {!multiple && selection.mode === "existing" ? (
          <Select label="已有划分" selectedKey={selection.splitId || (version.splits[0] ? String(version.splits[0].id) : "")} onSelectionChange={(key) => update({ splitId: String(key) })}>
            {version.splits.map((split) => <SelectItem key={split.id} id={String(split.id)}>{split.name}</SelectItem>)}
          </Select>
        ) : (
          <div className="flex h-[60px] items-end">
            <p className="flex h-9 w-full items-center rounded-2lg bg-background-primary-default px-3 text-caption-1-medium text-text-tertiary">
              {MODE_HINTS[selection.mode]}
            </p>
          </div>
        )}
      </div>

      {selection.mode === "ratio" && (
        <div className="flex flex-col gap-2">
          <div className="grid gap-3 sm:grid-cols-3">
            <Input label="训练集 %" type="number" min={0} max={100} step={0.01} value={selection.ratios.train} onChange={(value) => updateCount("ratios", "train", value)} />
            <Input label="验证集 %" type="number" min={0} max={100} step={0.01} value={selection.ratios.val} onChange={(value) => updateCount("ratios", "val", value)} />
            <Input label="测试集 %" type="number" min={0} max={100} step={0.01} value={selection.ratios.test} onChange={(value) => updateCount("ratios", "test", value)} />
          </div>
          {ratioValidation && ratioValidation.errors.length > 0 && (
            <p className="text-caption-1-medium text-status-rose-text">{ratioValidation.errors.join("；")}</p>
          )}
        </div>
      )}

      {selection.mode === "fixed" && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Input label="每类训练样本" type="number" min={1} step={1} value={selection.fixed.train} onChange={(value) => updateCount("fixed", "train", value)} />
          <Input label="每类验证样本" type="number" min={0} step={1} value={selection.fixed.val} onChange={(value) => updateCount("fixed", "val", value)} />
          <Input label="每类测试样本" type="number" min={0} step={1} value={selection.fixed.test} onChange={(value) => updateCount("fixed", "test", value)} placeholder="留空表示剩余" />
        </div>
      )}

      {!multiple && selection.mode === "manual" && (
        <div className="flex flex-col gap-2">
          <Table
            aria-label="手动每类划分"
            size="sm"
            className="min-w-[640px] table-fixed"
            containerClassName="w-full overflow-x-auto rounded-xl border border-separator-border"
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
                          aria-label={`${row.name} ${{ train: "训练", val: "验证", test: "测试" }[split]}`}
                          size="small"
                          type="number"
                          min={0}
                          step={1}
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
    </div>
  );
}
