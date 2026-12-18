import type { ApiTokenItem } from "@/types";

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface ImageRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface MapClickInput {
  clientX: number;
  clientY: number;
  rect: ImageRect;
  naturalWidth: number;
  naturalHeight: number;
  /** Dataset shape in `[height, width]` order. */
  shape?: readonly number[] | null;
}

export type TokenStatus = "active" | "revoked" | "expired";

export const ZOOM_MIN = 1;
export const ZOOM_MAX = 4;
export const ZOOM_STEP = 0.25;

function positiveFinite(value: unknown): number | null {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return null;
  return number;
}

/**
 * Read `[height, width]` metadata from a dataset version shape.
 * Returns `null` when the shape is missing or malformed so callers can fall
 * back to preview image dimensions without crashing.
 */
export function datasetDimensions(shape?: readonly number[] | null): Size | null {
  if (!shape || shape.length < 2) return null;
  const height = positiveFinite(shape[0]);
  const width = positiveFinite(shape[1]);
  if (height === null || width === null) return null;
  return { width: Math.floor(width), height: Math.floor(height) };
}

/**
 * Clamp a pixel index into `[0, size - 1]`.
 * `size` is the number of pixels along the axis, not the maximum index.
 */
export function clampPixelCoordinate(value: number, size: number): number {
  const dimension = Number.isFinite(size) ? Math.floor(size) : 0;
  if (dimension <= 0) return 0;
  if (!Number.isFinite(value)) return 0;
  return Math.min(dimension - 1, Math.max(0, Math.floor(value)));
}

/**
 * Map a click in client coordinates to dataset pixel coordinates.
 * The preview image is assumed to preserve its natural aspect ratio (no crop).
 * If `shape` is unavailable, natural image dimensions are used instead.
 */
export function mapClickToPixel(input: MapClickInput): Point | null {
  const { rect, clientX, clientY } = input;
  if (
    !rect ||
    !Number.isFinite(rect.left) ||
    !Number.isFinite(rect.top) ||
    !Number.isFinite(rect.width) ||
    !Number.isFinite(rect.height) ||
    rect.width <= 0 ||
    rect.height <= 0 ||
    !Number.isFinite(clientX) ||
    !Number.isFinite(clientY)
  ) {
    return null;
  }

  const ratioX = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
  const ratioY = Math.min(1, Math.max(0, (clientY - rect.top) / rect.height));
  const naturalWidth = positiveFinite(input.naturalWidth) ?? rect.width;
  const naturalHeight = positiveFinite(input.naturalHeight) ?? rect.height;
  const dims = datasetDimensions(input.shape);
  const width = dims?.width ?? naturalWidth;
  const height = dims?.height ?? naturalHeight;

  return {
    x: clampPixelCoordinate(ratioX * width, width),
    y: clampPixelCoordinate(ratioY * height, height),
  };
}

/**
 * Convert a pixel coordinate to a percentage position for an overlay marker.
 * The marker is centered on the pixel, so `(x + 0.5) / width` is used.
 */
export function pixelMarkerPercent(
  pixel: Point | null | undefined,
  dims: Size | null | undefined,
): Point | null {
  if (!pixel || !dims) return null;
  const width = positiveFinite(dims.width);
  const height = positiveFinite(dims.height);
  if (width === null || height === null) return null;
  const x = clampPixelCoordinate(pixel.x, width);
  const y = clampPixelCoordinate(pixel.y, height);
  return {
    x: ((x + 0.5) / width) * 100,
    y: ((y + 0.5) / height) * 100,
  };
}

export function clampZoom(
  value: number,
  min: number = ZOOM_MIN,
  max: number = ZOOM_MAX,
): number {
  const lower = Number.isFinite(min) ? min : ZOOM_MIN;
  const upper = Number.isFinite(max) ? max : ZOOM_MAX;
  const safeMin = Math.min(lower, upper);
  const safeMax = Math.max(lower, upper);
  if (!Number.isFinite(value)) return safeMin;
  return Math.min(safeMax, Math.max(safeMin, value));
}

/**
 * Keep the drag offset inside the pannable area at the current zoom level.
 * At 100% zoom the offset is clamped to zero; zooming in exposes
 * `(zoom - 1) / 2` of the viewport in each direction.
 */
export function clampPanOffset(offset: Point, viewport: Size, zoom: number): Point {
  const width = Number.isFinite(viewport.width) ? Math.max(0, viewport.width) : 0;
  const height = Number.isFinite(viewport.height) ? Math.max(0, viewport.height) : 0;
  const safeZoom = Number.isFinite(zoom) && zoom > 1 ? zoom : 1;
  const maxX = ((safeZoom - 1) * width) / 2;
  const maxY = ((safeZoom - 1) * height) / 2;
  const x = Number.isFinite(offset.x) ? offset.x : 0;
  const y = Number.isFinite(offset.y) ? offset.y : 0;
  const clampAxis = (value: number, limit: number) => {
    if (limit <= 0) return 0;
    const clamped = Math.min(limit, Math.max(-limit, value));
    return clamped === 0 ? 0 : clamped;
  };
  return {
    x: clampAxis(x, maxX),
    y: clampAxis(y, maxY),
  };
}

export function formatSpectrumValue(
  value: number | null | undefined,
  digits = 4,
): string {
  if (value === null || value === undefined) return "—";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "—";
  const safeDigits = Number.isFinite(digits)
    ? Math.min(10, Math.max(0, Math.trunc(digits)))
    : 4;
  const formatted = numeric.toFixed(safeDigits);
  return /^-0(?:\.0+)?$/.test(formatted) ? formatted.slice(1) : formatted;
}

/**
 * Resolve a GT class id to a display label. `null` / `<= 0` are background
 * (unlabeled) pixels; class names are indexed from class 1.
 */
export function spectrumClassLabel(
  classId: number | null | undefined,
  classNames?: readonly string[] | null,
): string {
  if (classId === null || classId === undefined) return "背景/未标注";
  const numeric = Number(classId);
  if (!Number.isFinite(numeric) || numeric <= 0) return "背景/未标注";
  const name = classNames?.[Math.trunc(numeric) - 1];
  return name || `类别 ${Math.trunc(numeric)}`;
}

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const time = new Date(value).getTime();
  return Number.isFinite(time) ? time : null;
}

export function tokenStatus(
  token: Pick<ApiTokenItem, "expires_at" | "revoked_at">,
  now: Date | string | number = Date.now(),
): TokenStatus {
  if (token.revoked_at) return "revoked";
  const expiresAt = parseTime(token.expires_at);
  const nowTime = now instanceof Date ? now.getTime() : new Date(now).getTime();
  if (expiresAt !== null && Number.isFinite(nowTime) && expiresAt <= nowTime) {
    return "expired";
  }
  return "active";
}

export function formatTokenDate(
  value: string | null | undefined,
  empty = "—",
): string {
  if (!value) return empty;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatTokenExpiry(value: string | null | undefined): string {
  if (!value) return "永不过期";
  return formatTokenDate(value);
}
