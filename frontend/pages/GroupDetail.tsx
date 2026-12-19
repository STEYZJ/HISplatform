import { useQuery } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RiArrowLeftLine, RiGitMergeLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { RunsTable } from "@/src/components/RunsTable";
import { ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

export default function GroupDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { data: group, isError, error, refetch, isLoading } = useQuery({ queryKey: ["group", Number(id)], queryFn: () => api.group(Number(id)) });
  if (isError) {
    return <AppFrame title="实验组" eyebrow="实验组"><Surface><ErrorState title="加载实验组失败" error={error} onRetry={() => refetch()} /></Surface></AppFrame>;
  }
  if (isLoading || !group) return <AppFrame title="实验组" eyebrow="实验组"><Surface><div className="py-16 text-center text-text-tertiary">加载实验组…</div></Surface></AppFrame>;
  const chartData = group.runs.map((run) => ({
    label: `#${run.id}`,
    seed: run.seed,
    OA: run.metrics?.oa ?? 0,
    AA: run.metrics?.aa ?? 0,
    Kappa: run.metrics?.kappa ?? 0,
  }));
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
      {chartData.length > 0 && (
        <Surface>
          <SectionHeader title="组内指标对比" subtitle="每个 run 的 OA / AA / Kappa" />
          <div className="mt-4">
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={chartData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} minTickGap={8} />
                <YAxis domain={[0, "auto"]} tickLine={false} axisLine={false} width={42} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} />
                <Tooltip
                  contentStyle={{ background: "var(--color-background-primary-default)", border: "1px solid var(--color-border-secondary)", borderRadius: 12, color: "var(--color-text-primary)" }}
                  labelFormatter={(label, payload) => payload?.[0]?.payload ? `${label} · seed ${payload[0].payload.seed}` : label}
                />
                <Legend wrapperStyle={{ fontSize: 12, color: "var(--color-text-tertiary)" }} />
                <Bar dataKey="OA" fill="var(--color-chart-1)" radius={[3, 3, 0, 0]} />
                <Bar dataKey="AA" fill="var(--color-chart-2)" radius={[3, 3, 0, 0]} />
                <Bar dataKey="Kappa" fill="var(--color-chart-3)" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Surface>
      )}
      <Surface>
        <SectionHeader title="组内实验" subtitle={`种子 ${group.seeds.join(", ")}`} />
        <div className="mt-3"><RunsTable runs={group.runs} /></div>
      </Surface>
    </AppFrame>
  );
}
