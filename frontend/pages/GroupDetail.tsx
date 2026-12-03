import { useQuery } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import { RiArrowLeftLine, RiGitMergeLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { RunsTable } from "@/src/components/RunsTable";
import { SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

export default function GroupDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { data: group } = useQuery({ queryKey: ["group", Number(id)], queryFn: () => api.group(Number(id)) });
  if (!group) return <AppFrame title="实验组" eyebrow="实验组"><Surface><div className="py-16 text-center text-text-tertiary">加载实验组…</div></Surface></AppFrame>;
  return (
    <AppFrame title={group.name} eyebrow={`${group.run_count} 次实验`} actions={<><Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/runs")}>返回</Button><Button leadingIcon={RiGitMergeLine} onClick={() => navigate(`/compare?groups=${group.id}`)}>对比实验组</Button></>}>
      <div className="grid gap-4 sm:grid-cols-3">
        {(["oa", "aa", "kappa"] as const).map((key) => (
          <Surface key={key} className="p-4">
            <div className="text-caption-1-medium uppercase text-text-tertiary">{key.toUpperCase()} 均值</div>
            <div className="mt-1 font-mono text-title-2-medium text-text-primary">{formatMetric(group.aggregate[key]?.mean)}</div>
            <div className="text-caption-1-medium text-text-tertiary">标准差 {formatMetric(group.aggregate[key]?.std)} · 最小 {formatMetric(group.aggregate[key]?.min)} · 最大 {formatMetric(group.aggregate[key]?.max)}</div>
          </Surface>
        ))}
      </div>
      <Surface>
        <SectionHeader title="组内实验" subtitle={`种子 ${group.seeds.join(", ")}`} />
        <div className="mt-3"><RunsTable runs={group.runs} /></div>
      </Surface>
    </AppFrame>
  );
}
