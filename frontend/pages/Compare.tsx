import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { RiCloseLine, RiGitMergeLine, RiPlayListLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { Textarea } from "@/components/base/textarea/textarea";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { Heatmap, MetricChart } from "@/src/components/charts";
import { SavedComparisonsPanel } from "@/src/components/compare/SavedComparisonsPanel";
import { EMPTY_RUN_FILTERS, RunFilterBar, runFilterParams, type RunFilterState } from "@/src/components/RunFilterBar";
import { EmptyState, ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { formatDateTime, formatMetric } from "@/lib/format";
import {
  COMPARE_MAX_RUNS,
  buildCompareSearchParams,
  compareSearchKey,
  compareSelectionError,
  hasCompareSelection,
  selectionFromSearchParams,
} from "@/lib/compare";
import type { ComparisonSummary } from "@/types";

const PAGE_SIZE = 50;

export default function ComparePage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const selection = useMemo(() => selectionFromSearchParams(params), [params]);
  const selectionKey = compareSearchKey(selection);
  const started = hasCompareSelection(selection);

  const [selectedRunIds, setSelectedRunIds] = useState<number[]>(selection.runIds);
  const [selectedGroupIds, setSelectedGroupIds] = useState<number[]>(selection.groupIds);
  const [syncedSelectionKey, setSyncedSelectionKey] = useState(selectionKey);
  const [loadedComparisonId, setLoadedComparisonId] = useState<number | null>(null);
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [filters, setFilters] = useState<RunFilterState>({ ...EMPTY_RUN_FILTERS, status: "completed" });
  const [page, setPage] = useState(0);
  const [saveName, setSaveName] = useState("");
  const [saveNotes, setSaveNotes] = useState("");
  const [savingComparison, setSavingComparison] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<ComparisonSummary | null>(null);
  const [deletingComparison, setDeletingComparison] = useState(false);

  if (syncedSelectionKey !== selectionKey) {
    setSyncedSelectionKey(selectionKey);
    setSelectedRunIds(selection.runIds);
    setSelectedGroupIds(selection.groupIds);
    setLoadedComparisonId(null);
  }

  const availableQuery = useQuery({
    queryKey: ["runs", "compare", filters, page],
    queryFn: () => api.runs(runFilterParams({ ...filters, status: "completed" }, PAGE_SIZE, page * PAGE_SIZE)),
  });
  const available = availableQuery.data;
  const groupsQuery = useQuery({
    queryKey: ["groups"],
    queryFn: api.groups,
    enabled: !started && loadedComparisonId === null,
  });
  const previewQuery = useQuery({
    queryKey: ["comparison-preview", selectionKey],
    queryFn: () => api.previewComparison({
      name: "preview",
      run_ids: selection.runIds,
      group_ids: selection.groupIds,
      options: {},
    }),
    enabled: loadedComparisonId === null && started,
  });
  const savedDetailQuery = useQuery({
    queryKey: ["comparison", loadedComparisonId],
    queryFn: () => api.comparison(loadedComparisonId as number),
    enabled: loadedComparisonId !== null,
  });
  const savedListQuery = useQuery({
    queryKey: ["comparisons"],
    queryFn: api.comparisons,
  });

  const showDetail = started || loadedComparisonId !== null;
  const payload = loadedComparisonId !== null ? savedDetailQuery.data : previewQuery.data;
  const activeLoading = loadedComparisonId !== null ? savedDetailQuery.isLoading : previewQuery.isLoading;
  const activeIsError = loadedComparisonId !== null ? savedDetailQuery.isError : previewQuery.isError;
  const activeError = loadedComparisonId !== null ? savedDetailQuery.error : previewQuery.error;
  const activeRefetch = loadedComparisonId !== null ? () => savedDetailQuery.refetch() : () => previewQuery.refetch();
  const savedItems = savedListQuery.data || [];
  const loadedSummary = loadedComparisonId !== null
    ? (payload?.comparison ?? savedItems.find((item) => item.id === loadedComparisonId) ?? null)
    : null;

  const series = useMemo(() => {
    if (!payload) return [];
    return Object.entries(payload.series).map(([runId, phases]) => {
      const points = phases.test?.length ? phases.test : phases.val || phases.train || [];
      const run = payload.runs.find((item) => String(item.id) === runId);
      return { id: runId, label: run ? `#${run.id} ${run.model?.name || ""} 种子 ${run.seed}` : `#${runId}`, points };
    });
  }, [payload]);
  const rows = payload?.summary_table || [];
  const hasCurves = series.some((item) => item.points.length > 1);
  const selectionError = compareSelectionError({ runIds: selectedRunIds, groupIds: selectedGroupIds });

  const setRunSelected = (id: number, selected: boolean) => {
    setSelectedRunIds((prev) => {
      if (!selected) return prev.filter((item) => item !== id);
      if (prev.includes(id) || prev.length >= COMPARE_MAX_RUNS) return prev;
      return [...prev, id];
    });
  };
  const setGroupSelected = (id: number, selected: boolean) => {
    setSelectedGroupIds((prev) => {
      if (!selected) return prev.filter((item) => item !== id);
      if (prev.includes(id)) return prev;
      return [...prev, id];
    });
  };
  const clearSelection = () => {
    setSelectedRunIds([]);
    setSelectedGroupIds([]);
    if (params.get("runs") || params.get("groups")) setParams(new URLSearchParams());
  };
  const startCompare = () => {
    if (selectionError) {
      toast(selectionError);
      return;
    }
    setLoadedComparisonId(null);
    setParams(buildCompareSearchParams({ runIds: selectedRunIds, groupIds: selectedGroupIds }));
  };
  const resetSelection = () => {
    setLoadedComparisonId(null);
    setParams(new URLSearchParams());
  };

  const saveComparison = async () => {
    if (!payload || savingComparison) return;
    if (!saveName.trim()) {
      toast("请填写对比名称");
      return;
    }
    const runIds = loadedSummary ? (loadedSummary.run_ids || []) : selection.runIds;
    const groupIds = loadedSummary ? (loadedSummary.group_ids || []) : selection.groupIds;
    if (!runIds.length && !groupIds.length) {
      toast("当前没有可保存的对比内容");
      return;
    }
    setSavingComparison(true);
    try {
      const saved = await api.saveComparison({
        name: saveName.trim(),
        notes: saveNotes,
        run_ids: runIds,
        group_ids: groupIds,
        options: {},
      });
      toast("对比已保存");
      setSaveName("");
      setSaveNotes("");
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      if (saved?.id) setLoadedComparisonId(saved.id);
    } catch (error) {
      toast.error(`保存失败：${(error as Error).message}`);
    } finally {
      setSavingComparison(false);
    }
  };

  const removeComparison = async () => {
    if (!deleteTarget || deletingComparison) return;
    setDeletingComparison(true);
    try {
      await api.deleteComparison(deleteTarget.id);
      toast("对比已删除");
      if (loadedComparisonId === deleteTarget.id) setLoadedComparisonId(null);
      setDeleteTarget(null);
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    } catch (error) {
      toast.error(`删除失败：${(error as Error).message}`);
    } finally {
      setDeletingComparison(false);
    }
  };

  const groupName = (id: number) => groupsQuery.data?.find((group) => group.id === id)?.name || `实验组 #${id}`;

  return (
    <AppFrame
      title="对比中心"
      eyebrow="对比中心"
      actions={showDetail ? (
        <Button variant="secondary" onClick={resetSelection}>重新选择</Button>
      ) : (
        <Button
          leadingIcon={RiGitMergeLine}
          disabled={Boolean(selectionError)}
          onClick={startCompare}
        >
          开始对比 ({selectedRunIds.length + selectedGroupIds.length})
        </Button>
      )}
    >
      {showDetail ? (
        activeIsError ? (
          <Surface>
            <ErrorState title="加载对比结果失败" error={activeError} onRetry={() => void activeRefetch()} />
          </Surface>
        ) : activeLoading || !payload ? (
          <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">加载对比结果…</div></Surface>
        ) : (
          <div className="flex flex-col gap-4">
            {loadedSummary && (
              <Surface>
                <SectionHeader
                  title={`已保存对比：${loadedSummary.name}`}
                  subtitle={`保存于 ${formatDateTime(loadedSummary.created_at)} · ${loadedSummary.notes || "无备注"}`}
                  actions={(
                    <div className="flex flex-wrap gap-1">
                      {(["json", "csv", "markdown"] as const).map((format) => (
                        <ButtonLink
                          key={format}
                          size="small"
                          variant="secondary"
                          href={api.comparisonExportUrl(loadedSummary.id, format)}
                          download
                        >
                          {format === "markdown" ? "Markdown" : format.toUpperCase()}
                        </ButtonLink>
                      ))}
                    </div>
                  )}
                />
              </Surface>
            )}
            {(payload.warnings || []).length > 0 && (
              <Surface className="bg-status-yellow-background">
                <div className="text-body-medium text-status-yellow-text">{payload.warnings.join("；")}</div>
              </Surface>
            )}
            <Surface>
              <SectionHeader title="最终指标" subtitle={`${rows.length} 个实验 · ${payload.config_diff.length} 个参数差异`} />
              <div className="mt-3">
                <Table aria-label="最终指标" size="sm">
                  <TableHeader>
                    <TableColumn isRowHeader>实验</TableColumn>
                    <TableColumn>模型</TableColumn>
                    <TableColumn>数据集</TableColumn>
                    <TableColumn className="text-right">OA</TableColumn>
                    <TableColumn className="text-right">AA</TableColumn>
                    <TableColumn className="text-right">Kappa</TableColumn>
                    <TableColumn className="text-right">最佳轮次</TableColumn>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row: any) => (
                      <TableRow key={row.run_id} id={String(row.run_id)}>
                        <TableCell className="text-text-primary">{row.label}</TableCell>
                        <TableCell className="text-text-secondary">{row.model}</TableCell>
                        <TableCell className="text-text-secondary">{row.dataset}</TableCell>
                        <TableCell className="text-right font-mono text-text-primary">{formatMetric(row.oa)}</TableCell>
                        <TableCell className="text-right font-mono text-text-secondary">{formatMetric(row.aa)}</TableCell>
                        <TableCell className="text-right font-mono text-text-secondary">{formatMetric(row.kappa)}</TableCell>
                        <TableCell className="text-right font-mono text-text-tertiary">{row.best_epoch ?? "—"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </Surface>
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <Surface>
                <SectionHeader title="训练曲线" actions={<div className="flex gap-1">{(["oa", "aa", "kappa", "loss"] as const).map((item) => <Button key={item} size="small" variant={metric === item ? "primary" : "secondary"} onClick={() => setMetric(item)}>{item.toUpperCase()}</Button>)}</div>} />
                <div className="mt-3">
                  {hasCurves ? (
                    <MetricChart series={series} metric={metric} height={320} />
                  ) : (
                    <div className="flex h-[320px] flex-col items-center justify-center rounded-xl bg-background-primary-default/40 px-6 text-center">
                      <div className="text-body-large-medium text-text-primary">历史导入实验只有最终指标</div>
                      <p className="mt-1 max-w-sm text-body-regular text-text-tertiary">所选实验没有逐 epoch 记录；最终指标、逐类精度和配置差异仍可对比。</p>
                    </div>
                  )}
                </div>
              </Surface>
              <Surface>
                <SectionHeader title="逐类精度" subtitle={`${payload.per_class.classes.length} 类`} />
                <div className="mt-3"><Heatmap classes={payload.per_class.classes} rows={payload.per_class.rows} /></div>
              </Surface>
            </div>
            <Surface>
              <SectionHeader title="配置差异" />
              <div className="mt-3">
                <Table aria-label="配置差异" size="sm">
                  <TableHeader>
                    <TableColumn isRowHeader>参数</TableColumn>
                    {rows.map((row: any) => <TableColumn key={row.run_id} className="text-right">{row.label}</TableColumn>)}
                  </TableHeader>
                  <TableBody>
                    {payload.config_diff.map((diff) => (
                      <TableRow key={diff.key} id={diff.key}>
                        <TableCell className="font-mono text-caption-1-medium text-accent-400">{diff.key}</TableCell>
                        {rows.map((row: any) => <TableCell key={row.run_id} className="text-right font-mono text-caption-1-medium text-text-secondary">{String(diff.values[String(row.run_id)] ?? "—")}</TableCell>)}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </Surface>
            <Surface>
              <SectionHeader
                title="保存当前对比"
                subtitle={loadedSummary ? "另存为一份新的已保存对比" : "保存后可随时重新查看，并导出 JSON / CSV / Markdown"}
              />
              <div className="mt-3 grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] md:items-end">
                <Input
                  label="名称"
                  value={saveName}
                  onChange={setSaveName}
                  placeholder="例如：消融实验对比"
                />
                <Textarea
                  label="备注"
                  rows={2}
                  value={saveNotes}
                  onChange={setSaveNotes}
                  placeholder="可选，记录对比目的或结论"
                />
                <Button
                  onClick={() => void saveComparison()}
                  disabled={savingComparison || !saveName.trim()}
                  aria-busy={savingComparison || undefined}
                >
                  {savingComparison ? "保存中…" : "保存对比"}
                </Button>
              </div>
            </Surface>
          </div>
        )
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
          <Surface>
            <SectionHeader
              title="选择实验"
              subtitle="先选模型，再按数据集、日期、参数筛选；勾选 2–8 个实验，或选择至少 1 个实验组"
              actions={<span className="text-caption-1-medium text-text-tertiary">{available ? `${available.total} 个匹配 · 显示 ${available.items.length}` : ""}</span>}
            />
            <div className="mt-3">
              <RunFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} showStatus={false} />
            </div>
            <div className="mt-3 flex max-h-[480px] flex-col gap-1 overflow-auto">
              {availableQuery.isError ? (
                <ErrorState
                  title="加载可选实验失败"
                  error={availableQuery.error}
                  onRetry={() => availableQuery.refetch()}
                  className="min-h-[200px]"
                />
              ) : availableQuery.isLoading ? (
                <div className="py-16 text-center text-body-regular text-text-tertiary">加载实验…</div>
              ) : (available?.items || []).length ? (
                (available?.items || []).map((run) => {
                  const checked = selectedRunIds.includes(run.id);
                  return (
                    <label key={run.id} className={`flex items-center gap-3 rounded-xl px-2 py-3 transition ${!checked && selectedRunIds.length >= COMPARE_MAX_RUNS ? "opacity-45" : "cursor-pointer hover:bg-background-secondary-hover"}`}>
                      <Checkbox
                        isSelected={checked}
                        isDisabled={!checked && selectedRunIds.length >= COMPARE_MAX_RUNS}
                        onChange={(value) => setRunSelected(run.id, value)}
                        aria-label={run.name}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-body-medium text-text-primary">#{run.id} {run.name}</span>
                        <span className="block text-caption-2-regular text-text-tertiary">{run.model?.name} · {run.dataset?.name} · 种子 {run.seed}</span>
                      </span>
                      <span className="font-mono text-body-medium text-text-primary">{formatMetric(run.metrics?.oa)}</span>
                    </label>
                  );
                })
              ) : (
                <EmptyState
                  icon={<RiPlayListLine className="size-6" />}
                  title="没有可对比的已完成实验"
                  description="调整模型或筛选条件，或先完成实验。"
                  action={<Button variant="secondary" onClick={() => navigate("/runs/new")}>新建实验</Button>}
                />
              )}
            </div>
            {available?.items.length ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 pt-3">
                <span className="text-caption-1-medium text-text-tertiary">
                  第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, available.total)} 条，共 {available.total} 条
                </span>
                <div className="flex items-center gap-2">
                  <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
                  <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {Math.max(1, Math.ceil(available.total / PAGE_SIZE))}</span>
                  <Button size="small" variant="secondary" disabled={page + 1 >= Math.ceil(available.total / PAGE_SIZE)} onClick={() => setPage((value) => value + 1)}>下一页</Button>
                </div>
              </div>
            ) : null}
          </Surface>
          <div className="flex min-w-0 flex-col gap-4">
            <Surface>
              <SectionHeader title="已选内容" subtitle={`实验 ${selectedRunIds.length} · 实验组 ${selectedGroupIds.length}`} />
              <div className="mt-3 flex flex-wrap gap-1.5">
                {selectedRunIds.map((id) => (
                  <Button key={`run-${id}`} size="small" variant="secondary" trailingIcon={RiCloseLine} onClick={() => setRunSelected(id, false)} aria-label={`移除实验 #${id}`}>#{id}</Button>
                ))}
                {selectedGroupIds.map((id) => (
                  <Button key={`group-${id}`} size="small" variant="secondary" trailingIcon={RiCloseLine} onClick={() => setGroupSelected(id, false)} aria-label={`移除${groupName(id)}`}>{groupName(id)}</Button>
                ))}
                {!selectedRunIds.length && !selectedGroupIds.length && <span className="text-body-regular text-text-tertiary">尚未选择</span>}
              </div>
              {selectionError && (selectedRunIds.length > 0 || selectedGroupIds.length > 0) && (
                <p className="mt-2 text-caption-1-medium text-text-tertiary">{selectionError}</p>
              )}
              {(selectedRunIds.length > 0 || selectedGroupIds.length > 0) && (
                <Button size="small" variant="secondary" className="mt-3" onClick={clearSelection}>清空选择</Button>
              )}
            </Surface>
            <Surface>
              <SectionHeader title="选择实验组" subtitle="整组实验会一起加入对比" />
              <div className="mt-3 flex max-h-[360px] flex-col gap-1 overflow-auto">
                {groupsQuery.isError ? (
                  <ErrorState
                    title="加载实验组失败"
                    error={groupsQuery.error}
                    onRetry={() => groupsQuery.refetch()}
                    className="min-h-[160px]"
                  />
                ) : groupsQuery.isLoading ? (
                  <div className="py-8 text-center text-body-regular text-text-tertiary">加载实验组…</div>
                ) : (groupsQuery.data || []).length ? (
                  (groupsQuery.data || []).map((group) => {
                    const checked = selectedGroupIds.includes(group.id);
                    return (
                      <label key={group.id} className="flex cursor-pointer items-center gap-3 rounded-xl px-2 py-2.5 transition hover:bg-background-secondary-hover">
                        <Checkbox
                          isSelected={checked}
                          onChange={(value) => setGroupSelected(group.id, value)}
                          aria-label={group.name}
                        />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-body-medium text-text-primary">{group.name}</span>
                          <span className="block text-caption-2-regular text-text-tertiary">{group.run_count} 次实验 · 种子 {group.seeds.join(", ")}</span>
                        </span>
                        <span className="font-mono text-caption-1-medium text-text-tertiary">{formatMetric(group.aggregate?.oa?.mean)}</span>
                      </label>
                    );
                  })
                ) : (
                  <p className="py-6 text-center text-body-regular text-text-tertiary">还没有实验组；新建实验时设置重复次数大于 1 会自动创建实验组。</p>
                )}
              </div>
            </Surface>
          </div>
        </div>
      )}

      <SavedComparisonsPanel
        items={savedItems}
        loading={savedListQuery.isLoading}
        error={savedListQuery.isError ? savedListQuery.error : null}
        activeId={loadedComparisonId}
        onRetry={() => { void savedListQuery.refetch(); }}
        onView={(id) => setLoadedComparisonId(id)}
        onDelete={setDeleteTarget}
      />

      <DeleteConfirmDialog
        open={Boolean(deleteTarget)}
        title="删除已保存对比"
        description={(
          <p>将删除已保存的对比「{deleteTarget?.name || ""}」，已关联的实验记录不会被删除。</p>
        )}
        confirmLabel="删除对比"
        busy={deletingComparison}
        onOpenChange={(open) => { if (!open && !deletingComparison) setDeleteTarget(null); }}
        onConfirm={removeComparison}
      />
    </AppFrame>
  );
}
