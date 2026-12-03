import { useQuery } from "@tanstack/react-query";
import { parseDate } from "@internationalized/date";
import { RiRefreshLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { DatePicker } from "@/components/base/date-picker/date-picker";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { cx } from "@/utils/cx";

export interface RunFilterState {
  modelId: string;
  datasetId: string;
  status: string;
  dateFrom: string;
  dateTo: string;
  stage: string;
  paramKey: string;
  paramValue: string;
  q: string;
}

export const EMPTY_RUN_FILTERS: RunFilterState = {
  modelId: "",
  datasetId: "",
  status: "",
  dateFrom: "",
  dateTo: "",
  stage: "",
  paramKey: "",
  paramValue: "",
  q: "",
};

const PARAM_KEYS = [
  ["epochs", "epochs（训练轮数）"],
  ["patch_size", "patch_size（切片大小）"],
  ["lr", "lr（学习率）"],
  ["learning_rate", "learning_rate"],
  ["batch_size", "batch_size"],
  ["pca_components", "pca_components"],
  ["hidden_dim", "hidden_dim"],
  ["num_stages", "num_stages"],
  ["knn_k", "knn_k"],
];

export function RunFilterBar({
  filters,
  onChange,
  showStatus = true,
}: {
  filters: RunFilterState;
  onChange: (next: RunFilterState) => void;
  showStatus?: boolean;
}) {
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const update = (patch: Partial<RunFilterState>) => onChange({ ...filters, ...patch });

  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        <Select
          label="模型"
          selectedKey={filters.modelId || "all"}
          onSelectionChange={(key) => update({ modelId: String(key) === "all" ? "" : String(key) })}
        >
          <SelectItem id="all">全部模型</SelectItem>
          {(models.data || []).map((model) => (
            <SelectItem key={model.id} id={String(model.id)}>{model.name}</SelectItem>
          ))}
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
        {showStatus && (
          <Select
            label="状态"
            selectedKey={filters.status || "all"}
            onSelectionChange={(key) => update({ status: String(key) === "all" ? "" : String(key) })}
          >
            <SelectItem id="all">全部状态</SelectItem>
            <SelectItem id="running">训练中</SelectItem>
            <SelectItem id="queued">排队中</SelectItem>
            <SelectItem id="completed">已完成</SelectItem>
            <SelectItem id="failed">失败</SelectItem>
          </Select>
        )}
        <Input
          label="阶段"
          placeholder="例如 历史导入 / baseline"
          value={filters.stage}
          onChange={(value) => update({ stage: value })}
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
        <Select
          label="参数"
          selectedKey={filters.paramKey || "all"}
          onSelectionChange={(key) => update({ paramKey: String(key) === "all" ? "" : String(key) })}
        >
          <SelectItem id="all">不限参数</SelectItem>
          {PARAM_KEYS.map(([key, label]) => <SelectItem key={key} id={key}>{label}</SelectItem>)}
        </Select>
        <Input
          label="参数值"
          placeholder="例如 13 / 0.001"
          value={filters.paramValue}
          onChange={(value) => update({ paramValue: value })}
          isDisabled={!filters.paramKey}
        />
        <Input
          aria-label="搜索实验"
          label="搜索"
          placeholder="实验名称、模型或数据集"
          className="md:col-span-2"
          value={filters.q}
          onChange={(value) => update({ q: value })}
          leadingIcon={RiSearchLine}
        />
        <div className="flex items-end">
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={() => onChange({ ...EMPTY_RUN_FILTERS })}>重置筛选</Button>
        </div>
      </div>
    </div>
  );
}

export function runFilterParams(filters: RunFilterState, limit: number, offset: number) {
  return {
    status: filters.status || undefined,
    model_id: filters.modelId || undefined,
    dataset_id: filters.datasetId || undefined,
    date_from: filters.dateFrom || undefined,
    date_to: filters.dateTo || undefined,
    stage: filters.stage || undefined,
    param_key: filters.paramKey || undefined,
    param_value: filters.paramValue || undefined,
    q: filters.q || undefined,
    limit,
    offset,
  };
}
