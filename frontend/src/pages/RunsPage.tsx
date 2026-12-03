import { useQuery } from "@tanstack/react-query";
import { FlaskConical, GitCompareArrows, Layers3, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { RunTable } from "../components/RunTable";
import { Chip, EmptyState, PageHeader, Panel, Progress, Spinner } from "../components/ui";
import { formatMetric, statusMeta } from "../lib/format";

const STATUS_OPTIONS = [
  ["", "全部状态"],
  ["running", "训练中"],
  ["queued", "排队中"],
  ["completed", "已完成"],
  ["failed", "失败"],
  ["cancelled", "已取消"],
];

export default function RunsPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"runs" | "groups">("runs");
  const [status, setStatus] = useState("");
  const [modelId, setModelId] = useState("");
  const [datasetId, setDatasetId] = useState("");
  const [stage, setStage] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<number>>(new Set());

  const { data, isLoading } = useQuery({
    queryKey: ["runs", status, modelId, datasetId, stage, query],
    queryFn: () =>
      api.runs({
        status: status || undefined,
        model_id: modelId || undefined,
        dataset_id: datasetId || undefined,
        stage: stage || undefined,
        q: query || undefined,
        limit: 200,
      }),
    refetchInterval: (queryData) =>
      queryData.state.data?.items?.some((item) => ["running", "starting", "queued"].includes(item.status)) ? 5000 : false,
  });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: datasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const { data: groups, isLoading: groupsLoading } = useQuery({ queryKey: ["groups"], queryFn: api.groups });

  const runs = data?.items || [];
  const toggle = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else if (next.size < 8) next.add(id);
      return next;
    });
  };
  const selectedRuns = useMemo(() => runs.filter((run) => selected.has(run.id)), [runs, selected]);

  const compare = () => {
    if (selected.size < 2) return;
    navigate(`/compare?runs=${Array.from(selected).join(",")}`);
  };

  return (
    <div className="fade-in page-stack">
      <PageHeader
        eyebrow="Experiments"
        title="实验"
        subtitle="每个实验绑定数据集版本、split、模型和参数。多 seed 实验会自动归入同一个实验组。"
        actions={
          <>
            {selected.size >= 2 && (
              <button className="btn" onClick={compare}>
                <GitCompareArrows size={15} /> 对比所选 ({selected.size})
              </button>
            )}
            <button className="btn btn-primary" onClick={() => navigate("/runs/new")}>
              <Plus size={15} /> 新建实验
            </button>
          </>
        }
      />

      <div className="flex items-center gap-2 border-b border-line/60">
        <button
          className={`border-b-2 px-3 py-2 text-sm ${tab === "runs" ? "border-cyan text-cyan-200" : "border-transparent text-slate-500 hover:text-slate-300"}`}
          onClick={() => setTab("runs")}
        >
          实验 ({data?.total ?? 0})
        </button>
        <button
          className={`border-b-2 px-3 py-2 text-sm ${tab === "groups" ? "border-cyan text-cyan-200" : "border-transparent text-slate-500 hover:text-slate-300"}`}
          onClick={() => setTab("groups")}
        >
          实验组 ({groups?.length ?? 0})
        </button>
      </div>

      {tab === "runs" ? (
        <>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
            <div className="relative xl:col-span-2">
              <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
              <input className="input pl-9" placeholder="搜索实验名称" value={query} onChange={(event) => setQuery(event.target.value)} />
            </div>
            <select className="select" value={status} onChange={(event) => setStatus(event.target.value)}>
              {STATUS_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <select className="select" value={modelId} onChange={(event) => setModelId(event.target.value)}>
              <option value="">全部模型</option>
              {models?.map((model) => (
                <option key={model.id} value={model.id}>
                  {model.name}
                </option>
              ))}
            </select>
            <select className="select" value={datasetId} onChange={(event) => setDatasetId(event.target.value)}>
              <option value="">全部数据集</option>
              {datasets?.map((dataset) => (
                <option key={dataset.id} value={dataset.id}>
                  {dataset.name}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center justify-between">
            <div className="text-[11px] text-slate-500">
              {selected.size ? `已选 ${selected.size} 个实验` : "勾选 2–8 个实验进行对比"}
            </div>
            <input
              className="input max-w-[180px]"
              placeholder="按 stage 筛选"
              value={stage}
              onChange={(event) => setStage(event.target.value)}
            />
          </div>
          <Panel className="overflow-hidden">
            {isLoading ? (
              <div className="flex h-40 items-center justify-center gap-2 text-sm text-slate-500">
                <Spinner /> 加载实验…
              </div>
            ) : (
              <RunTable runs={runs} selected={selected} onToggle={toggle} />
            )}
          </Panel>
          {selectedRuns.length > 0 && (
            <div className="text-[11px] text-slate-500">
              已选：{selectedRuns.map((run) => `#${run.id}`).join("、")}
            </div>
          )}
        </>
      ) : (
        <div className="space-y-4">
          {groupsLoading ? (
            <div className="flex h-40 items-center justify-center gap-2 text-sm text-slate-500">
              <Spinner /> 加载实验组…
            </div>
          ) : groups?.length ? (
            groups.map((group) => (
              <Panel key={group.id} className="p-4">
                <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
                  <div>
                    <Link to={`/groups/${group.id}`} className="text-sm font-semibold text-slate-100 hover:text-cyan-200">
                      {group.name}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px] text-slate-500">
                      <Chip tone="slate">{group.model?.name || "—"}</Chip>
                      <Chip tone="slate">{group.run_count} runs</Chip>
                      <Chip tone="cyan">seeds {group.seeds.join(", ")}</Chip>
                      {group.stage && <Chip tone="violet">{group.stage}</Chip>}
                    </div>
                  </div>
                  <div className="flex items-center gap-4">
                    {(["oa", "aa", "kappa"] as const).map((metric) => (
                      <div key={metric} className="text-right">
                        <div className="mono text-lg font-semibold text-cyan-200">
                          {formatMetric(group.aggregate[metric]?.mean)}
                        </div>
                        <div className="text-[9px] uppercase tracking-wider text-slate-500">
                          {metric} mean ±{formatMetric(group.aggregate[metric]?.std)}
                        </div>
                      </div>
                    ))}
                    <Link className="btn btn-sm" to={`/compare?groups=${group.id}`}>
                      <GitCompareArrows size={12} /> 对比
                    </Link>
                  </div>
                </div>
                <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {group.runs.map((run) => {
                    const meta = statusMeta(run.status);
                    return (
                      <Link key={run.id} to={`/runs/${run.id}`} className="rounded-lg border border-line/60 bg-panel2/30 p-2.5 transition hover:border-cyan/30">
                        <div className="flex items-center justify-between">
                          <span className="mono text-[10px] text-slate-500">seed {run.seed}</span>
                          <span className={`chip ${meta.className}`}>{meta.label}</span>
                        </div>
                        <div className="mono mt-1 text-sm text-slate-200">{formatMetric(run.metrics?.oa)}</div>
                        <Progress value={Number(run.metrics?.oa || 0)} className="mt-1" />
                      </Link>
                    );
                  })}
                </div>
              </Panel>
            ))
          ) : (
            <EmptyState icon={<Layers3 size={22} />} title="还没有实验组" description="在新建实验时设置 repeat > 1，会自动生成多 seed 实验组。" />
          )}
        </div>
      )}
    </div>
  );
}
