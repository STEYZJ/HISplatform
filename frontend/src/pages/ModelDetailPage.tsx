import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Boxes, Cpu, FlaskConical, FolderCode, Stethoscope, Tag } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { Chip, EmptyState, InfoRow, PageHeader, Panel, Spinner, StatusBadge } from "../components/ui";
import { formatDate } from "../lib/format";

export default function ModelDetailPage() {
  const { id } = useParams();
  const modelId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [checking, setChecking] = useState(false);
  const { data: model, isLoading } = useQuery({
    queryKey: ["model", modelId],
    queryFn: () => api.model(modelId),
    enabled: Number.isFinite(modelId),
  });

  if (isLoading || !model) {
    return (
      <div className="flex h-60 items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 加载模型…
      </div>
    );
  }

  const doctor = async () => {
    setChecking(true);
    try {
      const result = await api.doctorModel(model.id);
      if (result.ok) toast.success("环境自检通过");
      else toast.error("环境未就绪", { description: result.checks?.filter((c: any) => !c.ok).map((c: any) => `${c.name}: ${c.detail}`).join("\n") });
      queryClient.invalidateQueries({ queryKey: ["model", model.id] });
    } catch (error) {
      toast.error("自检失败", { description: (error as Error).message });
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="fade-in page-stack">
      <button className="btn btn-ghost btn-sm" onClick={() => navigate("/models")}>
        <ArrowLeft size={14} /> 模型库
      </button>

      <PageHeader
        eyebrow={model.family}
        title={model.name}
        subtitle={model.description || "暂无描述"}
        actions={
          <>
            <button className="btn" onClick={doctor} disabled={checking}>
              {checking ? <Spinner className="h-3.5 w-3.5" /> : <Stethoscope size={15} />}
              环境自检
            </button>
            <Link className="btn btn-primary" to={`/runs/new?model_id=${model.id}`}>
              <FlaskConical size={15} /> 新建实验
            </Link>
          </>
        }
      />

      <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <div className="space-y-5">
          <Panel className="p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="text-sm font-semibold text-slate-100">可调参数</div>
              <Chip tone="slate">{model.param_schema.length} 个</Chip>
            </div>
            {model.param_schema.length ? (
              <div className="table-wrap border-0">
                <table className="data-table min-w-[620px]">
                  <thead>
                    <tr>
                      <th>参数</th>
                      <th>类型</th>
                      <th>默认值</th>
                      <th>范围 / 选项</th>
                    </tr>
                  </thead>
                  <tbody>
                    {model.param_schema.map((param) => (
                      <tr key={param.key}>
                        <td>
                          <div className="text-[12px] text-slate-200">{param.label}</div>
                          <div className="mono text-[10px] text-slate-500">
                            {param.key}
                            {param.cli ? ` · ${param.cli}` : ""}
                          </div>
                        </td>
                        <td className="mono text-[11px] text-slate-400">{param.type}</td>
                        <td className="mono text-[11px] text-cyan-200">
                          {param.default === undefined ? "—" : String(param.default)}
                        </td>
                        <td className="text-[10px] text-slate-500">
                          {param.choices?.join(" / ") ||
                            [param.min !== undefined ? `min ${param.min}` : "", param.max !== undefined ? `max ${param.max}` : ""]
                              .filter(Boolean)
                              .join(" · ") ||
                            param.help ||
                            "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="text-sm text-slate-500">该模型没有额外参数。</div>
            )}
          </Panel>

          <Panel className="p-4">
            <div className="mb-3 text-sm font-semibold text-slate-100">最近实验</div>
            {model.last_run ? (
              <Link to={`/runs/${model.last_run.id}`} className="block rounded-xl border border-line/60 bg-panel2/40 p-3 transition hover:border-cyan/30">
                <div className="flex items-center justify-between">
                  <div className="text-[13px] text-slate-200">{model.last_run.name}</div>
                  <StatusBadge status={model.last_run.status} />
                </div>
                <div className="mt-2 flex items-center gap-4 text-[11px] text-slate-500">
                  <span>OA {model.last_run.metrics?.oa?.toFixed?.(2) ?? "—"}</span>
                  <span>seed {model.last_run.seed}</span>
                  <span>{formatDate(model.last_run.created_at)}</span>
                </div>
              </Link>
            ) : (
              <EmptyState icon={<FlaskConical size={20} />} title="还没有实验" description="用这个模型创建第一个实验。" />
            )}
          </Panel>
        </div>

        <div className="space-y-5">
          <Panel className="p-4">
            <div className="mb-2 text-sm font-semibold text-slate-100">模型信息</div>
            <InfoRow label="状态" value={<StatusBadge status={model.status} />} />
            <InfoRow label="来源" value={model.source_type === "native" ? "平台原生" : "外部仓库适配器"} />
            <InfoRow label="Family" value={model.family} />
            <InfoRow label="支持数据集" value={model.supported_datasets.includes("*") ? "全部" : model.supported_datasets.join(", ")} />
            <InfoRow label="Run 数" value={model.run_count ?? 0} />
            <InfoRow label="更新时间" value={formatDate(model.updated_at)} />
            {model.status_detail && (
              <div className="mt-3 whitespace-pre-wrap rounded-lg border border-rose-500/20 bg-rose-500/5 p-2.5 text-[10px] leading-5 text-rose-200/80">
                {model.status_detail}
              </div>
            )}
          </Panel>

          <Panel className="p-4">
            <div className="mb-2 text-sm font-semibold text-slate-100">运行配置</div>
            <InfoRow label="入口" value={model.entry || "platform native"} />
            <InfoRow label="Python" value={model.python_path || "hsi-platform env"} />
            <InfoRow label="源码" value={model.source_path || "—"} />
            <InfoRow label="适配器" value={model.adapter_file || "—"} />
            <div className="mt-3 flex flex-wrap gap-1">
              {Object.entries(model.capabilities || {}).map(([key, value]) => (
                <Chip key={key} tone={value ? "mint" : "slate"}>
                  {key}: {String(value)}
                </Chip>
              ))}
            </div>
          </Panel>

          <Panel className="p-4">
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Tag size={14} className="text-cyan-300" /> 默认参数
            </div>
            <pre className="mono max-h-[260px] overflow-auto rounded-lg border border-line/60 bg-ink/60 p-3 text-[10px] leading-5 text-slate-300">
              {JSON.stringify(model.defaults || {}, null, 2)}
            </pre>
          </Panel>
        </div>
      </div>
    </div>
  );
}
