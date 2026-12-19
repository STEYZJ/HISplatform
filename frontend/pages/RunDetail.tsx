import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { RiArchiveLine, RiArrowLeftLine, RiDownload2Line, RiRefreshLine, RiStopCircleLine, RiMagicLine } from "@remixicon/react";
import { api, subscribeRunEvents, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { ConfusionMatrix, MetricChart, PerClassBars } from "@/src/components/charts";
import { ClassificationMapViewer } from "@/src/components/ClassificationMapViewer";
import { EmptyState, ErrorState, KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { AiWorkflowButton } from "@/src/components/agent/AiWorkflowButton";
import { formatDateTime, formatDuration, formatMetric, shortFingerprint } from "@/lib/format";

const PHASES = ["train", "val", "test"];

export default function RunDetailPage() {
  const { id } = useParams();
  const runId = Number(id);
  const navigate = useNavigate();
  const { canEdit } = useAuth();
  const queryClient = useQueryClient();
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [logs, setLogs] = useState("");
  const [logsRunId, setLogsRunId] = useState<number | null>(null);
  const [exportingTiff, setExportingTiff] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [inferencing, setInferencing] = useState(false);
  const { data: run, isError, error, refetch, isLoading } = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.run(runId),
    refetchInterval: (q) => (q.state.data && ["running", "starting", "queued"].includes(q.state.data.status) ? 4000 : false),
  });
  const datasetVersionId = run?.dataset?.version_id;
  const { data: datasetVersion } = useQuery({
    queryKey: ["run-dataset-version", datasetVersionId],
    queryFn: () => api.datasetVersion(datasetVersionId as number),
    enabled: typeof datasetVersionId === "number",
    retry: false,
    staleTime: 60_000,
  });
  const active = run ? ["queued", "starting", "running", "cancelling"].includes(run.status) : false;
  const currentRunId = run?.id;

  if (currentRunId != null && logsRunId !== currentRunId) {
    setLogsRunId(currentRunId);
    setLogs("");
  }

  useEffect(() => {
    if (currentRunId == null) return;
    if (active) {
      const unsubscribe = subscribeRunEvents(currentRunId, {
        onLog: (line) => setLogs((prev) => `${prev}${line}\n`),
        onStatus: () => queryClient.invalidateQueries({ queryKey: ["run", currentRunId] }),
        onDone: () => api.runLogs(currentRunId, 100000).then((payload) => setLogs(payload.text)).catch(() => undefined),
      });
      return unsubscribe;
    }
    api.runLogs(currentRunId, 100000).then((payload) => setLogs(payload.text)).catch(() => setLogs(""));
  }, [currentRunId, active, queryClient]);

  const chartSeries = useMemo(() => {
    if (!run?.metrics_series) return [];
    const labels: Record<string, string> = { train: "训练", val: "验证", test: "测试" };
    return PHASES.filter((phase) => run.metrics_series[phase]?.length).map((phase) => ({ id: phase, label: labels[phase] || phase, points: run.metrics_series[phase] }));
  }, [run]);
  const perClass = (run?.metrics?.per_class_accuracy || {}) as Record<string, number>;
  const classes = (run?.dataset?.class_names || []) as string[];
  const map = run?.artifacts.find((item) => item.kind === "classification_map");
  const hasClassificationLabels = run?.artifacts.some(
    (item) =>
      item.kind === "classification_labels" ||
      item.name.toLowerCase().endsWith("classification_labels.npy"),
  ) ?? false;
  const canExportTiff = hasClassificationLabels || run?.status === "completed";
  const checkpoints = run?.checkpoints || [];
  const imported = run?.tags.includes("imported") ?? false;
  const modelCapabilities = run?.model?.capabilities || {};
  const modelSupportsInference = modelCapabilities.inference === true;

  if (isError && !run) {
    return <AppFrame title="实验详情" eyebrow="实验"><Surface><ErrorState title="加载实验失败" error={error} onRetry={() => refetch()} /></Surface></AppFrame>;
  }
  if (isLoading || !run) return <AppFrame title="实验详情" eyebrow="实验"><Surface><div className="py-16 text-center text-text-tertiary">加载实验…</div></Surface></AppFrame>;

  const cancelRun = async () => {
    if (cancelling) return;
    setCancelling(true);
    try {
      await api.cancelRun(run.id);
      toast.success("已请求取消");
      queryClient.invalidateQueries({ queryKey: ["run", run.id] });
    } catch (err) {
      toast.error(`取消失败：${(err as Error).message}`);
    } finally {
      setCancelling(false);
    }
  };

  const retryRun = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      const next = await api.retryRun(run.id);
      toast.success("已创建重试实验");
      navigate(`/runs/${next.id}`);
    } catch (err) {
      toast.error(`重试失败：${(err as Error).message}`);
    } finally {
      setRetrying(false);
    }
  };

  const startInference = async () => {
    if (inferencing) return;
    setInferencing(true);
    try {
      const checkpointId = checkpoints.find((item) => item.is_best)?.id ?? checkpoints[0]?.id;
      const payload: Record<string, unknown> = {
        checkpoint_id: checkpointId,
        dataset_version_id: run.dataset?.version_id,
        device: run.device,
      };
      if (run.split?.id != null) payload.split_id = run.split.id;
      const next = await api.inference(run.id, payload);
      toast.success("已创建推理实验");
      navigate(`/runs/${next.id}`);
    } catch (err) {
      toast.error(`创建推理实验失败：${(err as Error).message}`);
    } finally {
      setInferencing(false);
    }
  };

  const exportBundle = () => {
    const link = document.createElement("a");
    link.href = api.runBundleUrl(run.id);
    link.download = `run-${run.id}-bundle.zip`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast("开始下载实验包");
  };

  const exportGeoTiff = async () => {
    if (exportingTiff) return;
    setExportingTiff(true);
    try {
      const { blob, filename } = await api.runClassificationMapTif(run.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename || `run-${run.id}-classification-map.tif`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast.success("已开始下载 GeoTIFF");
    } catch (error) {
      toast.error(`导出 GeoTIFF 失败：${(error as Error).message}`);
    } finally {
      setExportingTiff(false);
    }
  };

  return (
    <AppFrame
      title={run.name}
      eyebrow={`实验 #${run.id}`}
      actions={
        <>
          <Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/runs")}>返回</Button>
          <Button variant="secondary" leadingIcon={RiArchiveLine} onClick={exportBundle}>导出实验包</Button>
          {canExportTiff && (
            <Button
              variant="secondary"
              leadingIcon={RiDownload2Line}
              onClick={() => void exportGeoTiff()}
              disabled={exportingTiff}
            >
              {exportingTiff ? "导出中…" : "导出 GeoTIFF"}
            </Button>
          )}
          {!imported && canEdit && (active ? (
            <Button
              variant="danger"
              leadingIcon={RiStopCircleLine}
              onClick={() => void cancelRun()}
              disabled={cancelling}
              aria-busy={cancelling || undefined}
            >
              {cancelling ? "取消中…" : "取消"}
            </Button>
          ) : (
            <Button
              variant="secondary"
              leadingIcon={RiRefreshLine}
              onClick={() => void retryRun()}
              disabled={retrying}
              aria-busy={retrying || undefined}
            >
              {retrying ? "重试中…" : "重试"}
            </Button>
          ))}
          {canEdit && (
            <AiWorkflowButton
              kind="run"
              label="AI 分析"
              run={() => api.agentRunWorkflow(run.id)}
              onApplied={() => queryClient.invalidateQueries({ queryKey: ["run", run.id] })}
            />
          )}
          {canEdit && run.status === "completed" && modelSupportsInference && checkpoints.length > 0 && (
            <Button
              leadingIcon={RiMagicLine}
              onClick={() => void startInference()}
              disabled={inferencing}
              aria-busy={inferencing || undefined}
            >
              {inferencing ? "创建中…" : "从权重文件推理"}
            </Button>
          )}
        </>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {[
          ["OA", run.metrics?.oa, "%"],
          ["AA", run.metrics?.aa, "%"],
          ["Kappa", run.metrics?.kappa, "%"],
          ["最佳轮次", run.best_epoch, ""],
          ["耗时", formatDuration(run.duration_sec), ""],
        ].map(([label, value, unit]) => (
          <Surface key={String(label)} className="p-4">
            <div className="text-caption-1-medium uppercase text-text-tertiary">{label}</div>
            <div className="mt-1 font-mono text-title-2-medium tabular-nums text-text-primary">
              {label === "OA" || label === "AA" || label === "Kappa" ? formatMetric(value) : value}
              <span className="ms-1 text-body-regular text-text-tertiary">{unit}</span>
            </div>
          </Surface>
        ))}
      </div>

      <Surface>
        <SectionHeader title="资源开销" subtitle="训练期间每 3 秒采样；用于评估后续实验的 GPU/CPU 需求" />
        {run.resources ? (
          <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
            {[
              ["GPU", run.resources.gpu_index === null ? "—" : `GPU ${run.resources.gpu_index}`],
              ["显存峰值", run.resources.gpu_memory_peak_mb === null ? "—" : `${run.resources.gpu_memory_peak_mb} MB`],
              ["GPU 利用率", run.resources.gpu_util_avg === null ? "—" : `${run.resources.gpu_util_avg.toFixed(0)}% / ${run.resources.gpu_util_max?.toFixed(0) ?? "—"}%`],
              ["CPU 峰值", run.resources.cpu_peak_percent === null ? "—" : `${run.resources.cpu_peak_percent.toFixed(0)}%`],
              ["内存峰值", run.resources.ram_peak_mb === null ? "—" : `${run.resources.ram_peak_mb} MB`],
              ["采样次数", String(run.resources.samples)],
            ].map(([label, value]) => (
              <div key={label} className="rounded-xl bg-background-primary-default p-3">
                <div className="text-caption-2-medium text-text-tertiary">{label}</div>
                <div className="mt-1 font-mono text-body-large-medium text-text-primary">{value}</div>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-4 rounded-xl bg-background-primary-default/40 px-4 py-6 text-center text-body-regular text-text-tertiary">
            暂无资源记录；历史导入或旧版本 run 不会补采。
          </div>
        )}
      </Surface>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <Surface>
          <SectionHeader title="训练曲线" subtitle={imported ? "历史结果仅包含最终指标" : "逐 epoch 指标"} actions={!imported ? (
            <div className="flex gap-1">
              {(["oa", "aa", "kappa", "loss"] as const).map((item) => (
                <Button key={item} size="small" variant={metric === item ? "primary" : "secondary"} onClick={() => setMetric(item)}>{item.toUpperCase()}</Button>
              ))}
            </div>
          ) : undefined} />
          <div className="mt-4">
            {imported ? (
              <div className="flex min-h-[260px] flex-col items-center justify-center rounded-xl bg-background-primary-default/40 px-6 text-center">
                <div className="text-body-large-medium text-text-primary">仅最终测试指标</div>
                <p className="mt-1 max-w-md text-body-regular text-text-tertiary">该实验从历史结果导入，原始记录没有逐 epoch 曲线；指标、逐类精度和混淆矩阵仍可用于对比。</p>
              </div>
            ) : (
              <MetricChart series={chartSeries} metric={metric} height={300} />
            )}
          </div>
        </Surface>
        <Surface>
          <SectionHeader title="运行信息" />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="运行信息"
              items={[
                { label: "模型", value: run.model?.name || "—" },
                { label: "数据集", value: `${run.dataset?.name || "—"} v${run.dataset?.version || "?"}` },
                { label: "数据划分", value: run.split ? `${run.split.train_count}/${run.split.val_count}/${run.split.test_count}` : "—" },
                { label: "划分指纹", value: shortFingerprint(run.split_fingerprint), mono: true },
                { label: "创建者", value: run.owner?.display_name || "—" },
                { label: "种子", value: run.seed },
                { label: "设备", value: run.device },
                { label: "tmux 会话", value: run.tmux_session || "—", mono: true },
                { label: "创建", value: formatDateTime(run.created_at) },
                { label: "状态", value: <StatusChip domain="run_status" status={run.status} /> },
              ]}
            />
            {run.notes && (
              <div className="mt-3 rounded-xl bg-background-primary-default p-3">
                <div className="text-caption-2-medium text-text-tertiary">备注</div>
                <p className="mt-1 whitespace-pre-wrap break-all text-body-regular text-text-secondary">{run.notes}</p>
              </div>
            )}
          </div>
        </Surface>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Surface><SectionHeader title="逐类精度" /><div className="mt-3"><PerClassBars classes={classes} values={perClass} height={Math.max(320, classes.length * 30)} /></div></Surface>
        <Surface><SectionHeader title="混淆矩阵" /><div className="mt-3">{run.metrics?.confusion_matrix?.length ? <ConfusionMatrix matrix={run.metrics.confusion_matrix} classNames={classes} /> : <EmptyState title="暂无混淆矩阵" />}</div></Surface>
      </div>

      <Surface>
        <SectionHeader
          title="分类图"
          subtitle={map ? "拖拽平移 · 滚轮缩放 · 双击重置；可叠加数据集原图对比" : undefined}
          actions={map ? (
            <a className="inline-flex items-center gap-1 text-caption-1-medium text-accent-400" href={map.download_url}>
              <RiDownload2Line className="size-4" />下载原 PNG
            </a>
          ) : null}
        />
        <div className="mt-3">
          {map ? (
            <ClassificationMapViewer
              key={map.id}
              mapUrl={map.url}
              previewUrl={datasetVersion?.preview_rgb_url ?? null}
              alt="分类图"
            />
          ) : (
            <EmptyState title="暂无分类图" />
          )}
        </div>
      </Surface>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Surface>
          <SectionHeader title="权重文件" subtitle={`${checkpoints.length} 个`} />
          {checkpoints.length ? (
            <Table aria-label="权重文件" size="sm" className="mt-3">
              <TableHeader>
                <TableColumn isRowHeader>轮次</TableColumn>
                <TableColumn className="text-right">OA</TableColumn>
                <TableColumn className="text-right">下载</TableColumn>
              </TableHeader>
              <TableBody>
                {checkpoints.map((checkpoint) => (
                  <TableRow key={checkpoint.id} id={String(checkpoint.id)}>
                    <TableCell>
                      <span className="font-mono text-body-medium text-text-primary">epoch {checkpoint.epoch}</span>
                      {checkpoint.is_best && <Tag domain="asset_flag" value="best" className="ms-2" />}
                    </TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-tertiary">{formatMetric(checkpoint.metrics?.oa)}</TableCell>
                    <TableCell className="text-right">
                      <a href={checkpoint.download_url} className="inline-flex size-8 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover" aria-label="下载权重"><RiDownload2Line className="size-4" /></a>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <EmptyState title="没有 checkpoint" description="该模型没有保存权重。" />
          )}
        </Surface>
        <Surface>
          <SectionHeader title="运行日志" subtitle={active ? "实时流" : "历史日志"} />
          <pre className="mt-3 h-[320px] overflow-auto rounded-xl bg-background-full p-3 font-mono text-caption-2-regular leading-5 text-text-secondary">{logs || "暂无日志"}</pre>
        </Surface>
      </div>
    </AppFrame>
  );
}
