import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RiAddLine, RiFlaskLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Tabs, Tab, TabList, TabPanel } from "@/components/base/tabs/tabs";
import { RunsTable, defaultSortDirection, type RunsSort, type RunsSortKey } from "@/src/components/RunsTable";
import { EMPTY_RUN_FILTERS, RunFilterBar, runFilterParams, type RunFilterState } from "@/src/components/RunFilterBar";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

const PAGE_SIZE = 50;

export default function RunsPage() {
  const navigate = useNavigate();
  const { canEdit } = useAuth();
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<"runs" | "groups">("runs");
  const [filters, setFilters] = useState<RunFilterState>(() => ({
    ...EMPTY_RUN_FILTERS,
    modelId: searchParams.get("model_id") || "",
    datasetId: searchParams.get("dataset_id") || "",
    status: searchParams.get("status") || "",
    stage: searchParams.get("stage") || "",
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
  const { data, isLoading } = useQuery({
    queryKey: ["runs", filters, page, sort],
    queryFn: () => api.runs(runFilterParams(filters, PAGE_SIZE, page * PAGE_SIZE, sort)),
    refetchInterval: (q) => (q.state.data?.items?.some((item) => ["running", "queued"].includes(item.status)) ? 5000 : false),
  });
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const { data: groups } = useQuery({ queryKey: ["groups"], queryFn: api.groups });

  return (
    <AppFrame
      title="实验"
      eyebrow="实验"
      actions={canEdit ? <Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button> : undefined}
    >
      <Tabs selectedKey={tab} onSelectionChange={(key) => setTab(key as "runs" | "groups")}>
        <TabList aria-label="实验视图">
          <Tab id="runs">实验 ({data?.total ?? 0})</Tab>
          <Tab id="groups">实验组 ({groups?.length ?? 0})</Tab>
        </TabList>
        <TabPanel id="runs" className="flex flex-col gap-4">
          <Surface>
            <RunFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} />
          </Surface>
          <Surface>
            {isLoading ? <div className="py-16 text-center text-text-tertiary">加载实验…</div> : data?.items.length ? <RunsTable runs={data.items} sort={sort} onSortChange={changeSort} /> : (
              <EmptyState icon={<RiFlaskLine className="size-6" />} title="还没有实验" description="创建实验后，训练与推理记录会出现在这里。" action={canEdit ? <Button onClick={() => navigate("/runs/new")}>新建实验</Button> : undefined} />
            )}
            {data?.items.length ? (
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
        <TabPanel id="groups" className="flex flex-col gap-4">
          {groups?.length ? groups.map((group) => (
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
    </AppFrame>
  );
}
