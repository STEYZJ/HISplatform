import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { parseDate } from "@internationalized/date";
import { RiRefreshLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { DateRangePicker } from "@/components/base/date-picker/date-range-picker";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";

export interface ModelAssetFilterState {
  baseModel: string;
  datasetId: string;
  dateFrom: string;
  dateTo: string;
  q: string;
}

// oxlint-disable-next-line react/only-export-components -- filter state helpers are exported alongside the filter bar for pages and tests
export const EMPTY_MODEL_ASSET_FILTERS: ModelAssetFilterState = {
  baseModel: "",
  datasetId: "",
  dateFrom: "",
  dateTo: "",
  q: "",
};

// oxlint-disable-next-line react/only-export-components -- filter state helpers are exported alongside the filter bar for pages and tests
export function modelAssetFilterParams(filters: ModelAssetFilterState) {
  return {
    base_model: filters.baseModel || undefined,
    dataset_id: filters.datasetId || undefined,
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
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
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
        label="搜索"
        placeholder="模型资产、模型、数据集或备注"
        value={filters.q}
        onChange={(value) => update({ q: value })}
        leadingIcon={RiSearchLine}
      />
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex min-w-[260px] flex-1 flex-col gap-1.5">
          <span className="text-body-medium text-text-secondary">日期范围</span>
          <DateRangePicker
            aria-label="日期范围"
            value={filters.dateFrom && filters.dateTo ? { start: parseDate(filters.dateFrom), end: parseDate(filters.dateTo) } : null}
            onChange={(range) => update({ dateFrom: range?.start.toString() || "", dateTo: range?.end.toString() || "" })}
            placeholder="选择开始和结束日期"
            className="w-full"
          />
        </div>
        <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={() => onChange({ ...EMPTY_MODEL_ASSET_FILTERS })}>重置筛选</Button>
      </div>
    </div>
  );
}
