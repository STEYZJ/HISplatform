import { useMemo, useState } from "react";
import { RiGitBranchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Select, SelectItem } from "@/components/base/select/select";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { cx } from "@/utils/cx";
import type { DatasetVersion } from "@/types";

const LEGEND = [
  { label: "训练", swatch: "bg-chart-6" },
  { label: "验证", swatch: "bg-status-orange-text" },
  { label: "测试", swatch: "bg-chart-7" },
  { label: "背景", swatch: "bg-background-tertiary-default" },
];

export function SplitMapCard({ version }: { version: DatasetVersion }) {
  const sortedSplits = useMemo(() => {
    return [...version.splits].sort((a, b) => {
      const timeA = a.created_at ? new Date(a.created_at).getTime() : Number.NaN;
      const timeB = b.created_at ? new Date(b.created_at).getTime() : Number.NaN;
      if (Number.isFinite(timeA) && Number.isFinite(timeB) && timeA !== timeB) {
        return timeB - timeA;
      }
      return b.id - a.id;
    });
  }, [version.splits]);

  const [selectedId, setSelectedId] = useState<number | null>(() => sortedSplits[0]?.id ?? null);
  const selectedSplit =
    sortedSplits.find((split) => split.id === selectedId) ?? sortedSplits[0] ?? null;

  if (!selectedSplit) {
    return (
      <Surface>
        <SectionHeader
          title={
            <span className="inline-flex items-center gap-2">
              <RiGitBranchLine className="size-5 text-accent-400" aria-hidden />
              划分预览
            </span>
          }
          subtitle="训练 / 验证 / 测试像素分布"
        />
        <EmptyState
          icon={<RiGitBranchLine className="size-5" />}
          title="暂无划分预览"
          description="创建 split 后可预览划分。"
          className="mt-4 min-h-[200px]"
        />
      </Surface>
    );
  }

  return (
    <Surface>
      <SectionHeader
        title={
          <span className="inline-flex items-center gap-2">
            <RiGitBranchLine className="size-5 text-accent-400" aria-hidden />
            划分预览
          </span>
        }
        subtitle="训练 / 验证 / 测试像素分布"
      />

      <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <Select
          label="选择划分"
          className="w-full sm:w-64"
          selectedKey={String(selectedSplit.id)}
          onSelectionChange={(key) => setSelectedId(Number(key))}
        >
          {sortedSplits.map((split) => (
            <SelectItem key={split.id} id={String(split.id)}>
              {split.name}
            </SelectItem>
          ))}
        </Select>
        <div
          className="flex flex-wrap items-center gap-3 pb-2 text-caption-1-medium text-text-tertiary"
          aria-label="图例"
        >
          {LEGEND.map((item) => (
            <span key={item.label} className="inline-flex items-center gap-1.5">
              <span
                aria-hidden
                className={cx(
                  "size-2.5 rounded-full border border-separator-border",
                  item.swatch,
                )}
              />
              {item.label}
            </span>
          ))}
        </div>
      </div>

      <SplitPreviewImage
        key={`${version.id}-${selectedSplit.id}`}
        baseUrl={api.datasetVersionSplitMapUrl(version.id, selectedSplit.id)}
        alt={`划分预览：${selectedSplit.name}`}
      />

      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-caption-1-medium text-text-tertiary">
        <span>训练 {selectedSplit.train_count}</span>
        <span>验证 {selectedSplit.val_count}</span>
        <span>测试 {selectedSplit.test_count}</span>
        <span>方法：{selectedSplit.method}</span>
        <span>种子：{selectedSplit.seed}</span>
      </div>
    </Surface>
  );
}

function SplitPreviewImage({ baseUrl, alt }: { baseUrl: string; alt: string }) {
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [attempt, setAttempt] = useState(0);
  const src = attempt ? `${baseUrl}&retry=${attempt}` : baseUrl;

  return (
    <div className="relative mt-3 min-h-[220px] overflow-hidden rounded-xl bg-background-primary-default">
      <img
        key={attempt}
        src={src}
        alt={alt}
        className={cx(
          "block h-auto w-full transition-opacity duration-150",
          state === "ready" ? "opacity-100" : "opacity-0",
        )}
        onLoad={() => setState("ready")}
        onError={() => setState("error")}
      />
      {state === "loading" && (
        <div className="absolute inset-0 flex items-center justify-center text-body-regular text-text-tertiary">
          加载划分预览…
        </div>
      )}
      {state === "error" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 px-4 text-center">
          <div className="text-body-medium text-text-primary">划分预览加载失败</div>
          <p className="text-caption-1-medium text-text-tertiary">
            请确认该划分仍然存在，或稍后重试。
          </p>
          <Button
            size="small"
            variant="secondary"
            onClick={() => {
              setState("loading");
              setAttempt((value) => value + 1);
            }}
          >
            重试
          </Button>
        </div>
      )}
    </div>
  );
}
