import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CheckCircle2,
  Download,
  FlaskConical,
  GitBranch,
  Image as ImageIcon,
  RotateCcw,
  Square,
  Trash2,
  Wand2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { toast } from "sonner";
import { api, subscribeRunEvents } from "../api/client";
import { ConfusionMatrix, MetricChart } from "../components/charts";
import { ImageLightbox } from "../components/ImageLightbox";
import { LogViewer } from "../components/LogViewer";
import {
  Chip,
  EmptyState,
  InfoRow,
  MetricCard,
  Modal,
  PageHeader,
  Panel,
  Spinner,
  StatusBadge,
} from "../components/ui";
import { formatDate, formatDuration, formatMetric, metricTone, shortFingerprint } from "../lib/format";
import type { MetricPoint, RunDetail } from "../types";

const PHASES = ["train", "val", "test"];

export default function RunDetailPage() {
  const { id } = useParams();
  const runId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [logs, setLogs] = useState("");
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [inferenceOpen, setInferenceOpen] = useState(false);
  const [checkpointId, setCheckpointId] = useState<number | null>(null);
  const [inferring, setInferring] = useState(false);

  const { data: run, isLoading } = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.run(runId),
    enabled: Number.isFinite(runId),
    refetchInterval: (queryData) =>
      queryData.state.data && ["queued", "starting", "running", "cancelling"].includes(queryData.state.data.status)
        ? 4000
        : false,
  });
  const { data: versionInfo } = useQuery({
    queryKey: ["dataset-version", run?.dataset?.version_id],
    queryFn: () => api.datasetVersion(run!.dataset!.version_id),
    enabled: Boolean(run?.dataset?.version_id),
  });

  const active = run ? ["queued", "starting", "running", "cancelling"].includes(run.status) : false;

  useEffect(() => {
    if (!run) return;
    if (active) {
      setLogs("");
      const unsubscribe = subscribeRunEvents(run.id, {
        onLog: (line) => setLogs((prev) => `${prev}${line}\n`),
        onStatus: () => queryClient.invalidateQueries({ queryKey: ["run", run.id] }),
        onDone: () => {
          queryClient.invalidateQueries({ queryKey: ["run", run.id] });
          api.runLogs(run.id, 100000).then((payload) => setLogs(payload.text)).catch(() => undefined);
        },
      });
      return unsubscribe;
    }
    api
      .runLogs(run.id, 100000)
      .then((payload) => setLogs(payload.text))
      .catch(() => setLogs(""));
  }, [run?.id, active, queryClient]);

  const chartSeries = useMemo(() => {
    if (!run?.metrics_series) return [];
    return PHASES.filter((phase) => run.metrics_series[phase]?.length).map((phase) => ({
      id: phase,
      label: phase,
      points: run.metrics_series[phase],
    }));
  }, [run]);

  const perClassData = useMemo(() => {
    const metrics = (run?.metrics || {}) as any;
    const perClass = metrics.per_class_accuracy || {};
    return Object.entries(perClass).map(([key, value]) => {
      const index = Number(key);
      return {
        name: run?.dataset?.class_names?.[index] || `Class ${index + 1}`,
        value: Number(value),
      };
    });
  }, [run]);

  if (isLoading || !run) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 加载实验…
      </div>
    );
  }

  const metrics = (run.metrics || {}) as any;
  const summary = (run.summary || {}) as any;
  const checkpoints = run.checkpoints || [];
  const mapArtifact = run.artifacts?.find((item) => item.kind === "classification_map");
  const bestCheckpoint = checkpoints.find((item) => item.is_best) || checkpoints[0];

  const cancel = async () => {
    if (!window.confirm("取消这个实验？正在训练的子进程会被终止。")) return;
    try {
      await api.cancelRun(run.id);
      toast.success("已请求取消");
      queryClient.invalidateQueries({ queryKey: ["run", run.id] });
    } catch (error) {
      toast.error("取消失败", { description: (error as Error).message });
    }
  };

  const retry = async () => {
    try {
      const created = await api.retryRun(run.id);
      toast.success("已创建重试实验", { description: `Run #${created.id}` });
      navigate(`/runs/${created.id}`);
    } catch (error) {
      toast.error("重试失败", { description: (error as Error).message });
    }
  };

  const remove = async () => {
    if (!window.confirm("删除这个实验及其产物？该操作不可恢复。")) return;
    try {
      await api.deleteRun(run.id);
      toast.success("实验已删除");
      navigate("/runs");
    } catch (error) {
      toast.error("删除失败", { description: (error as Error).message });
    }
  };

  const openInference = () => {
    setCheckpointId(bestCheckpoint?.id || null);
    setInferenceOpen(true);
  };

  const submitInference = async () => {
    if (!checkpointId) return;
    setInferring(true);
    try {
      const created = await api.inference(run.id, {
        checkpoint_id: checkpointId,
        dataset_version_id: run.dataset?.version_id,
        device: run.device,
      });
      toast.success("推理任务已入队", { description: `Run #${created.id}` });
      setInferenceOpen(false);
      navigate(`/runs/${created.id}`);
    } catch (error) {
      toast.error("推理失败", { description: (error as Error).message });
    } finally {
      setInferring(false);
    }
  };

  return (
    <div className="fade-in page-stack">
      <button className="btn btn-ghost btn-sm" onClick={() => navigate("/runs")}>
        <ArrowLeft size={14} /> 实验列表
      </button>

      <PageHeader
        eyebrow={`Run #${run.id}${run.kind === "inference" ? " · inference" : ""}`}
        title={run.name}
        subtitle={`${run.model?.name || "—"} · ${run.dataset?.name || "—"} v${run.dataset?.version || "?"} · seed ${run.seed}`}
        actions={
          <>
            <StatusBadge status={run.status} />
            {run.kind === "train" && run.status === "completed" && run.model?.source_type === "native" && (
              <button className="btn btn-sm" onClick={openInference} disabled={!bestCheckpoint}>
                <Wand2 size={14} /> 从 checkpoint 推理
              </button>
            )}
            {active ? (
              <button className="btn btn-danger btn-sm" onClick={cancel}>
                <Square size={13} /> 取消
              </button>
            ) : (
              <button className="btn btn-sm" onClick={retry}>
                <RotateCcw size={13} /> 重试
              </button>
            )}
            <button className="btn btn-danger btn-sm" onClick={remove}>
              <Trash2 size={13} />
            </button>
          </>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <MetricCard label="OA" value={formatMetric(metrics.oa)} unit="%" tone={metricTone(metrics.oa)} />
        <MetricCard label="AA" value={formatMetric(metrics.aa)} unit="%" tone={metricTone(metrics.aa)} />
        <MetricCard label="Kappa" value={formatMetric(metrics.kappa)} tone={metricTone(metrics.kappa)} />
        <MetricCard label="Best epoch" value={run.best_epoch ?? "—"} hint={summary.selection_mode ? `selection: ${summary.selection_mode}` : ""} />
        <MetricCard label="耗时" value={formatDuration(run.duration_sec)} hint={formatDate(run.created_at)} />
      </div>

      {run.error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-3">
          <div className="text-xs font-medium text-rose-200">运行错误</div>
          <pre className="mono mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-[10px] leading-5 text-rose-200/70">
            {run.error}
          </pre>
        </div>
      )}

      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Panel className="p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-semibold text-slate-100">训练曲线</div>
            <div className="flex flex-wrap gap-1">
              {(["oa", "aa", "kappa", "loss"] as const).map((item) => (
                <button
                  key={item}
                  onClick={() => setMetric(item)}
                  className={`btn btn-sm ${metric === item ? "border-cyan/40 bg-cyan/10 text-cyan-200" : "btn-ghost"}`}
                >
                  {item.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
          <MetricChart series={chartSeries} metric={metric} height={300} />
          {!chartSeries.length && (
            <div className="mt-2 rounded-lg border border-line/60 bg-panel2/30 p-3 text-[11px] text-slate-500">
              该模型/适配器没有逐 epoch 指标，只记录了最终结果。
            </div>
          )}
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">实验信息</div>
            <Chip tone="slate">{run.device}</Chip>
          </div>
          <InfoRow label="模型" value={run.model?.name || "—"} />
          <InfoRow label="数据集" value={`${run.dataset?.name || "—"} v${run.dataset?.version || "?"} (${run.dataset?.shape?.join("×") || "—"})`} />
          <InfoRow label="Split" value={run.split ? `${run.split.train_count}/${run.split.val_count}/${run.split.test_count}` : "—"} />
          <InfoRow label="Split fingerprint" value={<span className="mono">{shortFingerprint(run.split_fingerprint)}</span>} />
          <InfoRow label="Stage" value={run.stage || "—"} />
          <InfoRow label="Tags" value={run.tags?.length ? run.tags.join(", ") : "—"} />
          <InfoRow label="开始" value={formatDate(run.started_at)} />
          <InfoRow label="结束" value={formatDate(run.finished_at)} />
          {summary.val_is_train && (
            <div className="mt-2 rounded-lg border border-amber/20 bg-amber/5 p-2 text-[10px] leading-5 text-amber-200/80">
              验证集与训练集相同（use_train_as_val），best checkpoint 选择存在乐观偏差。
            </div>
          )}
        </Panel>
      </div>

      <div className="grid gap-5 xl:grid-cols-[1fr_1fr_1.15fr]">
        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">逐类精度</div>
          {perClassData.length ? (
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={perClassData} layout="vertical" margin={{ left: 10, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                <XAxis type="number" domain={[0, 100]} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="name" width={110} tickLine={false} axisLine={false} tick={{ fontSize: 9 }} />
                <Tooltip formatter={(value: number) => [`${value.toFixed(2)}%`, "accuracy"]} contentStyle={{ background: "#0c1322", border: "1px solid #1b2a44", borderRadius: 10 }} />
                <Bar dataKey="value" fill="#34d399" radius={[0, 4, 4, 0]} barSize={8} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div className="flex h-[280px] items-center justify-center text-sm text-slate-500">暂无逐类指标</div>
          )}
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">混淆矩阵</div>
          {metrics.confusion_matrix?.length ? (
            <ConfusionMatrix matrix={metrics.confusion_matrix} classNames={run.dataset?.class_names || []} />
          ) : (
            <div className="flex h-[280px] items-center justify-center text-sm text-slate-500">暂无混淆矩阵</div>
          )}
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">分类图</div>
            {mapArtifact && (
              <a href={mapArtifact.download_url} className="btn btn-ghost btn-sm">
                <Download size={12} /> PNG
              </a>
            )}
          </div>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-1">
            <ImageLightbox src={mapArtifact?.url || null} alt={`${run.name} 分类图`} className="aspect-square" caption="Prediction" />
            <ImageLightbox
              src={versionInfo?.preview_gt_url || null}
              alt={`${run.name} ground truth`}
              className="aspect-square"
              caption="Ground Truth"
            />
          </div>
        </Panel>
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.35fr_1fr]">
        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">Checkpoints</div>
            <span className="text-[10px] text-slate-500">{checkpoints.length} 个</span>
          </div>
          {checkpoints.length ? (
            <div className="table-wrap border-0">
              <table className="data-table min-w-[520px]">
                <thead>
                  <tr>
                    <th>Epoch</th>
                    <th>类型</th>
                    <th>OA</th>
                    <th>AA</th>
                    <th>下载</th>
                  </tr>
                </thead>
                <tbody>
                  {checkpoints.map((checkpoint) => (
                    <tr key={checkpoint.id}>
                      <td className="mono text-[11px] text-slate-300">{checkpoint.epoch}</td>
                      <td>{checkpoint.is_best ? <Chip tone="mint">best</Chip> : <Chip tone="slate">last</Chip>}</td>
                      <td className="mono text-[11px] text-cyan-200">{formatMetric(checkpoint.metrics?.oa)}</td>
                      <td className="mono text-[11px] text-slate-300">{formatMetric(checkpoint.metrics?.aa)}</td>
                      <td>
                        <a href={checkpoint.download_url} className="btn btn-ghost btn-sm">
                          <Download size={12} />
                        </a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="flex h-32 items-center justify-center text-sm text-slate-500">没有 checkpoint</div>
          )}
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">产物</div>
          <div className="max-h-[260px] space-y-1 overflow-auto">
            {run.artifacts?.map((artifact) => (
              <a
                key={artifact.id}
                href={artifact.download_url}
                className="flex items-center gap-2 rounded-lg border border-line/50 bg-panel2/30 px-2.5 py-2 transition hover:border-cyan/30"
              >
                {artifact.kind.includes("map") ? <ImageIcon size={13} className="text-cyan-300" /> : <GitBranch size={13} className="text-slate-500" />}
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[11px] text-slate-300">{artifact.name}</div>
                  <div className="text-[9px] text-slate-600">{artifact.kind}</div>
                </div>
                <Download size={12} className="text-slate-500" />
              </a>
            ))}
          </div>
        </Panel>
      </div>

      <Panel className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <FlaskConical size={15} className="text-cyan-300" /> 运行日志
          </div>
          <div className="flex items-center gap-2 text-[10px] text-slate-500">
            {active && <span className="text-mint">streaming</span>}
            <span>{logs.split("\n").length} lines</span>
          </div>
        </div>
        <div className="p-3">
          <LogViewer text={logs} streaming={active} height="h-[440px]" />
        </div>
      </Panel>

      <Modal open={inferenceOpen} onClose={() => setInferenceOpen(false)} title="从 checkpoint 生成分类图">
        <div className="space-y-4">
          <div>
            <label className="label">Checkpoint</label>
            <select className="select" value={checkpointId ?? ""} onChange={(event) => setCheckpointId(Number(event.target.value))}>
              {checkpoints.map((checkpoint) => (
                <option key={checkpoint.id} value={checkpoint.id}>
                  epoch {checkpoint.epoch} {checkpoint.is_best ? "(best)" : ""} · OA {formatMetric(checkpoint.metrics?.oa)}
                </option>
              ))}
            </select>
          </div>
          <div className="rounded-lg border border-line/60 bg-panel2/40 p-3 text-[11px] leading-5 text-slate-400">
            推理会加载该 checkpoint，对数据集版本中所有标注像素重新预测，生成分类图与精度指标。结果作为新的 inference run 保存。
          </div>
          <div className="flex justify-end gap-2">
            <button className="btn" onClick={() => setInferenceOpen(false)}>取消</button>
            <button className="btn btn-primary" onClick={submitInference} disabled={!checkpointId || inferring}>
              {inferring && <Spinner className="h-3.5 w-3.5" />}
              开始推理
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
