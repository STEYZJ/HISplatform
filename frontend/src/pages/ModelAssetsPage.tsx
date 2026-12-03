import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Download,
  ExternalLink,
  Image as ImageIcon,
  Pencil,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { ImageLightbox } from "../components/ImageLightbox";
import { Chip, EmptyState, MetricCard, Modal, PageHeader, Panel, Spinner } from "../components/ui";
import { cn, formatDate, formatMetric, metricTone } from "../lib/format";
import type { ModelAsset } from "../types";

export default function ModelAssetsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [modelFilter, setModelFilter] = useState("");
  const [datasetFilter, setDatasetFilter] = useState("");
  const [renameTarget, setRenameTarget] = useState<ModelAsset | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renaming, setRenaming] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ["model-assets", modelFilter, datasetFilter, query],
    queryFn: () =>
      api.modelAssets({
        model_id: modelFilter || undefined,
        dataset_id: datasetFilter || undefined,
        q: query || undefined,
        limit: 200,
      }),
  });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: datasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const assets = data?.items || [];

  const best = useMemo(
    () =>
      assets.reduce(
        (current, asset) =>
          Number(asset.metrics?.oa ?? -1) > Number(current?.metrics?.oa ?? -1) ? asset : current,
        null as ModelAsset | null,
      ),
    [assets],
  );

  const openRename = (asset: ModelAsset) => {
    setRenameTarget(asset);
    setRenameValue(asset.name);
  };

  const submitRename = async () => {
    if (!renameTarget) return;
    setRenaming(true);
    try {
      await api.renameModelAsset(renameTarget.id, renameValue.trim());
      toast.success("模型已重命名", { description: "历史 checkpoint 不会被覆盖" });
      setRenameTarget(null);
      queryClient.invalidateQueries({ queryKey: ["model-assets"] });
    } catch (error) {
      toast.error("重命名失败", { description: (error as Error).message });
    } finally {
      setRenaming(false);
    }
  };

  const remove = async (asset: ModelAsset) => {
    if (!window.confirm(`删除模型资产「${asset.name}」？训练记录和 checkpoint 会保留。`)) return;
    try {
      await api.deleteModelAsset(asset.id);
      toast.success("模型资产已删除");
      queryClient.invalidateQueries({ queryKey: ["model-assets"] });
    } catch (error) {
      toast.error("删除失败", { description: (error as Error).message });
    }
  };

  return (
    <div className="fade-in space-y-6">
      <PageHeader
        eyebrow="Model Assets"
        title="模型资产"
        subtitle="每次训练完成都会生成一个独立、不可变的模型资产。可以重命名、下载权重、回到对应实验，历史版本不会互相覆盖。"
        actions={
          <Link className="btn btn-primary" to="/runs/new">
            <Sparkles size={15} /> 训练新模型
          </Link>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label="模型资产" value={assets.length} hint="每次训练一个" />
        <MetricCard label="最高 OA" value={formatMetric(best?.metrics?.oa)} unit="%" tone={metricTone(best?.metrics?.oa)} hint={best?.name || "等待第一次训练"} />
        <MetricCard label="覆盖模型" value={new Set(assets.map((asset) => asset.model?.id)).size} hint="去重后的基础模型" />
        <MetricCard label="覆盖数据集" value={new Set(assets.map((asset) => asset.dataset?.id)).size} hint="去重后的数据集" />
      </div>

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        <div className="relative xl:col-span-2">
          <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            className="input pl-9"
            placeholder="搜索模型名称或备注"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <select className="select" value={modelFilter} onChange={(event) => setModelFilter(event.target.value)}>
          <option value="">全部基础模型</option>
          {models?.map((model) => (
            <option key={model.id} value={model.id}>
              {model.name}
            </option>
          ))}
        </select>
        <select className="select" value={datasetFilter} onChange={(event) => setDatasetFilter(event.target.value)}>
          <option value="">全部数据集</option>
          {datasets?.map((dataset) => (
            <option key={dataset.id} value={dataset.id}>
              {dataset.name}
            </option>
          ))}
        </select>
      </div>

      {isLoading ? (
        <div className="flex h-48 items-center justify-center gap-2 text-sm text-slate-500">
          <Spinner /> 加载模型资产…
        </div>
      ) : assets.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {assets.map((asset) => (
            <Panel key={asset.id} className="group flex flex-col overflow-hidden">
              <div className="relative h-36 border-b border-line/60 bg-black/30">
                <ImageLightbox
                  src={asset.map_url}
                  alt={`${asset.name} classification map`}
                  className="h-full w-full border-0"
                />
                {!asset.map_url && (
                  <div className="flex h-full items-center justify-center text-slate-600">
                    <ImageIcon size={24} />
                  </div>
                )}
                <div className="absolute left-3 top-3 flex gap-1">
                  <Chip tone="cyan">#{asset.id}</Chip>
                  {asset.checkpoint ? <Chip tone="mint">有权重</Chip> : <Chip tone="amber">无权重</Chip>}
                </div>
              </div>
              <div className="flex flex-1 flex-col p-4">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <button
                      onClick={() => openRename(asset)}
                      className="group/name flex max-w-full items-center gap-1.5 text-left text-[14px] font-semibold text-slate-100 hover:text-cyan-200"
                      title="重命名"
                    >
                      <span className="truncate">{asset.name}</span>
                      <Pencil size={11} className="shrink-0 text-slate-600 opacity-0 transition group-hover/name:opacity-100" />
                    </button>
                    <div className="mt-0.5 text-[10px] text-slate-500">
                      {asset.model?.name || "—"} · {asset.dataset?.name || "—"} v{asset.dataset?.version ?? "?"}
                    </div>
                  </div>
                </div>
                <div className="mt-3 grid grid-cols-3 gap-2">
                  {(["oa", "aa", "kappa"] as const).map((key) => (
                    <div key={key} className="rounded-lg border border-line/50 bg-panel2/40 px-1 py-1.5 text-center">
                      <div className={cn("mono text-[13px] font-semibold", metricTone(asset.metrics?.[key]))}>
                        {formatMetric(asset.metrics?.[key])}
                      </div>
                      <div className="text-[9px] uppercase tracking-wider text-slate-500">{key}</div>
                    </div>
                  ))}
                </div>
                <div className="mt-3 flex items-center justify-between text-[10px] text-slate-500">
                  <span>seed {asset.run?.seed ?? "—"}</span>
                  <span>{formatDate(asset.created_at)}</span>
                </div>
                <div className="mt-4 flex items-center gap-1 border-t border-line/50 pt-3">
                  <button className="btn btn-ghost btn-sm" onClick={() => openRename(asset)}>
                    <Pencil size={12} /> 重命名
                  </button>
                  {asset.run_id && (
                    <Link className="btn btn-ghost btn-sm" to={`/runs/${asset.run_id}`}>
                      <ExternalLink size={12} /> 实验
                    </Link>
                  )}
                  {asset.checkpoint && (
                    <a className="btn btn-ghost btn-sm" href={asset.checkpoint.download_url} title="下载 checkpoint">
                      <Download size={12} />
                    </a>
                  )}
                  <button className="btn btn-ghost btn-sm ml-auto text-rose-300" onClick={() => remove(asset)}>
                    <Trash2 size={12} />
                  </button>
                </div>
              </div>
            </Panel>
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Sparkles size={22} />}
          title="还没有模型资产"
          description="完成一次训练后，平台会自动创建模型资产；每次训练都是新模型，不会覆盖旧模型。"
          action={<Link className="btn btn-primary" to="/runs/new">开始训练</Link>}
        />
      )}

      <Modal open={Boolean(renameTarget)} onClose={() => setRenameTarget(null)} title="重命名模型资产">
        <div className="space-y-4">
          <div>
            <label className="label">模型名称</label>
            <input
              className="input"
              autoFocus
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") submitRename();
              }}
            />
          </div>
          <p className="text-[11px] leading-5 text-slate-500">
            重命名只改变模型资产的显示名称；训练记录、checkpoint 文件和指标保持不变，也不会影响其他模型资产。
          </p>
          <div className="flex justify-end gap-2">
            <button className="btn" onClick={() => setRenameTarget(null)}>取消</button>
            <button className="btn btn-primary" onClick={submitRename} disabled={!renameValue.trim() || renaming}>
              {renaming && <Spinner className="h-3.5 w-3.5" />}
              保存名称
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
