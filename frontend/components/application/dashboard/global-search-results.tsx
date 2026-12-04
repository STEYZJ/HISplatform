"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { RiBookOpenLine, RiBox3Line, RiContrastLine, RiDatabase2Line, RiFlaskLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { formatMetric } from "@/lib/format";
import { Tag } from "@/src/components/Tag";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <div className="px-2 text-caption-2-medium text-text-tertiary">{title}</div>
      <div className="flex flex-col gap-0.5">{children}</div>
    </div>
  );
}

export function GlobalSearchResults({ query, onNavigate }: { query: string; onNavigate: () => void }) {
  const [debounced, setDebounced] = useState(query.trim());
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 220);
    return () => window.clearTimeout(timer);
  }, [query]);

  const enabled = debounced.length >= 1;
  const { data, isFetching } = useQuery({
    queryKey: ["global-search", debounced],
    queryFn: () => api.globalSearch(debounced),
    enabled,
    staleTime: 10_000,
  });

  if (!enabled) return null;
  const total = data
    ? data.runs.length + data.models.length + data.datasets.length + data.assets.length + (data.papers?.length || 0)
    : 0;

  return (
    <div className="flex flex-col gap-3 px-1 pb-2">
      {isFetching && !data ? <div className="px-2 py-2 text-caption-1-medium text-text-tertiary">搜索中…</div> : null}
      {!isFetching && data && total === 0 ? <div className="px-2 py-2 text-caption-1-medium text-text-tertiary">没有匹配结果</div> : null}
      {data?.runs.length ? (
        <Section title="实验">
          {data.runs.map((run) => (
            <Link key={run.id} to={`/runs/${run.id}`} onClick={onNavigate} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover">
              <RiFlaskLine className="size-4 shrink-0 text-foreground-icon-secondary" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-caption-1-medium text-text-primary">#{run.id} {run.name}</span>
                <span className="block truncate text-caption-2-regular text-text-tertiary">{run.model || "—"} · {run.dataset || "—"}</span>
              </span>
              <span className="shrink-0 font-mono text-caption-2-regular text-text-secondary">{formatMetric(run.oa)}</span>
            </Link>
          ))}
          <Link to={`/runs?q=${encodeURIComponent(debounced)}`} onClick={onNavigate} className="px-2 py-1 text-caption-2-medium text-accent-400 hover:underline">查看全部实验</Link>
        </Section>
      ) : null}
      {data?.models.length ? (
        <Section title="模型">
          {data.models.map((model) => (
            <Link key={model.id} to={`/models/${model.id}`} onClick={onNavigate} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover">
              <RiBox3Line className="size-4 shrink-0 text-foreground-icon-secondary" />
              <span className="min-w-0 flex-1 truncate text-caption-1-medium text-text-primary">{model.name}</span>
              <span className="shrink-0 text-caption-2-regular text-text-tertiary">{model.family}</span>
            </Link>
          ))}
        </Section>
      ) : null}
      {data?.datasets.length ? (
        <Section title="数据集">
          {data.datasets.map((dataset) => (
            <Link key={dataset.id} to={`/datasets/${dataset.id}`} onClick={onNavigate} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover">
              <RiDatabase2Line className="size-4 shrink-0 text-foreground-icon-secondary" />
              <span className="min-w-0 flex-1 truncate text-caption-1-medium text-text-primary">{dataset.name}</span>
            </Link>
          ))}
        </Section>
      ) : null}
      {data?.assets.length ? (
        <Section title="模型资产">
          {data.assets.map((asset) => (
            <Link key={asset.id} to={`/runs/${asset.run_id}`} onClick={onNavigate} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover">
              <RiContrastLine className="size-4 shrink-0 text-foreground-icon-secondary" />
              <span className="min-w-0 flex-1 truncate text-caption-1-medium text-text-primary">{asset.name}</span>
            </Link>
          ))}
        </Section>
      ) : null}
      {data?.papers?.length ? (
        <Section title="论文库">
          {data.papers.map((paper) => (
            <Link key={paper.id} to={`/papers/${paper.id}`} onClick={onNavigate} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover">
              <RiBookOpenLine className="size-4 shrink-0 text-foreground-icon-secondary" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-caption-1-medium text-text-primary">{paper.title}</span>
                <span className="block truncate text-caption-2-regular text-text-tertiary">
                  {paper.authors || "未填写作者"}{paper.year ? ` · ${paper.year}` : ""}
                </span>
              </span>
              <Tag domain="paper_status" value={paper.status} />
            </Link>
          ))}
          <Link to={`/papers?q=${encodeURIComponent(debounced)}`} onClick={onNavigate} className="px-2 py-1 text-caption-2-medium text-accent-400 hover:underline">查看全部论文</Link>
        </Section>
      ) : null}
    </div>
  );
}
