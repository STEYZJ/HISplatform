import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { MetricPoint } from "../types";
import { cn, formatMetric } from "../lib/format";

const COLORS = ["#22d3ee", "#34d399", "#a78bfa", "#fbbf24", "#fb7185", "#f472b6", "#60a5fa", "#f97316"];

type ChartSeries = {
  id: string | number;
  label: string;
  points: MetricPoint[];
};

export function MetricChart({
  series,
  metric = "oa",
  height = 280,
  showLegend = true,
}: {
  series: ChartSeries[];
  metric?: "oa" | "aa" | "kappa" | "loss" | "lr";
  height?: number;
  showLegend?: boolean;
}) {
  const epochs = new Set<number>();
  series.forEach((item) => item.points.forEach((point) => epochs.add(point.epoch)));
  const sorted = Array.from(epochs).sort((a, b) => a - b);
  const data = sorted.map((epoch) => {
    const row: Record<string, number | null> = { epoch };
    series.forEach((item) => {
      const point = item.points.find((value) => value.epoch === epoch);
      row[String(item.id)] = point ? (point[metric] as number | null) : null;
    });
    return row;
  });
  if (data.length === 0) {
    return (
      <div className="flex h-[220px] items-center justify-center text-sm text-slate-500">
        暂无逐 epoch 指标
      </div>
    );
  }
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="epoch" tickLine={false} axisLine={false} minTickGap={20} />
        <YAxis
          tickLine={false}
          axisLine={false}
          width={44}
          domain={metric === "loss" ? [0, "auto"] : metric === "lr" ? ["auto", "auto"] : [0, 100]}
          tickFormatter={(value) => (metric === "lr" ? Number(value).toExponential(0) : `${value}`)}
        />
        <Tooltip
          contentStyle={{ background: "#0c1322", border: "1px solid #1b2a44", borderRadius: 10 }}
          labelStyle={{ color: "#94a3b8" }}
          formatter={(value: number, name: string) => {
            const item = series.find((entry) => String(entry.id) === name);
            return [metric === "lr" ? Number(value).toExponential(2) : formatMetric(value), item?.label || name];
          }}
        />
        {showLegend && <Legend wrapperStyle={{ fontSize: 11, color: "#94a3b8" }} />}
        {series.map((item, index) => (
          <Line
            key={item.id}
            type="monotone"
            dataKey={String(item.id)}
            name={item.label}
            stroke={COLORS[index % COLORS.length]}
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

export function PerClassHeatmap({
  classes,
  rows,
  metricLabel = "逐类精度",
}: {
  classes: { id: number; name: string }[];
  rows: { run_id: number; label: string; values: Record<string, number | null> }[];
  metricLabel?: string;
}) {
  if (!classes.length || !rows.length) return null;
  const cellColor = (value: number | null | undefined) => {
    if (value === null || value === undefined) return "rgba(30, 41, 59, 0.55)";
    const t = Math.max(0, Math.min(1, Number(value) / 100));
    return `rgba(34, 211, 238, ${0.08 + t * 0.55})`;
  };
  return (
    <div className="overflow-x-auto">
      <div className="min-w-[720px]">
        <div className="grid" style={{ gridTemplateColumns: `190px repeat(${classes.length}, minmax(46px, 1fr))` }}>
          <div className="sticky left-0 z-10 bg-panel px-2 py-2 text-[11px] text-slate-500">Run</div>
          {classes.map((item) => (
            <div key={item.id} className="truncate px-1 py-2 text-center text-[10px] text-slate-500" title={item.name}>
              {item.name.length > 10 ? `${item.name.slice(0, 10)}…` : item.name}
            </div>
          ))}
          {rows.map((row) => (
            <div key={row.run_id} className="contents">
              <div className="sticky left-0 z-10 truncate border-t border-line/40 bg-panel px-2 py-1.5 text-[11px] text-slate-300" title={row.label}>
                {row.label}
              </div>
              {classes.map((item) => {
                const value = row.values[String(item.id)];
                return (
                  <div
                    key={`${row.run_id}-${item.id}`}
                    className="border-t border-line/40 px-1 py-1.5 text-center text-[11px]"
                    style={{ background: cellColor(value) }}
                    title={`${item.name}: ${value === null || value === undefined ? "—" : formatMetric(value)}`}
                  >
                    <span className={value !== null && value !== undefined && value < 60 ? "text-rose-200" : "text-slate-200"}>
                      {value === null || value === undefined ? "—" : formatMetric(value, 1)}
                    </span>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        <div className="mt-2 text-[10px] text-slate-500">{metricLabel}（0–100）</div>
      </div>
    </div>
  );
}

export function ConfusionMatrix({
  matrix,
  classNames,
  title,
}: {
  matrix: number[][];
  classNames: string[];
  title?: string;
}) {
  if (!matrix?.length) return null;
  const size = Math.min(matrix.length, 16);
  const maxRow = matrix.map((row) => row.reduce((a, b) => a + b, 0));
  return (
    <div>
      {title && <div className="mb-2 text-xs text-slate-400">{title}</div>}
      <div className="overflow-x-auto">
        <div
          className="grid gap-px"
          style={{ gridTemplateColumns: `30px repeat(${size}, minmax(18px, 1fr))` }}
        >
          <div />
          {classNames.slice(0, size).map((name, index) => (
            <div key={index} className="text-center text-[9px] text-slate-500" title={name}>
              {index + 1}
            </div>
          ))}
          {Array.from({ length: size }).map((_, rowIndex) => (
            <div key={rowIndex} className="contents">
              <div className="flex items-center justify-end pr-1 text-[9px] text-slate-500">{rowIndex + 1}</div>
              {Array.from({ length: size }).map((__, colIndex) => {
                const value = matrix[rowIndex]?.[colIndex] ?? 0;
                const total = maxRow[rowIndex] || 1;
                const ratio = value / total;
                return (
                  <div
                    key={colIndex}
                    className="aspect-square rounded-[2px]"
                    style={{ background: `rgba(34, 211, 238, ${0.04 + ratio * 0.8})` }}
                    title={`true ${rowIndex + 1} → pred ${colIndex + 1}: ${value}`}
                  />
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function MiniBars({
  values,
  max,
  className,
}: {
  values: number[];
  max?: number;
  className?: string;
}) {
  const upper = max || Math.max(1, ...values);
  return (
    <div className={cn("flex h-8 items-end gap-0.5", className)}>
      {values.map((value, index) => (
        <div
          key={index}
          className="flex-1 rounded-t-sm bg-gradient-to-t from-cyan/30 to-mint/80"
          style={{ height: `${Math.max(4, (value / upper) * 100)}%` }}
          title={String(value)}
        />
      ))}
    </div>
  );
}
