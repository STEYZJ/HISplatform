import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { RiAddLine, RiSubtractLine } from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { shortLabel } from "@/src/components/knowledge/meta";
import type { KnowledgeGraph, KnowledgeNodeType } from "@/types";

interface SimNode extends SimulationNodeDatum {
  id: string;
  type: KnowledgeNodeType;
  label: string;
  weight: number;
  meta: Record<string, unknown>;
}

interface SimLink extends SimulationLinkDatum<SimNode> {
  id: string;
  type: Exclude<KnowledgeNodeType, "paper">;
  source: string | SimNode;
  target: string | SimNode;
}

interface Palette {
  colors: Record<KnowledgeNodeType, string>;
  text: string;
  edge: string;
  background: string;
  selected: string;
}

function readPalette(): Palette {
  const style = getComputedStyle(document.documentElement);
  const value = (name: string, fallback: string) =>
    style.getPropertyValue(name).trim() || fallback;
  return {
    colors: {
      paper: value("--color-chart-1", "#3b82f6"),
      venue: value("--color-chart-2", "#14b8a6"),
      keyword: value("--color-chart-3", "#84cc16"),
      author: value("--color-chart-4", "#a855f7"),
      partition: value("--color-chart-5", "#f43f5e"),
      tag: value("--color-chart-6", "#f59e0b"),
      year: value("--color-chart-8", "#64748b"),
    },
    text: value("--color-text-secondary", "#475569"),
    edge: value("--color-border-secondary", "#e2e8f0"),
    background: value("--color-background-primary-default", "#ffffff"),
    selected: value("--color-text-primary", "#0f172a"),
  };
}

function nodeRadius(node: { type: KnowledgeNodeType; weight: number }) {
  if (node.type === "paper") return 5.5 + Math.sqrt(node.weight) * 1.0;
  return 3.8 + Math.sqrt(node.weight) * 1.2;
}

function linkDistance(link: SimLink) {
  if (link.type === "author") return 60;
  if (link.type === "venue") return 95;
  if (link.type === "keyword") return 75;
  return 60;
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
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const simulationRef = useRef<Simulation<SimNode, SimLink> | null>(null);
  const nodesRef = useRef<SimNode[]>([]);
  const linksRef = useRef<SimLink[]>([]);
  const nodeMapRef = useRef<Map<string, SimNode>>(new Map());
  const adjacencyRef = useRef<Map<string, Set<string>>>(new Map());
  const labelCandidatesRef = useRef<SimNode[]>([]);
  const positionsRef = useRef<Map<string, { x: number; y: number }>>(new Map());
  const viewRef = useRef({ x: 0, y: 0, k: 0.9 });
  const sizeRef = useRef({ width: 0, height: 0, dpr: 1 });
  const paletteRef = useRef<Palette>(readPalette());
  const hoverRef = useRef<string | null>(null);
  const selectedRef = useRef<string | null>(selectedId);
  const dragRef = useRef<{
    node: SimNode | null;
    x: number;
    y: number;
    moved: boolean;
  } | null>(null);
  const fittedRef = useRef(false);
  const [zoomLabel, setZoomLabel] = useState(90);

  const visibleNodes = useMemo(
    () => graph.nodes.filter((node) => visibleTypes.has(node.type)),
    [graph.nodes, visibleTypes],
  );
  const nodeTypes = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node.type])),
    [graph.nodes],
  );
  const visibleEdges = useMemo(
    () =>
      graph.edges.filter(
        (edge) =>
          visibleTypes.has(nodeTypes.get(edge.source)!) &&
          visibleTypes.has(nodeTypes.get(edge.target)!),
      ),
    [graph.edges, nodeTypes, visibleTypes],
  );

  const visibleNodesRef = useRef(visibleNodes);
  const visibleEdgesRef = useRef(visibleEdges);

  useEffect(() => {
    visibleNodesRef.current = visibleNodes;
    visibleEdgesRef.current = visibleEdges;
  }, [visibleNodes, visibleEdges]);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const { width, height, dpr } = sizeRef.current;
    if (!width || !height) return;
    const palette = paletteRef.current;
    const view = viewRef.current;
    const nodes = nodesRef.current;
    const links = linksRef.current;
    const nodeMap = nodeMapRef.current;

    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    context.clearRect(0, 0, width, height);
    context.save();
    context.translate(view.x, view.y);
    context.scale(view.k, view.k);

    const focusId = hoverRef.current || selectedRef.current;
    const focus = focusId ? nodeMap.get(focusId) : undefined;
    const neighbors = focusId ? adjacencyRef.current.get(focusId) : undefined;
    const focusColor = focus ? palette.colors[focus.type] : palette.colors.paper;

    context.lineCap = "round";
    for (const link of links) {
      const source = typeof link.source === "string" ? nodeMap.get(link.source) : link.source;
      const target = typeof link.target === "string" ? nodeMap.get(link.target) : link.target;
      if (!source || !target || source.x === undefined || source.y === undefined
        || target.x === undefined || target.y === undefined) continue;
      const highlighted = Boolean(
        focusId && (source.id === focusId || target.id === focusId),
      );
      context.globalAlpha = highlighted ? 0.78 : 0.2;
      context.strokeStyle = highlighted ? focusColor : palette.edge;
      context.lineWidth = (highlighted ? 1.8 : 1) / view.k;
      context.beginPath();
      context.moveTo(source.x, source.y);
      context.lineTo(target.x, target.y);
      context.stroke();
    }

    context.globalAlpha = 1;
    for (const node of nodes) {
      if (node.x === undefined || node.y === undefined) continue;
      const isFocus = node.id === focusId;
      const isNeighbor = Boolean(neighbors?.has(node.id));
      const dimmed = Boolean(focusId && !isFocus && !isNeighbor);
      const radius = Math.max(nodeRadius(node), 4.2 / view.k);
      context.globalAlpha = dimmed ? 0.14 : 1;
      context.fillStyle = palette.colors[node.type];
      context.beginPath();
      context.arc(node.x, node.y, isFocus ? radius + 1.5 : radius, 0, Math.PI * 2);
      context.fill();
      if (selectedRef.current === node.id || isFocus) {
        context.globalAlpha = 1;
        context.strokeStyle = selectedRef.current === node.id ? palette.selected : palette.background;
        context.lineWidth = (selectedRef.current === node.id ? 2 : 1.5) / view.k;
        context.stroke();
      }
    }

    const labelNodes: SimNode[] = [];
    const labelSeen = new Set<string>();
    const addLabel = (id: string | null | undefined) => {
      if (!id || labelSeen.has(id)) return;
      const node = nodeMap.get(id);
      if (node) {
        labelSeen.add(id);
        labelNodes.push(node);
      }
    };
    addLabel(selectedRef.current);
    addLabel(hoverRef.current);
    if (neighbors) {
      for (const id of neighbors) addLabel(id);
    }
    const take = view.k > 1.4 ? 56 : 18;
    for (const node of labelCandidatesRef.current.slice(0, take)) addLabel(node.id);

    const fontSize = 11 / view.k;
    context.font = `${fontSize}px Inter, system-ui, -apple-system, sans-serif`;
    context.textAlign = "center";
    context.textBaseline = "bottom";
    const placed: { left: number; right: number; top: number; bottom: number }[] = [];
    for (const node of labelNodes) {
      if (node.x === undefined || node.y === undefined) continue;
      const text = shortLabel(node.label, node.type === "paper" ? 34 : 24);
      const width = context.measureText(text).width;
      const y = node.y - Math.max(nodeRadius(node), 4.2 / view.k) - 4 / view.k;
      const left = node.x - width / 2;
      const right = node.x + width / 2;
      const top = y - fontSize;
      if (placed.some((rect) => (
        left < rect.right && right > rect.left && top < rect.bottom && y > rect.top
      ))) continue;
      placed.push({ left, right, top, bottom: y });
      context.globalAlpha = 0.92;
      context.lineWidth = 3 / view.k;
      context.strokeStyle = palette.background;
      context.strokeText(text, node.x, y);
      context.fillStyle = palette.text;
      context.fillText(text, node.x, y);
    }
    context.globalAlpha = 1;
    context.restore();
  }, []);

  const savePositions = useCallback(() => {
    for (const node of nodesRef.current) {
      if (typeof node.x === "number" && typeof node.y === "number") {
        positionsRef.current.set(node.id, { x: node.x, y: node.y });
      }
    }
  }, []);

  const fitView = useCallback(() => {
    const { width, height } = sizeRef.current;
    const nodes = nodesRef.current;
    if (!width || !height || !nodes.length) return;
    const xs = nodes
      .map((node) => node.x)
      .filter((value): value is number => typeof value === "number")
      .sort((a, b) => a - b);
    const ys = nodes
      .map((node) => node.y)
      .filter((value): value is number => typeof value === "number")
      .sort((a, b) => a - b);
    if (!xs.length || !ys.length) return;
    const at = (values: number[], ratio: number) =>
      values[Math.min(values.length - 1, Math.max(0, Math.floor(values.length * ratio)))];
    const minX = at(xs, 0.03);
    const maxX = at(xs, 0.97);
    const minY = at(ys, 0.03);
    const maxY = at(ys, 0.97);
    const spanX = Math.max(80, maxX - minX);
    const spanY = Math.max(80, maxY - minY);
    const padding = 70;
    const k = Math.max(
      0.15,
      Math.min((width - padding * 2) / spanX, (height - padding * 2) / spanY, 2.5),
    );
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    viewRef.current = {
      k,
      x: width / 2 - cx * k,
      y: height / 2 - cy * k,
    };
    setZoomLabel(Math.round(k * 100));
    draw();
  }, [draw]);

  const zoomBy = (factor: number) => {
    const { width, height } = sizeRef.current;
    const view = viewRef.current;
    const next = Math.min(6, Math.max(0.12, view.k * factor));
    const cx = width / 2;
    const cy = height / 2;
    view.x = cx - (cx - view.x) * (next / view.k);
    view.y = cy - (cy - view.y) * (next / view.k);
    view.k = next;
    setZoomLabel(Math.round(next * 100));
    draw();
  };

  const signature = `${graph.updated_at}|${[...visibleTypes].sort().join(",")}`;

  useEffect(() => {
    savePositions();
    simulationRef.current?.stop();

    const sourceNodes = visibleNodesRef.current;
    const simNodes: SimNode[] = sourceNodes.map((node, index) => {
      const saved = positionsRef.current.get(node.id);
      const angle = index * 2.399963229728653;
      const radius = Math.sqrt((index + 1) / Math.max(1, sourceNodes.length)) * 520;
      return {
        id: node.id,
        type: node.type,
        label: node.label,
        weight: node.weight,
        meta: node.meta as Record<string, unknown>,
        x: saved?.x ?? Math.cos(angle) * radius,
        y: saved?.y ?? Math.sin(angle) * radius,
      };
    });
    const simLinks: SimLink[] = visibleEdgesRef.current.map((edge) => ({
      id: edge.id,
      type: edge.type,
      source: edge.source,
      target: edge.target,
    }));
    const nodeMap = new Map(simNodes.map((node) => [node.id, node]));
    const adjacency = new Map<string, Set<string>>();
    for (const link of simLinks) {
      const source = String(link.source);
      const target = String(link.target);
      if (!adjacency.has(source)) adjacency.set(source, new Set());
      if (!adjacency.has(target)) adjacency.set(target, new Set());
      adjacency.get(source)!.add(target);
      adjacency.get(target)!.add(source);
    }

    nodesRef.current = simNodes;
    linksRef.current = simLinks;
    nodeMapRef.current = nodeMap;
    adjacencyRef.current = adjacency;
    labelCandidatesRef.current = [...simNodes].sort((a, b) => b.weight - a.weight);

    const simulation = forceSimulation<SimNode>(simNodes)
      .force("link", forceLink<SimNode, SimLink>(simLinks).id((node) => node.id).distance(linkDistance).strength(0.25))
      .force("charge", forceManyBody<SimNode>().strength((node) => -45 - Math.min(90, node.weight * 2.5)).distanceMax(550))
      .force("center", forceCenter(0, 0))
      .force("x", forceX(0).strength(0.03))
      .force("y", forceY(0).strength(0.03))
      .force("collide", forceCollide<SimNode>().radius((node) => nodeRadius(node) + 2).iterations(1))
      .velocityDecay(0.38)
      .alphaDecay(0.025)
      .on("tick", draw)
      .on("end", () => {
        savePositions();
        if (!fittedRef.current) {
          fittedRef.current = true;
          fitView();
        }
      });
    simulationRef.current = simulation;
    simulation.alpha(0.9).restart();

    return () => {
      simulation.stop();
    };
  }, [signature, draw, fitView, savePositions]);

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;
    const resize = () => {
      const rect = container.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = window.devicePixelRatio || 1;
      sizeRef.current = { width: rect.width, height: rect.height, dpr };
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      if (!viewRef.current.x && !viewRef.current.y) {
        viewRef.current.x = rect.width / 2;
        viewRef.current.y = rect.height / 2;
      }
      draw();
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(container);
    return () => observer.disconnect();
  }, [draw]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const mx = event.clientX - rect.left;
      const my = event.clientY - rect.top;
      const view = viewRef.current;
      const factor = event.deltaY < 0 ? 1.12 : 0.89;
      const next = Math.min(6, Math.max(0.12, view.k * factor));
      view.x = mx - (mx - view.x) * (next / view.k);
      view.y = my - (my - view.y) * (next / view.k);
      view.k = next;
      setZoomLabel(Math.round(next * 100));
      draw();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [draw]);

  useEffect(() => {
    const observer = new MutationObserver(() => {
      paletteRef.current = readPalette();
      draw();
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-theme", "style"],
    });
    return () => observer.disconnect();
  }, [draw]);

  useEffect(() => {
    selectedRef.current = selectedId;
    draw();
  }, [selectedId, draw]);

  const toWorld = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    const view = viewRef.current;
    return {
      x: (event.clientX - rect.left - view.x) / view.k,
      y: (event.clientY - rect.top - view.y) / view.k,
    };
  };

  const findNode = (world: { x: number; y: number }) => {
    const view = viewRef.current;
    let best: SimNode | null = null;
    let bestDistance = Infinity;
    for (const node of nodesRef.current) {
      if (typeof node.x !== "number" || typeof node.y !== "number") continue;
      const distance = Math.hypot(node.x - world.x, node.y - world.y);
      if (
        distance <= Math.max(nodeRadius(node), 4 / view.k) + 5 / view.k
        && distance < bestDistance
      ) {
        best = node;
        bestDistance = distance;
      }
    }
    return best;
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (event.button !== 0) return;
    const world = toWorld(event);
    const node = findNode(world);
    dragRef.current = {
      node,
      x: event.clientX,
      y: event.clientY,
      moved: false,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (node) {
      node.fx = node.x;
      node.fy = node.y;
    }
    event.currentTarget.style.cursor = "grabbing";
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const drag = dragRef.current;
    const canvas = event.currentTarget;
    if (!drag) {
      const node = findNode(toWorld(event));
      const next = node?.id ?? null;
      if (next !== hoverRef.current) {
        hoverRef.current = next;
        draw();
      }
      canvas.style.cursor = node ? "pointer" : "grab";
      return;
    }
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 2) drag.moved = true;
    if (drag.node) {
      const world = toWorld(event);
      drag.node.fx = world.x;
      drag.node.fy = world.y;
      if (drag.moved) {
        simulationRef.current?.alphaTarget(0.22).restart();
      }
      draw();
    } else {
      const view = viewRef.current;
      view.x += dx;
      view.y += dy;
      draw();
    }
    drag.x = event.clientX;
    drag.y = event.clientY;
  };

  const onPointerUp = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag) return;
    if (drag.node) {
      drag.node.fx = null;
      drag.node.fy = null;
      simulationRef.current?.alphaTarget(0);
      if (drag.moved) savePositions();
      else onSelect(drag.node.id);
    } else if (!drag.moved) {
      onSelect(null);
    }
    const canvas = canvasRef.current;
    if (canvas) canvas.style.cursor = "grab";
  };

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-background-primary-default"
    >
      <canvas
        ref={canvasRef}
        className="h-full w-full touch-none select-none"
        style={{
          cursor: "grab",
          backgroundImage:
            "radial-gradient(circle, var(--color-border-secondary) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => {
          dragRef.current = null;
          if (hoverRef.current) {
            hoverRef.current = null;
            draw();
          }
        }}
      />

      <div className="pointer-events-none absolute inset-x-0 top-0 flex justify-center p-3">
        <span className="rounded-full bg-background-secondary-default/90 px-3 py-1 text-caption-2-regular text-text-tertiary shadow-xs">
          拖拽节点调整布局 · 拖拽空白平移 · 滚轮缩放 · 点击节点查看关联
        </span>
      </div>

      <div className="absolute bottom-3 right-3 flex items-center gap-1 rounded-xl border border-border-secondary bg-background-secondary-default p-1 shadow-xs">
        <IconButton
          size="small"
          icon={RiSubtractLine}
          aria-label="缩小"
          onClick={() => zoomBy(1 / 1.2)}
        />
        <span className="w-10 text-center font-mono text-caption-2-medium text-text-tertiary">
          {zoomLabel}%
        </span>
        <IconButton
          size="small"
          icon={RiAddLine}
          aria-label="放大"
          onClick={() => zoomBy(1.2)}
        />
        <Button size="small" variant="secondary" onClick={fitView}>适应视图</Button>
      </div>

      {!visibleNodes.length && (
        <div className="absolute inset-0 flex items-center justify-center text-body-regular text-text-tertiary">
          请至少勾选一种节点类型
        </div>
      )}
    </div>
  );
}
