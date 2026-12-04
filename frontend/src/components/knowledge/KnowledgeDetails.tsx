import { useMemo } from "react";
import { Link } from "react-router-dom";
import { RiExternalLinkLine } from "@remixicon/react";
import { Chip } from "@/components/base/badges/chip";
import { KNOWLEDGE_TYPE_META, KNOWLEDGE_TYPES, shortLabel } from "@/src/components/knowledge/meta";
import type { KnowledgeGraph, KnowledgeNode } from "@/types";

export function KnowledgeDetails({
  graph,
  selectedId,
  onSelect,
}: {
  graph: KnowledgeGraph;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}) {
  const nodeMap = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const neighbors = useMemo(() => {
    if (!selectedId) return [];
    const ids = new Set<string>();
    for (const edge of graph.edges) {
      if (edge.source === selectedId) ids.add(edge.target);
      if (edge.target === selectedId) ids.add(edge.source);
    }
    return [...ids].map((id) => nodeMap.get(id)).filter(Boolean) as KnowledgeNode[];
  }, [graph.edges, nodeMap, selectedId]);

  const selected = selectedId ? nodeMap.get(selectedId) : null;

  if (!selected) {
    return (
      <div className="flex flex-col gap-3">
        <div>
          <h3 className="text-title-3-semibold text-text-primary">知识图谱</h3>
          <p className="mt-1 text-body-regular text-text-tertiary">
            点击任意节点查看关联论文。滚轮缩放，拖拽画布平移。
          </p>
        </div>
        <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3">
          {KNOWLEDGE_TYPES.map((type) => {
            const meta = KNOWLEDGE_TYPE_META[type];
            const count = graph.nodes.filter((node) => node.type === type).length;
            return (
              <div key={type} className="flex items-center gap-2 text-caption-1-medium text-text-secondary">
                <span className="size-2.5 rounded-full" style={{ background: meta.color }} />
                <span className="flex-1">{meta.label}</span>
                <span className="font-mono text-text-tertiary">{count}</span>
              </div>
            );
          })}
        </div>
        <p className="text-caption-1-medium text-text-tertiary">
          图谱由论文、作者、期刊/会议、标签、关键词、年份和分区实时生成；上传或编辑论文后会自动更新。
        </p>
      </div>
    );
  }

  const grouped = KNOWLEDGE_TYPES
    .filter((type) => type !== "paper")
    .map((type) => ({
      type,
      items: neighbors.filter((node) => node.type === type),
    }))
    .filter((group) => group.items.length);

  const paperNeighbors = neighbors
    .filter((node) => node.type === "paper")
    .sort((a, b) => (
      (Number(b.meta.year) || 0) - (Number(a.meta.year) || 0)
      || a.label.localeCompare(b.label)
    ));

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <span
            className="size-2.5 rounded-full"
            style={{ background: KNOWLEDGE_TYPE_META[selected.type].color }}
          />
          <span className="text-caption-1-medium text-text-tertiary">
            {KNOWLEDGE_TYPE_META[selected.type].label}
          </span>
          <span className="ms-auto font-mono text-caption-2-regular text-text-tertiary">
            {selected.weight} 条关联
          </span>
        </div>
        <h3 className="break-words text-title-3-semibold text-text-primary">{selected.label}</h3>
      </div>

      {selected.type === "paper" && selected.meta.paper_id && (
        <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-secondary">
          <div className="flex justify-between gap-2">
            <span className="text-text-tertiary">期刊 / 会议</span>
            <span className="text-right">{selected.meta.venue || "—"}</span>
          </div>
          <div className="flex justify-between gap-2">
            <span className="text-text-tertiary">年份</span>
            <span>{selected.meta.year || "—"}</span>
          </div>
          <div className="flex justify-between gap-2">
            <span className="text-text-tertiary">分区</span>
            <span>{selected.meta.partition || "未分区"}</span>
          </div>
          <div className="flex justify-between gap-2">
            <span className="text-text-tertiary">作者</span>
            <span className="max-w-[70%] text-right">{selected.meta.authors || "—"}</span>
          </div>
          <Link
            to={`/papers/${selected.meta.paper_id}`}
            className="mt-1 inline-flex items-center gap-1 text-accent-400 hover:underline"
          >
            打开论文详情
            <RiExternalLinkLine className="size-3.5" />
          </Link>
        </div>
      )}

      {selected.type !== "paper" && paperNeighbors.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2">
            <Chip variant="caption" color="neutral">论文</Chip>
            <span className="text-caption-2-regular text-text-tertiary">{paperNeighbors.length}</span>
          </div>
          <div className="flex flex-col gap-0.5">
            {paperNeighbors.map((node) => (
              <div key={node.id} className="flex items-start gap-1">
                <button
                  type="button"
                  onClick={() => onSelect(node.id)}
                  className="min-w-0 flex-1 rounded-lg px-2 py-1.5 text-left transition hover:bg-background-secondary-hover"
                >
                  <span className="block truncate text-caption-1-medium text-text-secondary">
                    {node.label}
                  </span>
                  <span className="block truncate text-caption-2-regular text-text-tertiary">
                    {[node.meta.venue, node.meta.year].filter(Boolean).join(" · ") || "—"}
                  </span>
                </button>
                {node.meta.paper_id && (
                  <Link
                    to={`/papers/${node.meta.paper_id}`}
                    aria-label={`打开 ${node.label}`}
                    className="mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-secondary-hover"
                  >
                    <RiExternalLinkLine className="size-3.5" />
                  </Link>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {grouped.length ? (
        grouped.map((group) => (
          <div key={group.type} className="flex flex-col gap-1.5">
            <div className="flex items-center gap-2">
              <Chip variant="caption" color="neutral">
                {KNOWLEDGE_TYPE_META[group.type].label}
              </Chip>
              <span className="text-caption-2-regular text-text-tertiary">{group.items.length}</span>
            </div>
            <div className="flex flex-col gap-0.5">
              {group.items.map((node) => (
                <div key={node.id} className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => onSelect(node.id)}
                    className="min-w-0 flex-1 truncate rounded-lg px-2 py-1 text-left text-caption-1-medium text-text-secondary transition hover:bg-background-secondary-hover hover:text-text-primary"
                  >
                    {shortLabel(node.label, 40)}
                  </button>
                  {node.type === "paper" && node.meta.paper_id && (
                    <Link
                      to={`/papers/${node.meta.paper_id}`}
                      aria-label={`打开 ${node.label}`}
                      className="inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-secondary-hover"
                    >
                      <RiExternalLinkLine className="size-3.5" />
                    </Link>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))
      ) : paperNeighbors.length ? null : (
        <div className="text-caption-1-medium text-text-tertiary">没有其他关联节点。</div>
      )}
    </div>
  );
}
