import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RiAddLine, RiDeleteBinLine, RiFileUploadLine, RiFlaskLine } from "@remixicon/react";
import { api, MAX_UPLOAD_BYTES, UPLOAD_LIMIT_LABEL, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Tabs, Tab, TabList, TabPanel } from "@/components/base/tabs/tabs";
import { RunsTable, defaultSortDirection, type RunsSort, type RunsSortKey } from "@/src/components/RunsTable";
import { EMPTY_RUN_FILTERS, RunFilterBar, runFilterParams, type RunFilterState } from "@/src/components/RunFilterBar";
import { EmptyState, ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

const PAGE_SIZE = 50;

export default function RunsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<"runs" | "groups">("runs");
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteCountdown, setDeleteCountdown] = useState(5);
  const [deleting, setDeleting] = useState(false);
  const [importing, setImporting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [filters, setFilters] = useState<RunFilterState>(() => ({
    ...EMPTY_RUN_FILTERS,
    modelId: searchParams.get("model_id") || "",
    datasetId: searchParams.get("dataset_id") || "",
    status: searchParams.get("status") || "",
    q: searchParams.get("q") || "",
  }));
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<RunsSort>(() => {
    const key = (searchParams.get("sort_by") || "created_at") as RunsSortKey;
    const direction = searchParams.get("sort_dir");
    return { key, dir: direction === "asc" || direction === "desc" ? direction : defaultSortDirection(key) };
  });
  const changeSort = (key: RunsSortKey) => {
    setSort((prev) => prev.key === key
      ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
      : { key, dir: defaultSortDirection(key) });
    setPage(0);
  };
  useEffect(() => {
    if (!deleteOpen || deleteCountdown <= 0) return;
    const timer = window.setTimeout(() => setDeleteCountdown((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [deleteOpen, deleteCountdown]);
  const openDelete = () => {
    setDeleteCountdown(5);
    setDeleteOpen(true);
  };
  const confirmDelete = async () => {
    if (deleteCountdown > 0 || deleting || !selectedIds.size) return;
    setDeleting(true);
    try {
      const result = await api.deleteRuns([...selectedIds]);
      const parts: string[] = [];
      if (result.deleted.length) parts.push(`已删除 ${result.deleted.length} 条实验`);
      if (result.blocked_assets.length) parts.push(`跳过 ${result.blocked_assets.length} 条：已生成模型资产`);
      if (result.blocked_active.length) parts.push(`跳过 ${result.blocked_active.length} 条：仍在运行或排队`);
      if (result.missing.length) parts.push(`跳过 ${result.missing.length} 条：记录已不存在`);
      toast(parts.join("；") || "没有可删除的实验");
      setSelectedIds(new Set());
      setDeleteOpen(false);
      setPage(0);
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["groups"] });
    } catch (error) {
      toast(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleting(false);
    }
  };
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["runs", filters, page, sort],
    queryFn: () => api.runs(runFilterParams(filters, PAGE_SIZE, page * PAGE_SIZE, sort)),
    refetchInterval: (q) => (q.state.data?.items?.some((item) => ["running", "queued"].includes(item.status)) ? 5000 : false),
  });
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const { data: groups, isLoading: groupsLoading, isError: groupsError, error: groupsErrorDetail, refetch: refetchGroups } = useQuery({ queryKey: ["groups"], queryFn: api.groups });

  const handleImportBundle = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) {
      toast("请选择 .zip 格式的实验包");
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      toast(`实验包大小超过 ${UPLOAD_LIMIT_LABEL} 限制，无法导入`);
      return;
    }
    setImporting(true);
    try {
      const result = await api.importRunBundle(file);
      const warnings = result.warnings?.length ? `；${result.warnings.join("；")}` : "";
      toast(`已导入实验 #${result.run.id}：${result.imported.artifacts} 个产物、${result.imported.checkpoints} 个权重文件${warnings}`);
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["groups"] });
      queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
      navigate(`/runs/${result.run.id}`);
    } catch (error) {
      toast(`导入实验包失败：${(error as Error).message}`);
    } finally {
      setImporting(false);
    }
  };

  return (
    <AppFrame
      title="实验记录"
      eyebrow="实验记录"
      actions={canEdit ? (
        <>
          <input
            ref={fileInputRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            aria-hidden="true"
            tabIndex={-1}
            onChange={handleImportBundle}
          />
          <Button
            variant="secondary"
            leadingIcon={RiFileUploadLine}
            disabled={importing}
            title={`导入 .zip 实验包（最大 ${UPLOAD_LIMIT_LABEL}）`}
            onClick={() => fileInputRef.current?.click()}
          >
            {importing ? "导入中…" : "导入实验包"}
          </Button>
          <Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button>
        </>
      ) : undefined}
    >
      <Tabs selectedKey={tab} onSelectionChange={(key) => setTab(key as "runs" | "groups")}>
        <TabList aria-label="实验视图">
          <Tab id="runs">实验记录 ({data?.total ?? 0})</Tab>
          <Tab id="groups">实验组 ({groups?.length ?? 0})</Tab>
        </TabList>
        <TabPanel id="runs" className="flex flex-col gap-4">
          <Surface>
            <RunFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); setSelectedIds(new Set()); }} />
          </Surface>
          <Surface>
            {isError ? (
              <ErrorState title="加载实验失败" error={error} onRetry={() => refetch()} />
            ) : isLoading ? <div className="py-16 text-center text-text-tertiary">加载实验…</div> : data?.items.length ? (
              <RunsTable
                runs={data.items}
                sort={sort}
                onSortChange={changeSort}
                selectable={isAdmin}
                selectedIds={selectedIds}
                onSelectionChange={setSelectedIds}
                toolbar={isAdmin ? (
                  <>
                    <span className="text-caption-1-medium text-text-tertiary">已选 {selectedIds.size} 条</span>
                    <Button
                      size="small"
                      variant="danger"
                      leadingIcon={RiDeleteBinLine}
                      disabled={!selectedIds.size}
                      onClick={openDelete}
                    >
                      删除所选
                    </Button>
                  </>
                ) : undefined}
              />
            ) : (
              <EmptyState icon={<RiFlaskLine className="size-6" />} title="还没有实验" description="创建实验后，训练与推理记录会出现在这里。" action={canEdit ? <Button onClick={() => navigate("/runs/new")}>新建实验</Button> : undefined} />
            )}
            {data?.items.length ? (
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
        <TabPanel id="groups" className="flex flex-col gap-4">
          {groupsError ? (
            <Surface>
              <ErrorState title="加载实验组失败" error={groupsErrorDetail} onRetry={() => refetchGroups()} />
            </Surface>
          ) : groupsLoading ? (
            <Surface><div className="py-16 text-center text-text-tertiary">加载实验组…</div></Surface>
          ) : groups?.length ? groups.map((group) => (
            <Surface key={group.id}>
              <SectionHeader
                title={<Link to={`/groups/${group.id}`} className="hover:text-accent-400">{group.name}</Link>}
                subtitle={`${group.run_count} 次实验 · 种子 ${group.seeds.join(", ")}`}
                actions={<Button variant="secondary" size="small" onClick={() => navigate(`/compare?groups=${group.id}`)}>对比</Button>}
              />
              <div className="mt-4 grid gap-3 sm:grid-cols-3">
                {(["oa", "aa", "kappa"] as const).map((key) => (
                  <div key={key} className="rounded-xl bg-background-primary-default p-3">
                    <div className="text-caption-2-medium uppercase text-text-tertiary">{key} mean</div>
                    <div className="mt-1 font-mono text-title-2-medium text-text-primary">{formatMetric(group.aggregate[key]?.mean)}</div>
                    <div className="text-caption-2-regular text-text-tertiary">std {formatMetric(group.aggregate[key]?.std)}</div>
                  </div>
                ))}
              </div>
            </Surface>
          )) : <EmptyState icon={<RiFlaskLine className="size-6" />} title="还没有实验组" description="新建实验时设置 repeats > 1 会自动生成实验组。" />}
        </TabPanel>
      </Tabs>

      <Modal isOpen={deleteOpen} onOpenChange={(open) => { if (!open && !deleting) setDeleteOpen(false); }}>
        <ModalHeader title="删除实验记录" description="删除后不可恢复" />
        <ModalBody>
          <div className="flex flex-col gap-2 text-body-regular text-text-secondary">
            <p>
              将删除选中的 <span className="font-mono text-text-primary">{selectedIds.size}</span> 条实验记录，以及对应的指标、日志和权重文件。
            </p>
            <p className="text-caption-1-medium text-text-tertiary">
              已生成模型资产的实验会被跳过，需要先在模型资产页删除资产；运行中或排队中的实验也不会被删除。
            </p>
          </div>
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setDeleteOpen(false)} disabled={deleting}>取消</Button>
          <Button
            variant={deleteCountdown > 0 ? "secondary" : "danger"}
            disabled={deleteCountdown > 0 || deleting}
            onClick={confirmDelete}
          >
            {deleting ? "删除中…" : deleteCountdown > 0 ? `确认删除（${deleteCountdown}s）` : "确认删除"}
          </Button>
        </ModalFooter>
      </Modal>
    </AppFrame>
  );
}
