import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { parseDate } from "@internationalized/date";
import { RiRefreshLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { DatePicker } from "@/components/base/date-picker/date-picker";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";

export interface ModelAssetFilterState {
  baseModel: string;
  datasetId: string;
  stage: string;
  dateFrom: string;
  dateTo: string;
  q: string;
}

export const EMPTY_MODEL_ASSET_FILTERS: ModelAssetFilterState = {
  baseModel: "",
  datasetId: "",
  stage: "",
  dateFrom: "",
  dateTo: "",
  q: "",
};

export function modelAssetFilterParams(filters: ModelAssetFilterState) {
  return {
    base_model: filters.baseModel || undefined,
    dataset_id: filters.datasetId || undefined,
    stage: filters.stage || undefined,
    date_from: filters.dateFrom || undefined,
    date_to: filters.dateTo || undefined,
    q: filters.q || undefined,
  };
}

export function ModelAssetFilterBar({
  filters,
  onChange,
}: {
  filters: ModelAssetFilterState;
  onChange: (next: ModelAssetFilterState) => void;
}) {
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const baseModels = useMemo(() => {
    const names = new Set((models.data || []).map((model) => model.base_model || model.name));
    return [...names].sort((a, b) => a.localeCompare(b));
  }, [models.data]);
  const update = (patch: Partial<ModelAssetFilterState>) => onChange({ ...filters, ...patch });

  return (
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
      <Select
        label="基模型"
        selectedKey={filters.baseModel || "all"}
        onSelectionChange={(key) => update({ baseModel: String(key) === "all" ? "" : String(key) })}
      >
        <SelectItem id="all">全部模型</SelectItem>
        {baseModels.map((name) => <SelectItem key={name} id={name}>{name}</SelectItem>)}
      </Select>
      <Select
        label="数据集"
        selectedKey={filters.datasetId || "all"}
        onSelectionChange={(key) => update({ datasetId: String(key) === "all" ? "" : String(key) })}
      >
        <SelectItem id="all">全部数据集</SelectItem>
        {(datasets.data || []).map((dataset) => (
          <SelectItem key={dataset.id} id={String(dataset.id)}>{dataset.name}</SelectItem>
        ))}
      </Select>
      <Input
        label="阶段"
        placeholder="历史导入 / baseline"
        value={filters.stage}
        onChange={(value) => update({ stage: value })}
      />
      <Input
        label="搜索"
        placeholder="实验记录、模型、数据集、阶段、标签或备注"
        value={filters.q}
        onChange={(value) => update({ q: value })}
        leadingIcon={RiSearchLine}
      />
      <div className="flex flex-col gap-1.5">
        <span className="text-body-medium text-text-secondary">开始日期</span>
        <DatePicker
          aria-label="开始日期"
          value={filters.dateFrom ? parseDate(filters.dateFrom) : null}
          onChange={(date) => update({ dateFrom: date ? date.toString() : "" })}
          placeholder="选择日期"
          cancelLabel="取消"
          applyLabel="确定"
          dateChipLabel="日期"
          className="w-full justify-start"
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <span className="text-body-medium text-text-secondary">结束日期</span>
        <DatePicker
          aria-label="结束日期"
          value={filters.dateTo ? parseDate(filters.dateTo) : null}
          onChange={(date) => update({ dateTo: date ? date.toString() : "" })}
          placeholder="选择日期"
          cancelLabel="取消"
          applyLabel="确定"
          dateChipLabel="日期"
          className="w-full justify-start"
        />
      </div>
      <div className="flex items-end">
        <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={() => onChange({ ...EMPTY_MODEL_ASSET_FILTERS })}>重置筛选</Button>
      </div>
    </div>
  );
}
