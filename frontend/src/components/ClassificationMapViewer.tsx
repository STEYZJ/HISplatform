import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  RiErrorWarningLine,
  RiRefreshLine,
  RiZoomInLine,
  RiZoomOutLine,
} from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { Slider } from "@/components/base/slider/slider";
import { Switch } from "@/components/base/switch/switch";
import {
  clampPanOffset,
  clampZoom,
  ZOOM_MAX,
  ZOOM_MIN,
  ZOOM_STEP,
  type Point,
} from "@/lib/visualization";
import { cx } from "@/utils/cx";

interface DragState {
  pointerId: number;
  startX: number;
  startY: number;
  originX: number;
  originY: number;
}

interface ViewState {
  zoom: number;
  offset: Point;
}

export function ClassificationMapViewer({
  mapUrl,
  previewUrl,
  alt = "分类图",
  className,
}: {
  mapUrl: string;
  previewUrl?: string | null;
  alt?: string;
  className?: string;
}) {
  const [view, setView] = useState<ViewState>({ zoom: 1, offset: { x: 0, y: 0 } });
  const [dragging, setDragging] = useState(false);
  const [showOverlay, setShowOverlay] = useState(false);
  const [overlayOpacity, setOverlayOpacity] = useState(50);
  const [imageError, setImageError] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<ViewState>(view);
  const dragRef = useRef<DragState | null>(null);
  const hasPreview = Boolean(previewUrl);
  const { zoom, offset } = view;

  const commitView = (next: ViewState) => {
    viewRef.current = next;
    setView(next);
  };

  const viewportSize = () => {
    const el = containerRef.current;
    return { width: el?.clientWidth ?? 0, height: el?.clientHeight ?? 0 };
  };

  const applyZoom = (target: number) => {
    const current = viewRef.current;
    const nextZoom = clampZoom(target);
    commitView({
      zoom: nextZoom,
      offset: clampPanOffset(current.offset, viewportSize(), nextZoom),
    });
  };

  const resetView = () => {
    commitView({ zoom: 1, offset: { x: 0, y: 0 } });
  };

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const handleWheel = (event: WheelEvent) => {
      if (event.deltaY === 0) return;
      event.preventDefault();
      const delta = event.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP;
      applyZoom(viewRef.current.zoom + delta);
    };
    el.addEventListener("wheel", handleWheel, { passive: false });
    return () => el.removeEventListener("wheel", handleWheel);
  }, []);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      const current = viewRef.current;
      const nextOffset = clampPanOffset(
        current.offset,
        { width: el.clientWidth, height: el.clientHeight },
        current.zoom,
      );
      if (nextOffset.x !== current.offset.x || nextOffset.y !== current.offset.y) {
        const next = { zoom: current.zoom, offset: nextOffset };
        viewRef.current = next;
        setView(next);
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const handlePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (imageError) return;
    if (event.pointerType === "mouse" && event.button !== 0) return;
    const el = containerRef.current;
    if (!el) return;
    el.setPointerCapture?.(event.pointerId);
    const current = viewRef.current;
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: current.offset.x,
      originY: current.offset.y,
    };
    setDragging(true);
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const current = viewRef.current;
    const next = {
      x: drag.originX + (event.clientX - drag.startX),
      y: drag.originY + (event.clientY - drag.startY),
    };
    commitView({
      zoom: current.zoom,
      offset: clampPanOffset(next, viewportSize(), current.zoom),
    });
  };

  const handlePointerEnd = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    const el = containerRef.current;
    if (el?.hasPointerCapture?.(event.pointerId)) {
      el.releasePointerCapture?.(event.pointerId);
    }
  };

  const resetDisabled = zoom === ZOOM_MIN && offset.x === 0 && offset.y === 0;

  return (
    <div className={cx("flex flex-col gap-3", className)}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="small"
            iconOnly
            leadingIcon={RiZoomOutLine}
            aria-label="缩小分类图"
            title="缩小"
            onClick={() => applyZoom(viewRef.current.zoom - ZOOM_STEP)}
            disabled={zoom <= ZOOM_MIN}
          />
          <span
            className="min-w-14 text-center font-mono text-caption-1-medium tabular-nums text-text-secondary"
            aria-live="polite"
          >
            {Math.round(zoom * 100)}%
          </span>
          <Button
            variant="secondary"
            size="small"
            iconOnly
            leadingIcon={RiZoomInLine}
            aria-label="放大分类图"
            title="放大"
            onClick={() => applyZoom(viewRef.current.zoom + ZOOM_STEP)}
            disabled={zoom >= ZOOM_MAX}
          />
          <Button
            variant="secondary"
            size="small"
            leadingIcon={RiRefreshLine}
            onClick={resetView}
            disabled={resetDisabled}
          >
            重置
          </Button>
        </div>
        <span className="text-caption-2-regular text-text-tertiary">
          拖拽平移 · 滚轮缩放 · 双击重置
        </span>
      </div>

      {hasPreview && (
        <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Switch size="sm" isSelected={showOverlay} onChange={setShowOverlay}>
              叠加数据集原图
            </Switch>
            <span className="text-caption-1-medium text-text-tertiary">
              透明度 {overlayOpacity}%
            </span>
          </div>
          <Slider
            label="叠加透明度"
            minValue={0}
            maxValue={100}
            step={5}
            value={overlayOpacity}
            onChange={setOverlayOpacity}
            showTooltip={false}
            formatValue={(value) => `${value}%`}
            thumbLabel="叠加透明度"
            isDisabled={!showOverlay}
          />
        </div>
      )}

      <div
        ref={containerRef}
        role="application"
        aria-label="分类图查看器：拖拽平移，滚轮缩放，双击重置"
        className={cx(
          "relative h-[320px] w-full touch-none overflow-hidden rounded-xl bg-background-primary-default select-none sm:h-[440px]",
          zoom > 1 ? (dragging ? "cursor-grabbing" : "cursor-grab") : "cursor-default",
        )}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerEnd}
        onPointerCancel={handlePointerEnd}
        onDoubleClick={resetView}
      >
        {imageError ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
            <RiErrorWarningLine className="size-5 text-status-rose-text" aria-hidden />
            <div className="text-body-medium text-text-primary">分类图加载失败</div>
            <p className="text-caption-1-medium text-text-tertiary">
              可尝试下载原 PNG 文件，或稍后刷新页面重试。
            </p>
          </div>
        ) : (
          <div
            className="h-full w-full"
            style={{
              transform: `translate3d(${offset.x}px, ${offset.y}px, 0) scale(${zoom})`,
              transformOrigin: "center",
              willChange: "transform",
            }}
          >
            <div className="relative h-full w-full">
              <img
                src={mapUrl}
                alt={alt}
                className="pointer-events-none block h-full w-full select-none object-contain"
                draggable={false}
                onError={() => setImageError(true)}
              />
              {hasPreview && showOverlay && (
                <img
                  src={previewUrl ?? ""}
                  alt="数据集原图叠加"
                  className="pointer-events-none absolute inset-0 block h-full w-full select-none object-contain"
                  style={{ opacity: overlayOpacity / 100 }}
                  draggable={false}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
