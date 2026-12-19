import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RiEditLine, RiSparkling2Line } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Chip } from "@/components/base/badges/chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Textarea } from "@/components/base/textarea/textarea";
import { Accordion, AccordionItem } from "@/components/base/accordion/accordion";
import { Tabs, Tab, TabList, TabPanel } from "@/components/base/tabs/tabs";
import { AssetTable } from "@/src/components/AssetTable";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { EMPTY_MODEL_ASSET_FILTERS, ModelAssetFilterBar, modelAssetFilterParams, type ModelAssetFilterState } from "@/src/components/ModelAssetFilterBar";
import { EmptyState, ErrorState, KeyValueTable, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { formatDateTime, formatMetric } from "@/lib/format";
import type { ModelAsset, ModelAssetGroup } from "@/types";

const PAGE_SIZE = 50;
const RECORD_PAGE_SIZE = 25;

function RecordTable({
  baseModel,
  filters,
  onView,
  onEdit,
  onDelete,
  canManage,
  canDelete,
}: {
  baseModel: string;
  filters: ModelAssetFilterState;
  onView: (asset: ModelAsset) => void;
  onEdit: (asset: ModelAsset) => void;
  onDelete: (asset: ModelAsset) => void;
  canManage: boolean;
  canDelete: boolean;
}) {
  const [page, setPage] = useState(0);
  const params = modelAssetFilterParams(filters);
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["model-assets", "records", baseModel, filters, page],
    queryFn: () => api.modelAssets({ ...params, base_model: filters.baseModel || baseModel, limit: RECORD_PAGE_SIZE, offset: page * RECORD_PAGE_SIZE }),
  });
  const assets = data?.items || [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / RECORD_PAGE_SIZE));
  if (isError) return <ErrorState title="加载模型资产失败" error={error} onRetry={() => refetch()} />;
  if (isLoading) return <div className="py-10 text-center text-body-regular text-text-tertiary">加载模型资产…</div>;
  if (!assets.length) return <EmptyState title="这个模型还没有模型资产" description="训练完成后会自动生成。" />;
  return (
    <div>
      <AssetTable assets={assets} onView={onView} onRename={onEdit} onDelete={onDelete} compact grouped canManage={canManage} canDelete={canDelete} />
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 pt-3">
        <span className="text-caption-1-medium text-text-tertiary">
          第 {page * RECORD_PAGE_SIZE + 1}–{Math.min((page + 1) * RECORD_PAGE_SIZE, total)} 个，共 {total} 个模型资产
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

function ModelGroup({
  group,
  filters,
  onView,
  onEdit,
  onDelete,
  canManage,
  canDelete,
}: {
  group: ModelAssetGroup;
  filters: ModelAssetFilterState;
  onView: (asset: ModelAsset) => void;
  onEdit: (asset: ModelAsset) => void;
  onDelete: (asset: ModelAsset) => void;
  canManage: boolean;
  canDelete: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <Accordion variant="contained" className="gap-3 rounded-none bg-transparent p-0">
      <AccordionItem
        id={group.base_model}
        isExpanded={expanded}
        onExpandedChange={setExpanded}
        className="rounded-2xl bg-background-secondary-default"
        title={(
          <span className="flex flex-wrap items-center gap-2">
            <span>{group.model.name}</span>
            <span className="font-mono text-caption-1-medium text-text-tertiary">{group.model.slug}</span>
            <Tag domain="model_family" value={group.model.family} />
          </span>
        )}
        description={(
          <span className="flex w-full flex-col gap-2">
            <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption-1-medium text-text-tertiary">
              <span>{group.variants.length} 个代码变体</span>
              <span>{group.asset_count} 个模型资产</span>
              <span>{group.dataset_count} 个数据集</span>
              <span>{group.seed_count} 个种子</span>
              {group.latest_created_at && <span>最近 {group.latest_created_at.slice(0, 10)}</span>}
              <span className="ms-auto inline-flex items-baseline gap-2">
                <span className="text-caption-2-medium text-text-tertiary">最佳 OA</span>
                <span className="font-mono text-title-3-semibold tabular-nums text-text-primary">{formatMetric(group.best_oa)}</span>
              </span>
            </span>
            <span className="flex flex-wrap gap-1.5">
              {group.datasets.slice(0, 5).map((dataset) => (
                <Chip key={dataset.id} variant="caption" color="blue">{dataset.name}</Chip>
              ))}
              {group.datasets.length > 5 && <Chip variant="caption" color="neutral">+{group.datasets.length - 5}</Chip>}
            </span>
          </span>
        )}
      >
        {expanded && (
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <span className="text-caption-2-medium uppercase text-text-tertiary">代码变体 · 模型代码实现</span>
            <div className="flex flex-wrap gap-1.5">
              {group.variants.map((variant) => (
                <Link
                  key={variant.id}
                  to={`/models/${variant.id}`}
                  title={variant.source_path}
                  className="rounded-lg bg-background-primary-default px-2.5 py-1.5 text-caption-1-medium text-text-secondary transition hover:bg-background-secondary-hover hover:text-accent-400"
                >
                  {variant.name}
                  {variant.variant_label ? ` · ${variant.variant_label}` : ""}
                </Link>
              ))}
            </div>
          </div>
          <RecordTable baseModel={group.base_model} filters={filters} onView={onView} onEdit={onEdit} onDelete={onDelete} canManage={canManage} canDelete={canDelete} />
        </div>
        )}
      </AccordionItem>
    </Accordion>
  );
}

function AssetDetailDialog({
  asset,
  onClose,
  onEdit,
  canManage,
}: {
  asset: ModelAsset | null;
  onClose: () => void;
  onEdit: (asset: ModelAsset) => void;
  canManage: boolean;
}) {
  const detailQuery = useQuery({
    queryKey: ["model-asset", asset?.id],
    queryFn: () => api.modelAsset(asset!.id),
    enabled: Boolean(asset),
  });
  const detail = detailQuery.data;
  return (
    <Modal isOpen={Boolean(asset)} onOpenChange={(open) => { if (!open) onClose(); }} size="lg">
      <ModalHeader title="模型资产详情" description={asset ? `#${asset.id} · ${asset.name}` : undefined} />
      <ModalBody className="flex flex-col gap-4">
        {detailQuery.isLoading ? (
          <div className="py-12 text-center text-body-regular text-text-tertiary">加载模型资产详情…</div>
        ) : detailQuery.isError ? (
          <ErrorState title="加载模型资产失败" error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
        ) : detail ? (
          <>
            <div>
              <KeyValueTable
                ariaLabel="模型资产详情"
                items={[
                  { label: "名称", value: detail.name },
                  { label: "模型", value: detail.model?.name || "—" },
                  { label: "模型变体", value: detail.model?.variant_label || "—" },
                  { label: "数据集", value: detail.dataset ? `${detail.dataset.name} v${detail.dataset.version}` : "—" },
                  { label: "实验", value: detail.run ? `#${detail.run.id} ${detail.run.name} · seed ${detail.run.seed}` : `#${detail.run_id}`, wrap: true },
                  { label: "权重", value: detail.checkpoint ? `epoch ${detail.checkpoint.epoch}` : "无权重文件" },
                  { label: "OA", value: `${formatMetric(detail.metrics?.oa)}%` },
                  { label: "AA", value: `${formatMetric(detail.metrics?.aa)}%` },
                  { label: "Kappa", value: `${formatMetric(detail.metrics?.kappa)}%` },
                  { label: "创建时间", value: formatDateTime(detail.created_at) },
                  { label: "更新时间", value: formatDateTime(detail.updated_at) },
                ]}
              />
            </div>
            <div className="rounded-xl bg-background-primary-default p-3">
              <div className="text-caption-2-medium text-text-tertiary">备注</div>
              <p className="mt-1 whitespace-pre-wrap break-all text-body-regular text-text-secondary">{detail.notes || "暂无备注"}</p>
            </div>
            {detail.map_url && (
              <figure className="overflow-hidden rounded-xl bg-background-primary-default">
                <img src={detail.map_url} alt={`模型资产 #${detail.id} 分类图`} className="max-h-[320px] w-full object-contain" />
                <figcaption className="px-3 py-2 text-caption-1-medium text-text-tertiary">分类图</figcaption>
              </figure>
            )}
            <div>
              <div className="mb-1 text-caption-2-medium text-text-tertiary">参数</div>
              <pre className="max-h-[220px] overflow-auto whitespace-pre-wrap rounded-xl bg-background-primary-default p-3 font-mono text-caption-2-regular text-text-secondary">
                {JSON.stringify(detail.params || {}, null, 2)}
              </pre>
            </div>
          </>
        ) : null}
      </ModalBody>
      <ModalFooter>
        {canManage && detail && (
          <Button variant="secondary" leadingIcon={RiEditLine} onClick={() => onEdit(detail)}>编辑</Button>
        )}
        <Button variant="secondary" onClick={onClose}>关闭</Button>
      </ModalFooter>
    </Modal>
  );
}

function AssetEditDialog({
  asset,
  onClose,
  onSaved,
}: {
  asset: ModelAsset | null;
  onClose: () => void;
  onSaved: (id: number) => void;
}) {
  const detailQuery = useQuery({
    queryKey: ["model-asset", asset?.id],
    queryFn: () => api.modelAsset(asset!.id),
    enabled: Boolean(asset),
  });
  const detail = detailQuery.data;
  const [name, setName] = useState(asset?.name ?? "");
  const [notes, setNotes] = useState(asset?.notes ?? "");
  const [synced, setSynced] = useState<ModelAsset | null>(null);
  const [busy, setBusy] = useState(false);
  if (detail && synced !== detail) {
    setSynced(detail);
    setName(detail.name);
    setNotes(detail.notes || "");
  }
  const loading = detailQuery.isLoading || !detail || !synced || synced.id !== detail.id;
  const save = async () => {
    if (!asset || busy || loading) return;
    if (!name.trim()) {
      toast("模型名称不能为空");
      return;
    }
    setBusy(true);
    try {
      await api.patchModelAsset(asset.id, { name: name.trim(), notes });
      toast("模型资产已更新");
      setSynced(null);
      onSaved(asset.id);
      onClose();
    } catch (err) {
      toast.error(`保存失败：${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal isOpen={Boolean(asset)} onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <ModalHeader title="编辑模型资产" description="修改显示名称和备注，checkpoint 与指标不变。" />
      <ModalBody className="flex flex-col gap-3">
        {detailQuery.isError ? (
          <ErrorState title="加载模型资产失败" error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
        ) : loading ? (
          <div className="py-10 text-center text-body-regular text-text-tertiary">加载模型资产…</div>
        ) : (
          <>
            <Input label="模型名称" value={name} onChange={setName} isDisabled={busy} />
            <Textarea label="备注" rows={4} value={notes} onChange={setNotes} isDisabled={busy} />
          </>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose} disabled={busy}>取消</Button>
        <Button onClick={() => void save()} disabled={busy || loading || !name.trim()}>
          {busy ? "保存中…" : "保存"}
        </Button>
      </ModalFooter>
    </Modal>
  );
}

export default function ModelAssetsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { canEdit, isAdmin } = useAuth();
  const [view, setView] = useState<"groups" | "all">("groups");
  const [filters, setFilters] = useState<ModelAssetFilterState>({ ...EMPTY_MODEL_ASSET_FILTERS });
  const [page, setPage] = useState(0);
  const [detailTarget, setDetailTarget] = useState<ModelAsset | null>(null);
  const [editTarget, setEditTarget] = useState<ModelAsset | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ModelAsset | null>(null);
  const [deleting, setDeleting] = useState(false);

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

  const refreshAssetCaches = (assetId?: number) => {
    queryClient.invalidateQueries({ queryKey: ["model-assets"] });
    queryClient.invalidateQueries({ queryKey: ["model-asset-groups"] });
    if (assetId !== undefined) queryClient.invalidateQueries({ queryKey: ["model-asset", assetId] });
  };

  const openEditFromDetail = (asset: ModelAsset) => {
    setDetailTarget(null);
    setEditTarget(asset);
  };

  const removeAsset = async () => {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    try {
      await api.deleteModelAsset(deleteTarget.id);
      toast("模型资产已删除");
      setDeleteTarget(null);
      refreshAssetCaches();
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    } catch (error) {
      toast.error(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <AppFrame
      title="模型资产"
      eyebrow="模型资产"
      actions={canEdit ? (
        <Button leadingIcon={RiSparkling2Line} onClick={() => navigate("/runs/new")}>训练新模型</Button>
      ) : undefined}
    >
      <Surface className="flex flex-col gap-3">
        <ModelAssetFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} />
        <div className="flex justify-end text-body-regular text-text-tertiary">
          <span className="font-mono text-text-primary">{groups.length}</span>&nbsp;个模型 ·&nbsp;
          <span className="font-mono text-text-primary">{recordTotal}</span>&nbsp;个模型资产
        </div>
        <p className="text-caption-1-medium text-text-tertiary">
          模型资产是训练完成后生成的权重产物；每次训练、失败和推理的执行过程在「实验记录」中查看。
        </p>
      </Surface>

      <Tabs selectedKey={view} onSelectionChange={(key) => setView(key as "groups" | "all")}>
        <TabList aria-label="模型资产视图">
          <Tab id="groups">按基模型分组</Tab>
          <Tab id="all">全部模型资产</Tab>
        </TabList>
        <TabPanel id="groups" className="flex flex-col gap-3">
          {groupsQuery.isError ? (
            <Surface>
              <ErrorState title="加载模型分组失败" error={groupsQuery.error} onRetry={() => groupsQuery.refetch()} />
            </Surface>
          ) : groupsQuery.isLoading ? (
            <Surface><div className="py-16 text-center text-text-tertiary">加载模型分组…</div></Surface>
          ) : groups.length ? (
            groups.map((group) => (
              <ModelGroup
                key={group.model.id}
                group={group}
                filters={filters}
                onView={setDetailTarget}
                onEdit={setEditTarget}
                onDelete={setDeleteTarget}
                canManage={canEdit}
                canDelete={isAdmin}
              />
            ))
          ) : (
            <Surface>
              <EmptyState
                icon={<RiSparkling2Line className="size-6" />}
                title="没有匹配的模型"
                description="换个关键词，或先完成一次训练。"
                action={canEdit ? <Button onClick={() => navigate("/runs/new")}>开始训练</Button> : undefined}
              />
            </Surface>
          )}
          {!groupsQuery.isLoading && !groupsQuery.isError && groups.length > 0 && (
            <div className="text-center text-caption-1-medium text-text-tertiary">
              共 {groups.length} 个基模型、{recordTotal} 个模型资产；展开任一模型查看代码变体和模型资产。
            </div>
          )}
        </TabPanel>
        <TabPanel id="all" className="flex flex-col gap-4">
          <Surface>
            {flatQuery.isError ? (
              <ErrorState title="加载模型资产失败" error={flatQuery.error} onRetry={() => flatQuery.refetch()} />
            ) : flatQuery.isLoading ? <div className="py-16 text-center text-text-tertiary">加载模型资产…</div> : assets.length ? (
              <AssetTable
                assets={assets}
                onView={setDetailTarget}
                onRename={setEditTarget}
                onDelete={setDeleteTarget}
                canManage={canEdit}
                canDelete={isAdmin}
              />
            ) : (
              <EmptyState
                icon={<RiSparkling2Line className="size-6" />}
                title="还没有模型资产"
                description="训练成功完成后会生成模型资产；失败或推理记录只在实验记录中显示。"
                action={canEdit ? <Button onClick={() => navigate("/runs/new")}>开始训练</Button> : undefined}
              />
            )}
            {!flatQuery.isError && assets.length ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 pt-3">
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

      <AssetDetailDialog
        asset={detailTarget}
        onClose={() => setDetailTarget(null)}
        onEdit={openEditFromDetail}
        canManage={canEdit}
      />
      <AssetEditDialog
        key={editTarget?.id ?? "none"}
        asset={editTarget}
        onClose={() => setEditTarget(null)}
        onSaved={refreshAssetCaches}
      />

      <DeleteConfirmDialog
        open={Boolean(deleteTarget)}
        title="删除模型资产"
        description={(
          <p>
            将删除模型资产「{deleteTarget?.name || ""}」。对应的实验记录、指标和权重文件会保留。
          </p>
        )}
        confirmLabel="删除资产"
        busy={deleting}
        onOpenChange={(open) => { if (!open && !deleting) setDeleteTarget(null); }}
        onConfirm={removeAsset}
      />
    </AppFrame>
  );
}
