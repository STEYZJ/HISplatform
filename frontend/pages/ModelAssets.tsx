import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { RiArrowDownSLine, RiArrowUpSLine, RiSparkling2Line } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Chip } from "@/components/base/badges/chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Tabs, Tab, TabList, TabPanel } from "@/components/base/tabs/tabs";
import { AssetTable } from "@/src/components/AssetTable";
import { EMPTY_MODEL_ASSET_FILTERS, ModelAssetFilterBar, modelAssetFilterParams, type ModelAssetFilterState } from "@/src/components/ModelAssetFilterBar";
import { EmptyState, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";
import type { ModelAsset, ModelAssetGroup } from "@/types";

const PAGE_SIZE = 50;
const RECORD_PAGE_SIZE = 25;

function RecordTable({ baseModel, filters, onRename, canManage }: { baseModel: string; filters: ModelAssetFilterState; onRename: (asset: ModelAsset) => void; canManage: boolean }) {
  const [page, setPage] = useState(0);
  const params = modelAssetFilterParams(filters);
  const { data, isLoading } = useQuery({
    queryKey: ["model-assets", "records", baseModel, filters, page],
    queryFn: () => api.modelAssets({ ...params, base_model: filters.baseModel || baseModel, limit: RECORD_PAGE_SIZE, offset: page * RECORD_PAGE_SIZE }),
  });
  const assets = data?.items || [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / RECORD_PAGE_SIZE));
  if (isLoading) return <div className="py-10 text-center text-body-regular text-text-tertiary">加载实验记录…</div>;
  if (!assets.length) return <EmptyState title="这个模型还没有实验记录" description="训练完成后会自动生成。 " />;
  return (
    <div>
      <AssetTable assets={assets} onRename={onRename} compact grouped canManage={canManage} />
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-border-secondary pt-3">
        <span className="text-caption-1-medium text-text-tertiary">
          第 {page * RECORD_PAGE_SIZE + 1}–{Math.min((page + 1) * RECORD_PAGE_SIZE, total)} 条，共 {total} 条实验记录
        </span>
        <div className="flex items-center gap-2">
          <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
          <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {pageCount}</span>
          <Button size="small" variant="secondary" disabled={page + 1 >= pageCount} onClick={() => setPage((value) => value + 1)}>下一页</Button>
        </div>
      </div>
    </div>
  );
}

function ModelGroup({ group, filters, onRename, canManage }: { group: ModelAssetGroup; filters: ModelAssetFilterState; onRename: (asset: ModelAsset) => void; canManage: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <Surface className="overflow-hidden p-0">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-4 p-4 text-left transition hover:bg-background-secondary-hover sm:flex-nowrap"
      >
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-title-3-semibold text-text-primary">{group.model.name}</span>
            <span className="font-mono text-caption-1-medium text-text-tertiary">{group.model.slug}</span>
            <Chip variant="caption" color="neutral">{group.model.family}</Chip>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption-1-medium text-text-tertiary">
            <span>{group.variants.length} 个代码变体</span>
            <span>{group.asset_count} 条实验记录</span>
            <span>{group.dataset_count} 个数据集</span>
            <span>{group.seed_count} 个种子</span>
            {group.latest_created_at && <span>最近 {group.latest_created_at.slice(0, 10)}</span>}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {group.datasets.slice(0, 5).map((dataset) => (
              <Chip key={dataset.id} variant="caption" color="blue">{dataset.name}</Chip>
            ))}
            {group.datasets.length > 5 && <Chip variant="caption" color="neutral">+{group.datasets.length - 5}</Chip>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-4">
          <div className="text-right">
            <div className="text-caption-2-medium text-text-tertiary">最佳 OA</div>
            <div className="font-mono text-title-2-medium tabular-nums text-text-primary">{formatMetric(group.best_oa)}</div>
          </div>
          <span className="flex items-center gap-1 text-caption-1-medium text-accent-400">
            {open ? "收起" : "展开实验记录"}
            {open ? <RiArrowUpSLine className="size-4" /> : <RiArrowDownSLine className="size-4" />}
          </span>
        </div>
      </button>
      {open && (
        <div className="border-t border-border-secondary p-4">
          <div className="mb-4 flex flex-col gap-2">
            <span className="text-caption-2-medium uppercase text-text-tertiary">代码变体 · 模型代码实现</span>
            <div className="flex flex-wrap gap-1.5">
              {group.variants.map((variant) => (
                <Link
                  key={variant.id}
                  to={`/models/${variant.id}`}
                  title={variant.source_path}
                  className="rounded-lg border border-border-secondary bg-background-primary-default px-2.5 py-1.5 text-caption-1-medium text-text-secondary transition hover:bg-background-secondary-hover hover:text-accent-400"
                >
                  {variant.name}
                  {variant.variant_label ? ` · ${variant.variant_label}` : ""}
                </Link>
              ))}
            </div>
          </div>
          <RecordTable baseModel={group.base_model} filters={filters} onRename={onRename} canManage={canManage} />
        </div>
      )}
    </Surface>
  );
}

export default function ModelAssetsPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [view, setView] = useState<"groups" | "all">("groups");
  const [filters, setFilters] = useState<ModelAssetFilterState>({ ...EMPTY_MODEL_ASSET_FILTERS });
  const [page, setPage] = useState(0);
  const [renameTarget, setRenameTarget] = useState<ModelAsset | null>(null);
  const [name, setName] = useState("");

  const filterParams = modelAssetFilterParams(filters);
  const groupsQuery = useQuery({
    queryKey: ["model-asset-groups", filters],
    queryFn: () => api.modelAssetGroups(filterParams),
  });
  const flatQuery = useQuery({
    queryKey: ["model-assets", "flat", filters, page],
    queryFn: () => api.modelAssets({ ...filterParams, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
    enabled: view === "all",
  });

  const groups = groupsQuery.data?.items || [];
  const assets = flatQuery.data?.items || [];
  const total = flatQuery.data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const groupRecordTotal = groups.reduce((sum, group) => sum + group.asset_count, 0);
  const recordTotal = view === "all" ? total : groupRecordTotal;

  const rename = async () => {
    if (!renameTarget || !name.trim()) return;
    try {
      await api.renameModelAsset(renameTarget.id, name.trim());
      toast("模型已重命名");
      setRenameTarget(null);
      queryClient.invalidateQueries({ queryKey: ["model-assets"] });
      queryClient.invalidateQueries({ queryKey: ["model-asset-groups"] });
    } catch (error) {
      toast(`重命名失败：${(error as Error).message}`);
    }
  };

  return (
    <AppFrame title="模型资产" eyebrow="模型资产" actions={canEdit ? <Link to="/runs/new"><Button leadingIcon={RiSparkling2Line}>训练新模型</Button></Link> : undefined}>
      <Surface className="flex flex-col gap-3">
        <ModelAssetFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} />
        <div className="flex justify-end text-body-regular text-text-tertiary">
          <span className="font-mono text-text-primary">{groups.length}</span>&nbsp;个模型 ·&nbsp;
          <span className="font-mono text-text-primary">{recordTotal}</span>&nbsp;条实验记录
        </div>
      </Surface>

      <Tabs selectedKey={view} onSelectionChange={(key) => setView(key as "groups" | "all")}>
        <TabList aria-label="模型资产视图">
          <Tab id="groups">按模型分组</Tab>
          <Tab id="all">全部实验记录</Tab>
        </TabList>
        <TabPanel id="groups" className="flex flex-col gap-3">
          {groupsQuery.isLoading ? (
            <Surface><div className="py-16 text-center text-text-tertiary">加载模型分组…</div></Surface>
          ) : groups.length ? (
            groups.map((group) => <ModelGroup key={group.model.id} group={group} filters={filters} onRename={(asset) => { setRenameTarget(asset); setName(asset.name); }} canManage={canEdit} />)
          ) : (
            <Surface><EmptyState icon={<RiSparkling2Line className="size-6" />} title="没有匹配的模型" description="换个关键词，或先完成一次训练。" action={canEdit ? <Link to="/runs/new"><Button>开始训练</Button></Link> : undefined} /></Surface>
          )}
          {!groupsQuery.isLoading && groups.length > 0 && (
            <div className="text-center text-caption-1-medium text-text-tertiary">
              共 {groups.length} 个模型、{recordTotal} 条实验记录；展开任一模型查看代码变体和实验记录。
            </div>
          )}
        </TabPanel>
        <TabPanel id="all" className="flex flex-col gap-4">
          <Surface>
            {flatQuery.isLoading ? <div className="py-16 text-center text-text-tertiary">加载实验记录…</div> : assets.length ? (
              <AssetTable assets={assets} onRename={(asset) => { setRenameTarget(asset); setName(asset.name); }} canManage={canEdit} />
            ) : (
              <EmptyState icon={<RiSparkling2Line className="size-6" />} title="还没有实验记录" description="每次训练完成都会生成一条实验记录；重命名不会覆盖历史模型。" action={canEdit ? <Link to="/runs/new"><Button>开始训练</Button></Link> : undefined} />
            )}
            {assets.length ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-border-secondary pt-3">
                <span className="text-caption-1-medium text-text-tertiary">
                  第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, total)} 条，共 {total} 条
                </span>
                <div className="flex items-center gap-2">
                  <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
                  <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {pageCount}</span>
                  <Button size="small" variant="secondary" disabled={page + 1 >= pageCount} onClick={() => setPage((value) => value + 1)}>下一页</Button>
                </div>
              </div>
            ) : null}
          </Surface>
        </TabPanel>
      </Tabs>

      <Modal isOpen={Boolean(renameTarget)} onOpenChange={(open) => { if (!open) setRenameTarget(null); }}>
        <ModalHeader title="重命名模型资产" description="只修改显示名称，checkpoint 和指标不变。" />
        <ModalBody><Input label="模型名称" value={name} onChange={setName} /></ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setRenameTarget(null)}>取消</Button>
          <Button onClick={rename} disabled={!name.trim()}>保存名称</Button>
        </ModalFooter>
      </Modal>
    </AppFrame>
  );
}
