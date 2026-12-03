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

export default function RunsPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"runs" | "groups">("runs");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const { data, isLoading } = useQuery({
    queryKey: ["runs", status, query],
    queryFn: () => api.runs({ status: status || undefined, q: query || undefined, limit: 200 }),
    refetchInterval: (q) => (q.state.data?.items?.some((item) => ["running", "queued"].includes(item.status)) ? 5000 : false),
  });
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
            <Input aria-label="搜索实验" placeholder="搜索实验名称" className="min-w-[240px] flex-1" value={query} onChange={setQuery} leadingIcon={RiSearchLine} />
            <Select label="状态" className="w-40" selectedKey={status || "all"} onSelectionChange={(key) => setStatus(String(key) === "all" ? "" : String(key))}>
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
