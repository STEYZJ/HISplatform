import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Focusable } from "react-aria-components";
import { Tooltip as UiTooltip, TooltipTrigger } from "@/components/base/tooltip/tooltip";
import type { MetricPoint } from "@/types";

const SERIES_COLORS = [
  "var(--color-chart-1)",
  "var(--color-chart-2)",
  "var(--color-chart-3)",
  "var(--color-chart-4)",
  "var(--color-chart-5)",
  "var(--color-chart-6)",
  "var(--color-chart-7)",
  "var(--color-chart-8)",
];

export type ChartSeries = { id: string | number; label: string; points: MetricPoint[] };

export function MetricChart({
  series,
  metric = "oa",
  height = 300,
  showLegend = true,
}: {
  series: ChartSeries[];
  metric?: "oa" | "aa" | "kappa" | "loss" | "lr";
  height?: number;
  showLegend?: boolean;
}) {
  const epochs = [...new Set(series.flatMap((item) => item.points.map((point) => point.epoch)))].sort((a, b) => a - b);
  const data = epochs.map((epoch) => {
    const row: Record<string, number | null> = { epoch };
    series.forEach((item) => {
      const point = item.points.find((value) => value.epoch === epoch);
      row[String(item.id)] = point ? ((point as any)[metric] ?? null) : null;
    });
    return row;
  });
  if (!data.length) {
    return <div className="flex h-[220px] items-center justify-center text-body-regular text-text-tertiary">暂无逐 epoch 指标</div>;
  }
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="epoch" tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 12 }} minTickGap={24} />
        <YAxis
          tickLine={false}
          axisLine={false}
          width={44}
          domain={metric === "loss" ? [0, "auto"] : metric === "lr" ? ["auto", "auto"] : [0, 100]}
          tick={{ fill: "var(--color-text-tertiary)", fontSize: 12 }}
        />
        <Tooltip
          contentStyle={{
            background: "var(--color-background-primary-default)",
            border: "1px solid var(--color-border-secondary)",
            borderRadius: 12,
            color: "var(--color-text-primary)",
          }}
          formatter={(value: any, name: any) => {
            const item = series.find((entry) => String(entry.id) === name);
            return [metric === "lr" ? Number(value).toExponential(2) : Number(value).toFixed(2), item?.label || name];
          }}
        />
        {showLegend && <Legend wrapperStyle={{ fontSize: 12, color: "var(--color-text-tertiary)" }} />}
        {series.map((item, index) => (
          <Line
            key={item.id}
            type="monotone"
            dataKey={String(item.id)}
            name={item.label}
            stroke={SERIES_COLORS[index % SERIES_COLORS.length]}
            strokeWidth={2}
            dot={false}
            connectNulls
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

export function PerClassBars({
  classes,
  values,
  height = 280,
}: {
  classes: string[];
  values: Record<string, number | null>;
  height?: number;
}) {
  const data = classes.map((name, index) => ({ name, value: values[String(index)] ?? 0 }));
  if (!data.length) return <div className="flex h-[220px] items-center justify-center text-body-regular text-text-tertiary">暂无逐类指标</div>;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} layout="vertical" margin={{ left: 10, right: 20 }}>
        <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" horizontal={false} />
        <XAxis type="number" domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 12 }} />
        <YAxis
          type="category"
          dataKey="name"
          width={130}
          interval={0}
          tickLine={false}
          axisLine={false}
          tick={{ fill: "var(--color-text-tertiary)", fontSize: 10 }}
          tickFormatter={(value: string) => (value.length > 16 ? `${value.slice(0, 16)}…` : value)}
        />
        <Tooltip
          contentStyle={{ background: "var(--color-background-primary-default)", border: "1px solid var(--color-border-secondary)", borderRadius: 12 }}
          formatter={(value: any) => [`${Number(value).toFixed(2)}%`, "精度"]}
        />
        <Bar dataKey="value" fill="var(--color-chart-1)" radius={[0, 4, 4, 0]} barSize={10} />
      </BarChart>
    </ResponsiveContainer>
  );
}

export function Heatmap({
  classes,
  rows,
}: {
  classes: { id: number; name: string }[];
  rows: { run_id: number; label: string; values: Record<string, number | null> }[];
}) {
  if (!classes.length || !rows.length) return <div className="text-body-regular text-text-tertiary">暂无可对比的逐类指标</div>;
  return (
    <div className="overflow-x-auto">
      <div className="min-w-[680px]">
        <div className="grid" style={{ gridTemplateColumns: `190px repeat(${classes.length}, minmax(42px, 1fr))` }}>
          <div className="sticky left-0 z-10 bg-background-secondary-default px-2 py-2 text-caption-1-medium text-text-tertiary">实验</div>
          {classes.map((item) => (
            <div key={item.id} className="truncate px-1 py-2 text-center text-caption-1-medium text-text-tertiary" title={item.name}>
              {item.name.length > 9 ? `${item.name.slice(0, 9)}…` : item.name}
            </div>
          ))}
          {rows.map((row) => (
            <div key={row.run_id} className="contents">
              <div className="sticky left-0 z-10 truncate border-t border-border-secondary bg-background-secondary-default px-2 py-1.5 text-caption-1-medium text-text-secondary" title={row.label}>
                {row.label}
              </div>
              {classes.map((item) => {
                const value = row.values[String(item.id)];
                const alpha = value == null ? 0.06 : 0.08 + Math.max(0, Math.min(1, value / 100)) * 0.65;
                return (
                  <div
                    key={`${row.run_id}-${item.id}`}
                    className="border-t border-border-secondary px-1 py-1.5 text-center text-caption-1-medium text-text-primary"
                    style={{ background: `color-mix(in srgb, var(--color-chart-1) ${alpha * 100}%, transparent)` }}
                    title={`${item.name}: ${value == null ? "—" : value.toFixed(2)}`}
                  >
                    {value == null ? "—" : value.toFixed(1)}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function ConfusionCell({
  trueName,
  predictedName,
  value,
  ratio,
  predictedRatio,
}: {
  trueName: string;
  predictedName: string;
  value: number;
  ratio: number;
  predictedRatio: number;
}) {
  const [open, setOpen] = useState(false);
  const detail = `真实：${trueName}；预测：${predictedName}；样本数：${value}；占真实类 ${(ratio * 100).toFixed(1)}%；占预测类 ${(predictedRatio * 100).toFixed(1)}%`;
  return (
    <TooltipTrigger delay={0} isOpen={open} onOpenChange={setOpen}>
      <Focusable>
        <button
          type="button"
          aria-label={detail}
          onPointerEnter={() => setOpen(true)}
          onPointerLeave={() => setOpen(false)}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          className="aspect-square rounded-[2px] border-0 p-0 outline-none transition-[transform,box-shadow] duration-150 ease hover:z-10 hover:scale-110 hover:shadow-md focus-visible:z-10 focus-visible:scale-110 focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          style={{ background: `color-mix(in srgb, var(--color-chart-1) ${Math.round(4 + ratio * 80)}%, transparent)` }}
        />
      </Focusable>
      <UiTooltip size="sm">
        <span className="flex flex-col gap-0.5 text-start">
          <span>真实：{trueName}</span>
          <span>预测：{predictedName}</span>
          <span>样本数：{value}</span>
          <span>占真实类：{(ratio * 100).toFixed(1)}%</span>
          <span>占预测类：{(predictedRatio * 100).toFixed(1)}%</span>
        </span>
      </UiTooltip>
    </TooltipTrigger>
  );
}

export function ConfusionMatrix({ matrix, classNames }: { matrix: number[][]; classNames: string[] }) {
  if (!matrix?.length) return <div className="text-body-regular text-text-tertiary">暂无混淆矩阵</div>;
  const size = Math.min(matrix.length, 16);
  const totals = matrix.map((row) => row.reduce((a, b) => a + b, 0));
  const columnTotals = Array.from({ length: size }, (__, colIndex) =>
    matrix.slice(0, size).reduce((sum, row) => sum + (row[colIndex] ?? 0), 0),
  );
  const classLabel = (index: number) => classNames[index] || `类别 ${index + 1}`;
  return (
    <div className="overflow-x-auto">
      <div className="grid gap-px" style={{ gridTemplateColumns: `28px repeat(${size}, minmax(16px, 1fr))` }}>
        <div />
        {Array.from({ length: size }).map((_, index) => (
          <div key={index} className="text-center text-caption-2-medium text-text-tertiary">{index + 1}</div>
        ))}
        {Array.from({ length: size }).map((_, rowIndex) => (
          <div key={rowIndex} className="contents">
            <div className="flex items-center justify-end pe-1 text-caption-2-medium text-text-tertiary">{rowIndex + 1}</div>
            {Array.from({ length: size }).map((__, colIndex) => {
              const value = matrix[rowIndex]?.[colIndex] ?? 0;
              const ratio = value / (totals[rowIndex] || 1);
              const predictedRatio = value / (columnTotals[colIndex] || 1);
              return (
                <ConfusionCell
                  key={colIndex}
                  trueName={classLabel(rowIndex)}
                  predictedName={classLabel(colIndex)}
                  value={value}
                  ratio={ratio}
                  predictedRatio={predictedRatio}
                />
              );
            })}
          </div>
        ))}
      </div>
      <div className="mt-2 text-caption-2-regular text-text-tertiary">{classNames.length ? classNames.join(" · ") : ""}</div>
    </div>
  );
}
