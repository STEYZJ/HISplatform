import { useMemo, useState } from "react";
import { Focusable } from "react-aria-components";
import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Tooltip, TooltipTrigger } from "@/components/base/tooltip/tooltip";
import type { RunActivity } from "@/types";

type ViewMode = "week" | "month" | "year";

const LEVELS = [
  "bg-background-tertiary-default",
  "bg-accent-500/20",
  "bg-accent-500/40",
  "bg-accent-500/65",
  "bg-accent-500",
];

const TILE_LEVELS = [
  "bg-background-primary-default",
  "bg-accent-500/10",
  "bg-accent-500/15",
  "bg-accent-500/25",
  "bg-accent-500/35",
];

function dateKey(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function level(count: number, max: number) {
  if (count <= 0) return 0;
  const ratio = count / Math.max(1, max);
  if (ratio > 0.75) return 4;
  if (ratio > 0.5) return 3;
  if (ratio > 0.25) return 2;
  return 1;
}

function ContributionGrid({ activity }: { activity: RunActivity }) {
  const { weeks, monthLabels, max } = useMemo(() => {
    const year = activity.year;
    const start = new Date(year, 0, 1);
    const offset = (start.getDay() + 6) % 7;
    const daysInYear = Math.round((new Date(year + 1, 0, 1).getTime() - start.getTime()) / 86400000);
    const today = new Date();
    const cells: ({ key: string; count: number; future: boolean } | null)[] = [];
    for (let index = 0; index < offset; index += 1) cells.push(null);
    for (let day = 1; day <= daysInYear; day += 1) {
      const date = new Date(year, 0, day);
      const key = dateKey(date);
      cells.push({
        key,
        count: activity.daily[key] || 0,
        future: date > today,
      });
    }
    while (cells.length % 7 !== 0) cells.push(null);
    const weeks: ({ key: string; count: number; future: boolean } | null)[][] = [];
    for (let index = 0; index < cells.length; index += 7) weeks.push(cells.slice(index, index + 7));
    const monthLabels = weeks.map((week) => {
      const first = week.find((cell) => cell && cell.key.endsWith("-01"));
      return first ? `${Number(first.key.slice(5, 7))}月` : "";
    });
    const max = Math.max(1, ...Object.values(activity.daily));
    return { weeks, monthLabels, max };
  }, [activity]);

  return (
    <div className="overflow-x-auto pb-1">
      <div className="inline-flex min-w-full flex-col gap-1">
        <div className="flex gap-[2px] pl-7">
          {monthLabels.map((label, index) => (
            <span key={index} className="w-[11px] overflow-visible whitespace-nowrap text-[9px] text-text-tertiary">
              {label}
            </span>
          ))}
        </div>
        <div className="flex gap-[2px]">
          <div className="flex w-6 flex-col gap-[2px] pt-px text-[9px] leading-none text-text-tertiary">
            {["一", "", "三", "", "五", "", ""].map((label, index) => (
              <span key={index} className="flex h-[11px] items-center">{label}</span>
            ))}
          </div>
          {weeks.map((week, weekIndex) => (
            <div key={weekIndex} className="flex flex-col gap-[2px]">
              {week.map((cell, dayIndex) => {
                if (!cell) return <span key={`${weekIndex}-${dayIndex}`} className="block size-[11px]" />;
                const dayLabel = `${Number(cell.key.slice(5, 7))}月${Number(cell.key.slice(8, 10))}日 · ${cell.count} 次实验`;
                return (
                  <TooltipTrigger key={`${weekIndex}-${dayIndex}`} delay={100}>
                    <Focusable>
                      <button
                        type="button"
                        aria-label={dayLabel}
                        className={`block size-[11px] rounded-[2px] border-0 p-0 outline-none ${LEVELS[level(cell.count, max)]} ${cell.future ? "opacity-40" : ""} focus-visible:ring-2 focus-visible:ring-border-focus-ring`}
                      />
                    </Focusable>
                    <Tooltip size="sm">{dayLabel}</Tooltip>
                  </TooltipTrigger>
                );
              })}
            </div>
          ))}
        </div>
        <div className="flex items-center justify-end gap-1.5 pt-1 text-[10px] text-text-tertiary">
          <span>少</span>
          {LEVELS.map((className) => <span key={className} className={`size-[10px] rounded-[2px] ${className}`} />)}
          <span>多</span>
        </div>
      </div>
    </div>
  );
}

export function ActivityHeatmap({ activity }: { activity: RunActivity }) {
  const [view, setView] = useState<ViewMode>("week");
  const maxMonthly = Math.max(1, ...activity.monthly.map((item) => item.count));
  const maxYearly = Math.max(1, ...activity.yearly.map((item) => item.count));
  const deltaColor = activity.delta_percent == null ? "neutral" : activity.delta_percent > 0 ? "lime" : activity.delta_percent < 0 ? "rose" : "neutral";

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-body-medium text-text-secondary">今年的贡献</div>
          <div className="mt-1 flex flex-wrap items-end gap-2">
            <span className="font-mono text-title-1-medium tabular-nums text-text-primary">{activity.total}</span>
            {activity.delta_percent != null && (
              <Chip variant="bold" color={deltaColor}>
                {activity.delta_percent > 0 ? "+" : ""}{activity.delta_percent.toFixed(1)}%
              </Chip>
            )}
            <span className="pb-0.5 text-caption-1-medium text-text-tertiary">{activity.year} 年实验次数</span>
          </div>
        </div>
        <SegmentedControl
          aria-label="贡献视图"
          selectedKeys={new Set([view])}
          onSelectionChange={(keys) => {
            const next = [...keys][0];
            if (next) setView(String(next) as ViewMode);
          }}
        >
          <SegmentedControlItem id="week">每周</SegmentedControlItem>
          <SegmentedControlItem id="month">每月</SegmentedControlItem>
          <SegmentedControlItem id="year">每年</SegmentedControlItem>
        </SegmentedControl>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {[
          ["今年实验", activity.total, ""],
          ["活跃天数", activity.active_days, "天"],
          ["最长连续", activity.longest_streak, "天"],
          ["单日最高", activity.peak_day?.count ?? 0, activity.peak_day ? `次 · ${activity.peak_day.date.slice(5)}` : "次"],
        ].map(([label, value, suffix]) => (
          <div key={String(label)} className="rounded-xl bg-background-primary-default p-3">
            <div className="text-caption-2-medium text-text-tertiary">{label}</div>
            <div className="mt-1 font-mono text-title-3-semibold text-text-primary">{value}<span className="ms-1 text-caption-2-regular text-text-tertiary">{suffix}</span></div>
          </div>
        ))}
      </div>

      {view === "week" && <ContributionGrid activity={activity} />}

      {view === "month" && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-6">
          {activity.monthly.map((item) => (
            <div key={item.month} className={`rounded-xl p-3 ${TILE_LEVELS[level(item.count, maxMonthly)]}`}>
              <div className="text-caption-2-medium text-text-tertiary">{item.month}月</div>
              <div className="mt-1 font-mono text-title-3-semibold text-text-primary">{item.count}</div>
            </div>
          ))}
        </div>
      )}

      {view === "year" && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
          {activity.yearly.map((item) => (
            <div key={item.year} className={`rounded-xl p-3 ${TILE_LEVELS[level(item.count, maxYearly)]}`}>
              <div className="text-caption-2-medium text-text-tertiary">{item.year}</div>
              <div className="mt-1 font-mono text-title-3-semibold text-text-primary">{item.count}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
