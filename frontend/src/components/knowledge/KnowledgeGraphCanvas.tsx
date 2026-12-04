import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { RiAddLine, RiSubtractLine } from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { KNOWLEDGE_TYPE_META, shortLabel } from "@/src/components/knowledge/meta";
import type { KnowledgeGraph, KnowledgeNode, KnowledgeNodeType } from "@/types";

const WIDTH = 1200;
const HEIGHT = 800;
const X = (x: number) => WIDTH / 2 + x * (WIDTH * 0.44);
const Y = (y: number) => HEIGHT / 2 + y * (HEIGHT * 0.42);

function nodeRadius(node: KnowledgeNode) {
  if (node.type === "paper") {
    return 4.5 + Math.sqrt(node.weight) * 0.9;
  }
  return 3 + Math.sqrt(node.weight) * 1.15;
}

function initialView(selectedId: string | null, nodes: KnowledgeNode[]) {
  const selected = selectedId ? nodes.find((node) => node.id === selectedId) : null;
  if (!selected) return { x: 0, y: 0, k: 1 };
  return {
    x: WIDTH / 2 - X(selected.x),
    y: HEIGHT / 2 - Y(selected.y),
    k: 1.8,
  };
}

export function KnowledgeGraphCanvas({
  graph,
  visibleTypes,
  selectedId,
  onSelect,
}: {
  graph: KnowledgeGraph;
  visibleTypes: Set<KnowledgeNodeType>;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}) {
  const [view, setView] = useState(() => initialView(selectedId, graph.nodes));
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const dragRef = useRef<{ x: number; y: number; moved: boolean } | null>(null);

  const visibleNodes = useMemo(
    () => graph.nodes.filter((node) => visibleTypes.has(node.type)),
    [graph.nodes, visibleTypes],
  );
  const nodeMap = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const visibleIds = useMemo(() => new Set(visibleNodes.map((node) => node.id)), [visibleNodes]);
  const visibleEdges = useMemo(
    () => graph.edges.filter((edge) => visibleIds.has(edge.source) && visibleIds.has(edge.target)),
    [graph.edges, visibleIds],
  );
  const adjacency = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const edge of graph.edges) {
      if (!map.has(edge.source)) map.set(edge.source, new Set());
      if (!map.has(edge.target)) map.set(edge.target, new Set());
      map.get(edge.source)!.add(edge.target);
      map.get(edge.target)!.add(edge.source);
    }
    return map;
  }, [graph.edges]);

  const focusId = hoveredId || selectedId;
  const focusNeighbors = focusId ? adjacency.get(focusId) : undefined;

  const labelIds = useMemo(() => {
    const ids = new Set(
      [...visibleNodes]
        .sort((a, b) => b.weight - a.weight)
        .slice(0, 16)
        .map((node) => node.id),
    );
    if (selectedId) ids.add(selectedId);
    if (hoveredId) ids.add(hoveredId);
    if (focusId) {
      for (const id of adjacency.get(focusId) ?? []) ids.add(id);
    }
    return ids;
  }, [visibleNodes, selectedId, hoveredId, focusId, adjacency]);

  useEffect(() => {
    const element = svgRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const factor = event.deltaY < 0 ? 1.12 : 0.89;
      setView((current) => ({
        ...current,
        k: Math.min(4, Math.max(0.45, current.k * factor)),
      }));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, []);

  const resetView = () => setView(initialView(selectedId, graph.nodes));

  const onPointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return;
    dragRef.current = { x: event.clientX, y: event.clientY, moved: false };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };

  const onPointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 2) drag.moved = true;
    drag.x = event.clientX;
    drag.y = event.clientY;
    const rect = svgRef.current?.getBoundingClientRect();
    const scale = rect && rect.width ? WIDTH / rect.width : 1;
    setView((current) => ({ ...current, x: current.x + dx * scale, y: current.y + dy * scale }));
  };

  const onPointerUp = () => {
    const moved = dragRef.current?.moved;
    dragRef.current = null;
    if (!moved) onSelect(null);
  };

  const focusColor = focusId
    ? KNOWLEDGE_TYPE_META[nodeMap.get(focusId)?.type || "paper"].color
    : "var(--color-accent-400)";

  return (
    <div className="relative h-full w-full overflow-hidden bg-background-primary-default">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="h-full w-full cursor-grab touch-none select-none active:cursor-grabbing"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => { dragRef.current = null; }}
      >
        <defs>
          <pattern id="kg-dots" width="28" height="28" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r="1" fill="var(--color-border-secondary)" opacity="0.55" />
          </pattern>
        </defs>
        <rect width={WIDTH} height={HEIGHT} fill="url(#kg-dots)" />

        <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          {visibleEdges.map((edge) => {
            const source = nodeMap.get(edge.source);
            const target = nodeMap.get(edge.target);
            if (!source || !target) return null;
            const highlighted = Boolean(
              focusId && (edge.source === focusId || edge.target === focusId),
            );
            return (
              <line
                key={edge.id}
                x1={X(source.x)}
                y1={Y(source.y)}
                x2={X(target.x)}
                y2={Y(target.y)}
                stroke={highlighted ? focusColor : "var(--color-border-secondary)"}
                strokeOpacity={highlighted ? 0.8 : 0.22}
                strokeWidth={highlighted ? 1.8 : 1}
                vectorEffect="non-scaling-stroke"
              />
            );
          })}

          {visibleNodes.map((node) => {
            const isFocus = node.id === focusId;
            const isNeighbor = Boolean(focusNeighbors?.has(node.id));
            const dimmed = Boolean(focusId && !isFocus && !isNeighbor);
            const meta = KNOWLEDGE_TYPE_META[node.type];
            const r = nodeRadius(node);
            return (
              <g
                key={node.id}
                opacity={dimmed ? 0.18 : 1}
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => onSelect(node.id)}
                onMouseEnter={() => setHoveredId(node.id)}
                onMouseLeave={() => setHoveredId(null)}
                className="cursor-pointer"
              >
                <circle
                  cx={X(node.x)}
                  cy={Y(node.y)}
                  r={isFocus ? r + 2 : r}
                  fill={meta.color}
                  stroke={selectedId === node.id ? "var(--color-text-primary)" : "transparent"}
                  strokeWidth={selectedId === node.id ? 1.6 : 0}
                />
                {labelIds.has(node.id) && (
                  <text
                    x={X(node.x)}
                    y={Y(node.y) - r - 5}
                    textAnchor="middle"
                    fontSize={node.type === "paper" ? 11 : 10}
                    fill="var(--color-text-secondary)"
                    stroke="var(--color-background-primary-default)"
                    strokeWidth={2.5}
                    paintOrder="stroke"
                    pointerEvents="none"
                  >
                    {shortLabel(node.label, node.type === "paper" ? 32 : 22)}
                  </text>
                )}
                <title>{`${meta.label} · ${node.label}`}</title>
              </g>
            );
          })}
        </g>
      </svg>

      <div className="absolute bottom-3 right-3 flex items-center gap-1 rounded-xl border border-border-secondary bg-background-secondary-default p-1 shadow-xs">
        <IconButton
          size="small"
          icon={RiSubtractLine}
          aria-label="缩小"
          onClick={() => setView((current) => ({ ...current, k: Math.max(0.45, current.k / 1.2) }))}
        />
        <span className="w-10 text-center font-mono text-caption-2-medium text-text-tertiary">
          {Math.round(view.k * 100)}%
        </span>
        <IconButton
          size="small"
          icon={RiAddLine}
          aria-label="放大"
          onClick={() => setView((current) => ({ ...current, k: Math.min(4, current.k * 1.2) }))}
        />
        <Button size="small" variant="secondary" onClick={resetView}>重置</Button>
      </div>

      {!visibleNodes.length && (
        <div className="absolute inset-0 flex items-center justify-center text-body-regular text-text-tertiary">
          请至少勾选一种节点类型
        </div>
      )}
    </div>
  );
}
