import { useQuery } from "@tanstack/react-query";
import { parseDate } from "@internationalized/date";
import { RiAddLine, RiDeleteBinLine, RiRefreshLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Accordion, AccordionItem } from "@/components/base/accordion/accordion";
import { Button } from "@/components/base/buttons/button";
import { DatePicker } from "@/components/base/date-picker/date-picker";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";

export interface RunFilterState {
  modelId: string;
  datasetId: string;
  status: string;
  dateFrom: string;
  dateTo: string;
  stage: string;
  paramFilters: { key: string; value: string }[];
  q: string;
}

export const EMPTY_RUN_FILTERS: RunFilterState = {
  modelId: "",
  datasetId: "",
  status: "",
  dateFrom: "",
  dateTo: "",
  stage: "",
  paramFilters: [],
  q: "",
};

const PARAM_DEFINITIONS = [
  { key: "epochs", label: "训练轮数", aliases: ["epochs", "epochs_requested", "epochs_ran"] },
  { key: "patch_size", label: "切片大小", aliases: ["patch_size", "patch-size", "token_patch_size"] },
  { key: "lr", label: "学习率", aliases: ["lr", "learning_rate", "learning-rate"] },
  { key: "batch_size", label: "批大小", aliases: ["batch_size", "batch-size", "eval_batch_size"] },
  { key: "dropout", label: "Dropout", aliases: ["dropout"] },
  { key: "pca_components", label: "PCA 维度", aliases: ["pca_components"] },
  { key: "hidden_dim", label: "隐藏维度", aliases: ["hidden_dim"] },
  { key: "num_stages", label: "阶段数", aliases: ["num_stages"] },
  { key: "knn_k", label: "KNN 邻居数", aliases: ["knn_k", "knn-k"] },
];

const PARAM_BY_KEY = Object.fromEntries(PARAM_DEFINITIONS.map((item) => [item.key, item]));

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
          placeholder="历史导入 / baseline"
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
        <Input
          aria-label="搜索实验"
          label="搜索"
          placeholder="名称、模型、数据集、阶段、标签或备注"
          className="md:col-span-2"
          value={filters.q}
          onChange={(value) => update({ q: value })}
          leadingIcon={RiSearchLine}
        />
        <div className="flex items-end">
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={() => onChange({ ...EMPTY_RUN_FILTERS })}>重置筛选</Button>
        </div>
      </div>

      <Accordion variant="contained">
        <AccordionItem
          id="param-filters"
          title="参数筛选"
          description={filters.paramFilters.length ? `${filters.paramFilters.length} 个条件（同时满足）` : "支持添加多个参数条件，结果需同时满足"}
        >
          <div className="flex flex-col gap-2">
            {filters.paramFilters.map((filter, index) => (
              <div key={index} className="grid gap-2 sm:grid-cols-[minmax(0,240px)_minmax(0,1fr)_auto]">
                <Select
                  aria-label={`参数条件 ${index + 1}`}
                  selectedKey={filter.key || "patch_size"}
                  onSelectionChange={(key) => {
                    const next = filters.paramFilters.map((item, itemIndex) => itemIndex === index ? { ...item, key: String(key) } : item);
                    update({ paramFilters: next });
                  }}
                >
                  {PARAM_DEFINITIONS.map((item) => <SelectItem key={item.key} id={item.key}>{item.label}</SelectItem>)}
                </Select>
                <Input
                  aria-label={`参数值 ${index + 1}`}
                  placeholder="参数值"
                  value={filter.value}
                  onChange={(value) => {
                    const next = filters.paramFilters.map((item, itemIndex) => itemIndex === index ? { ...item, value } : item);
                    update({ paramFilters: next });
                  }}
                />
                <Button
                  variant="secondary"
                  aria-label={`删除参数条件 ${index + 1}`}
                  onClick={() => update({ paramFilters: filters.paramFilters.filter((_, itemIndex) => itemIndex !== index) })}
                >
                  <RiDeleteBinLine className="size-4" />
                </Button>
              </div>
            ))}
            <div>
              <Button size="small" variant="secondary" leadingIcon={RiAddLine} onClick={() => update({ paramFilters: [...filters.paramFilters, { key: "patch_size", value: "" }] })}>
                添加参数条件
              </Button>
            </div>
          </div>
        </AccordionItem>
      </Accordion>
    </div>
  );
}

export function runFilterParams(filters: RunFilterState, limit: number, offset: number, sort?: { key: string; dir: "asc" | "desc" }) {
  return {
    status: filters.status || undefined,
    model_id: filters.modelId || undefined,
    dataset_id: filters.datasetId || undefined,
    date_from: filters.dateFrom || undefined,
    date_to: filters.dateTo || undefined,
    stage: filters.stage || undefined,
    param_filters: filters.paramFilters.some((item) => item.key && item.value)
      ? JSON.stringify(filters.paramFilters.filter((item) => item.key && item.value).map((item) => ({
          keys: PARAM_BY_KEY[item.key]?.aliases || [item.key],
          value: item.value,
        })))
      : undefined,
    q: filters.q || undefined,
    sort_by: sort?.key,
    sort_dir: sort?.dir,
    limit,
    offset,
  };
}
