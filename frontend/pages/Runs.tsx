import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RiAddLine, RiFlaskLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Tabs, Tab, TabList, TabPanel } from "@/components/base/tabs/tabs";
import { RunsTable } from "@/src/components/RunsTable";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

const PAGE_SIZE = 50;

export default function RunsPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"runs" | "groups">("runs");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const { data, isLoading } = useQuery({
    queryKey: ["runs", status, query, page],
    queryFn: () => api.runs({ status: status || undefined, q: query || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
    refetchInterval: (q) => (q.state.data?.items?.some((item) => ["running", "queued"].includes(item.status)) ? 5000 : false),
  });
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const { data: groups } = useQuery({ queryKey: ["groups"], queryFn: api.groups });

  return (
    <AppFrame
      title="实验"
      eyebrow="实验"
      actions={<Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button>}
    >
      <Tabs selectedKey={tab} onSelectionChange={(key) => setTab(key as "runs" | "groups")}>
        <TabList aria-label="实验视图">
          <Tab id="runs">实验 ({data?.total ?? 0})</Tab>
          <Tab id="groups">实验组 ({groups?.length ?? 0})</Tab>
        </TabList>
        <TabPanel id="runs" className="flex flex-col gap-4">
          <Surface className="flex flex-wrap items-end gap-3">
            <Input aria-label="搜索实验" placeholder="搜索实验名称" className="min-w-[240px] flex-1" value={query} onChange={(value) => { setQuery(value); setPage(0); }} leadingIcon={RiSearchLine} />
            <Select label="状态" className="w-40" selectedKey={status || "all"} onSelectionChange={(key) => { setStatus(String(key) === "all" ? "" : String(key)); setPage(0); }}>
              <SelectItem id="all">全部状态</SelectItem>
              <SelectItem id="running">训练中</SelectItem>
              <SelectItem id="queued">排队中</SelectItem>
              <SelectItem id="completed">已完成</SelectItem>
              <SelectItem id="failed">失败</SelectItem>
            </Select>
          </Surface>
          <Surface>
            {isLoading ? <div className="py-16 text-center text-text-tertiary">加载实验…</div> : data?.items.length ? <RunsTable runs={data.items} /> : (
              <EmptyState icon={<RiFlaskLine className="size-6" />} title="还没有实验" description="创建实验后，训练与推理记录会出现在这里。" action={<Button onClick={() => navigate("/runs/new")}>新建实验</Button>} />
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
