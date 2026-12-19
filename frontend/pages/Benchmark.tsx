import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { parseDate } from "@internationalized/date";
import {
  RiBarChart2Line,
  RiDownload2Line,
  RiRefreshLine,
  RiTrophyLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { DateRangePicker } from "@/components/base/date-picker/date-range-picker";
import { Input } from "@/components/base/input/input";
import { SearchField } from "@/components/base/search-field/search-field";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { formatDateTime, formatDuration, formatMetric } from "@/lib/format";
import { tagLabel } from "@/lib/tags";
import {
  EMPTY_BENCHMARK_FILTERS,
  benchmarkCellKey,
  benchmarkCellMap,
  benchmarkQueryFromFilters,
  bestCellKeys,
  formatBenchmarkValue,
  metricLabel,
  sourceTypeLabel,
  type BenchmarkFilterState,
} from "@/lib/benchmark";
import type { BenchmarkCell, BenchmarkDataset, BenchmarkMetric, BenchmarkModel } from "@/types";

type ExportFormat = "csv" | "markdown" | "latex";

const EXPORT_FORMATS: { key: ExportFormat; label: string; ext: string }[] = [
  { key: "csv", label: "导出 CSV", ext: "csv" },
  { key: "markdown", label: "导出 Markdown", ext: "md" },
  { key: "latex", label: "导出 LaTeX", ext: "tex" },
];

function cellTooltip(
  metric: BenchmarkMetric,
  model: BenchmarkModel,
  dataset: BenchmarkDataset,
  cell: BenchmarkCell,
): string {
  return [
    `${model.name} × ${dataset.name}`,
    `${metricLabel(metric)} 均值 ± 标准差：${formatBenchmarkValue(cell.mean, cell.std)}`,
    `runs：${cell.runs_count}`,
    `最佳：${formatMetric(cell.best)}`,
    `AA 均值：${formatMetric(cell.mean_aa)}`,
    `Kappa 均值：${formatMetric(cell.mean_kappa)}`,
    `平均耗时：${formatDuration(cell.avg_duration_sec)}`,
    `最近实验：${formatDateTime(cell.last_run_at)}`,
  ].join("\n");
}

function BenchmarkCellView({
  metric,
  model,
  dataset,
  cell,
  isBest,
}: {
  metric: BenchmarkMetric;
  model: BenchmarkModel;
  dataset: BenchmarkDataset;
  cell: BenchmarkCell | undefined;
  isBest: boolean;
}) {
  if (!cell) {
    return <span className="text-text-tertiary">—</span>;
  }
  const content = (
    <span
      className={`flex min-w-[150px] flex-col items-center gap-1 rounded-xl px-2.5 py-2 text-center transition ${
        isBest
          ? "bg-status-lime-background ring-1 ring-inset ring-status-lime-text/30"
          : "hover:bg-background-secondary-hover"
      }`}
    >
      <span
        className={`inline-flex items-center gap-1 font-mono text-body-medium tabular-nums ${
          isBest ? "text-status-lime-text" : "text-text-primary"
        }`}
      >
        {isBest && <RiTrophyLine className="size-3.5 shrink-0" aria-hidden />}
        {formatBenchmarkValue(cell.mean, cell.std)}
      </span>
      <span className="text-caption-2-regular text-text-tertiary">
        {cell.runs_count} 次实验
      </span>
    </span>
  );
  if (cell.best_run_id == null) {
    return <span title={cellTooltip(metric, model, dataset, cell)}>{content}</span>;
  }
  return (
    <Link
      to={`/runs/${cell.best_run_id}`}
      title={cellTooltip(metric, model, dataset, cell)}
      aria-label={`${model.name} 在 ${dataset.name} 上的最佳实验 #${cell.best_run_id}`}
      className="block rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
    >
      {content}
    </Link>
  );
}

export default function BenchmarkPage() {
  const [filters, setFilters] = useState<BenchmarkFilterState>({ ...EMPTY_BENCHMARK_FILTERS });
  const [exporting, setExporting] = useState<ExportFormat | null>(null);
  const update = (patch: Partial<BenchmarkFilterState>) => setFilters((prev) => ({ ...prev, ...patch }));
  const queryParams = useMemo(() => benchmarkQueryFromFilters(filters), [filters]);

  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ["benchmarks", queryParams],
    queryFn: () => api.benchmarks(queryParams),
    placeholderData: (previous) => previous,
  });
  const { data: allModels } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: allDatasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });

  const familyOptions = useMemo(() => {
    const families = new Set<string>();
    (allModels || []).forEach((model) => { if (model.family) families.add(model.family); });
    (data?.models || []).forEach((model) => { if (model.family) families.add(model.family); });
    return Array.from(families).sort((a, b) => a.localeCompare(b));
  }, [allModels, data]);

  const datasetOptions = useMemo(() => {
    const seen = new Map<string, string>();
    (allDatasets || []).forEach((dataset) => seen.set(dataset.slug, dataset.name));
    (data?.datasets || []).forEach((dataset) => seen.set(dataset.slug, dataset.name));
    return Array.from(seen.entries()).map(([slug, name]) => ({ slug, name }));
  }, [allDatasets, data]);

  const matrixDatasets = data?.datasets || [];
  const matrixModels = data?.models || [];
  const cellMap = useMemo(() => benchmarkCellMap(data?.cells || []), [data]);
  const bestKeys = useMemo(() => bestCellKeys(data?.cells || []), [data]);
  const ranking = data?.ranking || [];
  const summary = data?.summary;
  const hasData = Boolean(data && (matrixModels.length > 0 || matrixDatasets.length > 0 || ranking.length > 0));
  const hasCells = Boolean(data?.cells?.length);

  const resetFilters = () => setFilters({ ...EMPTY_BENCHMARK_FILTERS });

  const exportBenchmark = async (format: ExportFormat) => {
    if (exporting) return;
    setExporting(format);
    try {
      const { blob, filename } = await api.benchmarkExport(queryParams, format);
      const meta = EXPORT_FORMATS.find((item) => item.key === format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename || `benchmark-${filters.metric}.${meta?.ext || "csv"}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(`已导出 ${metricLabel(filters.metric)} 矩阵（${meta?.label.replace("导出 ", "") || format}）`);
    } catch (err) {
      toast(`导出失败：${(err as Error).message}`);
    } finally {
      setExporting(null);
    }
  };

  return (
    <AppFrame
      title="基准矩阵"
      eyebrow="基准矩阵"
      actions={
        <>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={resetFilters}>重置筛选</Button>
          {EXPORT_FORMATS.map((item) => (
            <Button
              key={item.key}
              variant="secondary"
              leadingIcon={RiDownload2Line}
              disabled={exporting !== null || !hasData}
              onClick={() => exportBenchmark(item.key)}
            >
              {exporting === item.key ? "导出中…" : item.label}
            </Button>
          ))}
        </>
      }
    >
      <Surface>
        <SectionHeader
          title="筛选条件"
          subtitle={
            summary
              ? `${summary.models_count} 个模型 · ${summary.datasets_count} 个数据集 · ${summary.runs_count} 次实验 · ${summary.cells_count} 个结果单元`
              : "按模型系列、数据集、指标与日期筛选实验"
          }
          actions={isFetching && data ? <span className="text-caption-1-medium text-text-tertiary">刷新中…</span> : undefined}
        />
        <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="flex flex-col gap-1.5">
            <span className="text-body-medium text-text-primary">指标</span>
            <SegmentedControl
              aria-label="基准指标"
              selectedKeys={new Set([filters.metric])}
              onSelectionChange={(keys) => {
                const next = [...keys][0];
                if (next !== undefined) update({ metric: String(next) as BenchmarkMetric });
              }}
              className="w-max max-w-full"
            >
              <SegmentedControlItem id="oa">OA</SegmentedControlItem>
              <SegmentedControlItem id="aa">AA</SegmentedControlItem>
              <SegmentedControlItem id="kappa">Kappa</SegmentedControlItem>
            </SegmentedControl>
          </div>
          <Select
            label="模型系列"
            selectedKey={filters.modelFamily || "all"}
            onSelectionChange={(key) => update({ modelFamily: String(key) === "all" ? "" : String(key) })}
          >
            <SelectItem id="all">全部系列</SelectItem>
            {familyOptions.map((family) => (
              <SelectItem key={family} id={family}>{tagLabel("model_family", family)}</SelectItem>
            ))}
          </Select>
          <Select
            label="模型类型"
            selectedKey={filters.sourceType || "all"}
            onSelectionChange={(key) => update({ sourceType: String(key) === "all" ? "" : String(key) })}
          >
            <SelectItem id="all">全部类型</SelectItem>
            <SelectItem id="native">原生</SelectItem>
            <SelectItem id="external">外部</SelectItem>
          </Select>
          <Select
            label="数据集"
            selectedKey={filters.datasetSlug || "all"}
            onSelectionChange={(key) => update({ datasetSlug: String(key) === "all" ? "" : String(key) })}
          >
            <SelectItem id="all">全部数据集</SelectItem>
            {datasetOptions.map((dataset) => (
              <SelectItem key={dataset.slug} id={dataset.slug}>{dataset.name}</SelectItem>
            ))}
          </Select>
          <SearchField
            label="模型搜索"
            placeholder="模型名称或 slug"
            value={filters.q}
            onChange={(value) => update({ q: value })}
            shape="rounded"
          />
          <Input
            label="最小 runs 数"
            type="number"
            value={filters.minRuns}
            onChange={(value) => update({ minRuns: value })}
          />
          <Input
            label="阶段"
            placeholder="如 final、baseline"
            value={filters.stage}
            onChange={(value) => update({ stage: value })}
          />
          <div className="flex min-w-[240px] flex-col gap-1.5">
            <span className="text-body-medium text-text-primary">日期范围</span>
            <DateRangePicker
              aria-label="实验日期范围"
              value={filters.since && filters.until
                ? { start: parseDate(filters.since), end: parseDate(filters.until) }
                : null}
              onChange={(range) => update({
                since: range?.start.toString() || "",
                until: range?.end.toString() || "",
              })}
              placeholder="选择开始和结束日期"
              className="w-full"
            />
          </div>
        </div>
      </Surface>

      {isError && !data ? (
        <Surface>
          <ErrorState title="加载基准矩阵失败" error={error} onRetry={() => refetch()} />
        </Surface>
      ) : isLoading && !data ? (
        <Surface>
          <div className="py-16 text-center text-body-regular text-text-tertiary">加载基准矩阵…</div>
        </Surface>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {[
              ["模型", summary?.models_count],
              ["数据集", summary?.datasets_count],
              ["实验数", summary?.runs_count],
              ["结果单元", summary?.cells_count],
            ].map(([label, value]) => (
              <Surface key={String(label)} className="p-4">
                <div className="text-caption-1-medium uppercase text-text-tertiary">{label}</div>
                <div className="mt-1 font-mono text-title-2-medium tabular-nums text-text-primary">
                  {value ?? 0}
                </div>
              </Surface>
            ))}
          </div>

          <Surface>
            <SectionHeader
              title={`${metricLabel(filters.metric)} 矩阵`}
              subtitle="行=模型，列=数据集；单元格显示均值 ± 标准差与实验数，悬停查看详情，点击跳转到最佳实验"
              actions={data ? <span className="text-caption-1-medium text-text-tertiary">{matrixModels.length} × {matrixDatasets.length}</span> : undefined}
            />
            {!hasData || !matrixModels.length || !matrixDatasets.length ? (
              <EmptyState
                icon={<RiBarChart2Line className="size-6" />}
                title="没有符合条件的实验数据"
                description="调整筛选条件，或先完成至少一次实验后再查看基准矩阵。"
                action={<Button variant="secondary" onClick={resetFilters}>重置筛选</Button>}
                className="mt-4"
              />
            ) : (
              <div className="mt-4 overflow-hidden rounded-xl border border-border-secondary">
                <Table aria-label="模型数据集基准矩阵" size="sm" className="min-w-max">
                  <TableHeader>
                    <TableColumn isRowHeader className="sticky left-0 z-20 bg-background-secondary-default">
                      模型
                    </TableColumn>
                    {matrixDatasets.map((dataset) => (
                      <TableColumn key={dataset.id} className="min-w-[170px] text-center">
                        <div className="flex flex-col items-center gap-0.5">
                          <span className="whitespace-nowrap text-text-primary">{dataset.name}</span>
                          <span className="font-mono text-caption-2-regular text-text-tertiary">{dataset.slug}</span>
                        </div>
                      </TableColumn>
                    ))}
                  </TableHeader>
                  <TableBody>
                    {matrixModels.map((model) => (
                      <TableRow key={model.id} id={String(model.id)}>
                        <TableCell className="sticky left-0 z-10 bg-background-secondary-default align-top">
                          <div className="flex min-w-[220px] flex-col gap-1.5">
                            <Link
                              to={`/models/${model.id}`}
                              className="text-body-medium text-text-primary transition hover:text-accent-400"
                            >
                              {model.name}
                            </Link>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Tag domain="model_family" value={model.family} />
                              <Chip variant="caption" color={model.source_type === "native" ? "blue" : "purple"}>
                                {sourceTypeLabel(model.source_type)}
                              </Chip>
                              {model.variant_label && (
                                <span className="text-caption-2-regular text-text-tertiary">{model.variant_label}</span>
                              )}
                            </div>
                            {model.base_model && model.base_model !== model.name && (
                              <span className="font-mono text-caption-2-regular text-text-tertiary">{model.base_model}</span>
                            )}
                          </div>
                        </TableCell>
                        {matrixDatasets.map((dataset) => {
                          const key = benchmarkCellKey(model.id, dataset.id);
                          const cell = cellMap.get(key);
                          return (
                            <TableCell key={dataset.id} className="align-middle text-center">
                              <BenchmarkCellView
                                metric={filters.metric}
                                model={model}
                                dataset={dataset}
                                cell={cell}
                                isBest={Boolean(cell) && bestKeys.has(key)}
                              />
                            </TableCell>
                          );
                        })}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
            {hasData && !hasCells && (
              <p className="mt-3 text-caption-1-medium text-text-tertiary">
                当前筛选下没有已完成的实验结果单元格；可降低最小 runs 数或放宽日期/阶段筛选。
              </p>
            )}
          </Surface>

          <Surface>
            <SectionHeader
              title="模型排行榜"
              subtitle={`按 ${metricLabel(filters.metric)} 均值排序 · 共 ${ranking.length} 个模型`}
            />
            {ranking.length ? (
              <div className="mt-4">
                <Table aria-label="模型排行榜" size="sm">
                  <TableHeader>
                    <TableColumn isRowHeader className="w-16">排名</TableColumn>
                    <TableColumn>模型</TableColumn>
                    <TableColumn>系列</TableColumn>
                    <TableColumn>来源</TableColumn>
                    <TableColumn className="text-right">覆盖数据集</TableColumn>
                    <TableColumn className="text-right">实验数</TableColumn>
                    <TableColumn className="text-right">均值 {metricLabel(filters.metric)}</TableColumn>
                    <TableColumn className="text-right">平均名次</TableColumn>
                    <TableColumn className="text-right">最佳</TableColumn>
                  </TableHeader>
                  <TableBody>
                    {ranking.map((row) => (
                      <TableRow key={row.model_id} id={String(row.model_id)}>
                        <TableCell>
                          {row.rank === 1 ? (
                            <span className="inline-flex items-center gap-1 font-mono text-body-medium text-status-yellow-text">
                              <RiTrophyLine className="size-4" aria-hidden />
                              #{row.rank}
                            </span>
                          ) : (
                            <span className="font-mono text-body-medium text-text-secondary">#{row.rank}</span>
                          )}
                        </TableCell>
                        <TableCell>
                          <Link
                            to={`/models/${row.model_id}`}
                            className="block max-w-[240px] truncate text-body-medium text-text-primary transition hover:text-accent-400"
                          >
                            {row.name}
                          </Link>
                          <span className="block max-w-[240px] truncate font-mono text-caption-2-regular text-text-tertiary">
                            {row.slug}
                          </span>
                        </TableCell>
                        <TableCell>
                          <Tag domain="model_family" value={row.family} />
                        </TableCell>
                        <TableCell>
                          <Chip variant="caption" color={row.source_type === "native" ? "blue" : "purple"}>
                            {sourceTypeLabel(row.source_type)}
                          </Chip>
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-text-secondary">
                          {row.datasets_count}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-text-secondary">
                          {row.runs_count}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-text-primary">
                          {formatMetric(row.mean_metric)}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-text-tertiary">
                          {formatMetric(row.mean_rank)}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-text-secondary">
                          {formatMetric(row.best_metric)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <EmptyState
                title="暂无排行数据"
                description="当前筛选条件下没有可用于排行的模型结果。"
                className="mt-4"
              />
            )}
          </Surface>
        </>
      )}
    </AppFrame>
  );
}
