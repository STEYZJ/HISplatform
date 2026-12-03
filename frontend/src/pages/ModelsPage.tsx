import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Boxes, Cpu, PackageOpen, RefreshCw, Search, Stethoscope, UploadCloud } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { Chip, EmptyState, PageHeader, Panel, Spinner, StatusBadge } from "../components/ui";
import { ModelImportModal } from "../components/ModelImportModal";
import { cn } from "../lib/format";

export default function ModelsPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [doctorId, setDoctorId] = useState<number | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const models = useMemo(
    () =>
      (data || []).filter((item) =>
        `${item.name} ${item.slug} ${item.family}`.toLowerCase().includes(query.trim().toLowerCase()),
      ),
    [data, query],
  );
  const grouped = useMemo(() => {
    const map: Record<string, typeof models> = {};
    models.forEach((model) => {
      (map[model.family] ||= []).push(model);
    });
    return Object.entries(map).sort(([a], [b]) => a.localeCompare(b));
  }, [models]);

  const sync = async () => {
    setSyncing(true);
    try {
      await api.syncModels();
      toast.success("模型库已同步");
      queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (error) {
      toast.error("同步失败", { description: (error as Error).message });
    } finally {
      setSyncing(false);
    }
  };

  const doctor = async (id: number) => {
    setDoctorId(id);
    try {
      const result = await api.doctorModel(id);
      if (result.ok) toast.success("环境自检通过");
      else toast.error("环境未就绪", { description: result.checks?.filter((c: any) => !c.ok).map((c: any) => c.name).join(", ") });
      queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (error) {
      toast.error("自检失败", { description: (error as Error).message });
    } finally {
      setDoctorId(null);
    }
  };

  return (
    <div className="fade-in page-stack">
      <PageHeader
        eyebrow="Model Zoo"
        title="模型库"
        subtitle="原生模型由平台统一训练；对比模型通过只读适配器调用各自仓库和 conda 环境。"
        actions={
          <>
            <Link className="btn" to="/model-assets">
              <PackageOpen size={15} /> 训练模型资产
            </Link>
            <button className="btn" onClick={() => setImportOpen(true)}>
              <UploadCloud size={15} /> 导入模型包
            </button>
            <button className="btn" onClick={sync} disabled={syncing}>
              {syncing ? <Spinner className="h-3.5 w-3.5" /> : <RefreshCw size={15} />}
              同步模型库
            </button>
          </>
        }
      />

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative max-w-sm flex-1">
          <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input className="input pl-9" placeholder="搜索模型名称、family" value={query} onChange={(event) => setQuery(event.target.value)} />
        </div>
        <div className="text-[11px] text-slate-500">{models.length} 个模型 · {grouped.length} 个家族</div>
      </div>

      {isLoading ? (
        <div className="flex h-40 items-center justify-center gap-2 text-sm text-slate-500">
          <Spinner /> 加载模型库…
        </div>
      ) : models.length ? (
        <div className="space-y-8">
          {grouped.map(([family, items]) => (
            <div key={family}>
              <div className="mb-3 flex items-center gap-3">
                <h2 className="text-[13px] font-semibold text-slate-200">{family}</h2>
                <div className="h-px flex-1 bg-line/60" />
                <span className="text-[10px] text-slate-500">{items.length}</span>
              </div>
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {items.map((model) => (
                  <Panel key={model.id} className="panel-hover group flex h-full flex-col p-4">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <Link to={`/models/${model.id}`} className="text-[15px] font-semibold text-slate-100 hover:text-cyan-200">
                          {model.name}
                        </Link>
                        <div className="mono mt-0.5 text-[10px] text-slate-500">{model.slug}</div>
                      </div>
                      <StatusBadge status={model.status} />
                    </div>
                    <p className="mt-2 line-clamp-2 min-h-[32px] text-[11px] leading-5 text-slate-500">
                      {model.description || "暂无描述"}
                    </p>
                    <div className="mt-3 flex flex-wrap gap-1">
                      <Chip tone={model.source_type === "native" ? "mint" : "violet"}>
                        {model.source_type === "native" ? "原生训练" : "外部适配"}
                      </Chip>
                      <Chip tone="slate">{model.supported_datasets.includes("*") ? "全部数据集" : `${model.supported_datasets.length} 数据集`}</Chip>
                      {Boolean(model.capabilities?.per_epoch_metrics) && <Chip tone="cyan">逐 epoch</Chip>}
                      {Boolean(model.capabilities?.classification_map) && <Chip tone="mint">分类图</Chip>}
                    </div>
                    <div className="mt-4 flex items-center justify-between border-t border-line/50 pt-3">
                      <div className="flex items-center gap-3 text-[10px] text-slate-500">
                        <span className="flex items-center gap-1">
                          <Activity size={11} /> {model.run_count ?? 0} runs
                        </span>
                        <span className="flex items-center gap-1">
                          <Cpu size={11} /> {model.param_schema?.length ?? 0} params
                        </span>
                      </div>
                      <div className="flex gap-1">
                        <button
                          className="btn btn-ghost btn-sm"
                          onClick={() => doctor(model.id)}
                          disabled={doctorId === model.id}
                          title="环境自检"
                        >
                          {doctorId === model.id ? <Spinner className="h-3 w-3" /> : <Stethoscope size={12} />}
                        </button>
                        <Link className="btn btn-sm" to={`/runs/new?model_id=${model.id}`}>
                          新建实验
                        </Link>
                      </div>
                    </div>
                  </Panel>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Boxes size={22} />}
          title={query ? "没有匹配的模型" : "模型库为空"}
          description="点击“同步模型库”加载原生模型和 adapters 目录中的外部适配器。"
          action={
            <button className="btn btn-primary" onClick={sync}>
              <RefreshCw size={14} /> 同步模型库
            </button>
          }
        />
      )}

      <ModelImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={() => {
          queryClient.invalidateQueries({ queryKey: ["models"] });
          queryClient.invalidateQueries({ queryKey: ["system"] });
        }}
      />
    </div>
  );
}
