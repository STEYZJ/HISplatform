import { useRef, useState, type MouseEvent } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  RiErrorWarningLine,
  RiLineChartLine,
  RiSearchLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { SectionHeader, Surface } from "@/src/components/ui";
import {
  clampPixelCoordinate,
  datasetDimensions,
  formatSpectrumValue,
  mapClickToPixel,
  pixelMarkerPercent,
  spectrumClassLabel,
  type Point,
  type Size,
} from "@/lib/visualization";
import type { DatasetVersion, PixelSpectrum } from "@/types";

export function SpectralCurvePanel({ version }: { version: DatasetVersion }) {
  const [xInput, setXInput] = useState("");
  const [yInput, setYInput] = useState("");
  const [selected, setSelected] = useState<Point | null>(null);
  const [naturalSize, setNaturalSize] = useState<Size | null>(null);
  const [spectrum, setSpectrum] = useState<PixelSpectrum | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const dims = datasetDimensions(version.shape);
  const markerDims =
    dims ??
    (naturalSize && naturalSize.width > 0 && naturalSize.height > 0 ? naturalSize : null);
  const marker = selected ? pixelMarkerPercent(selected, markerDims) : null;
  const markerVisible = Boolean(marker && selected);

  const fetchSpectrum = async (point: Point) => {
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    setLoading(true);
    setError(null);
    try {
      const data = await api.datasetVersionPixelSpectrum(version.id, point.x, point.y);
      if (seq !== requestSeq.current) return;
      setSpectrum(data);
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setSpectrum(null);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  };

  const handleImageClick = (event: MouseEvent<HTMLImageElement>) => {
    const img = event.currentTarget;
    const rect = img.getBoundingClientRect();
    const point = mapClickToPixel({
      clientX: event.clientX,
      clientY: event.clientY,
      rect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
      naturalWidth: img.naturalWidth,
      naturalHeight: img.naturalHeight,
      shape: version.shape,
    });
    if (!point) return;
    setXInput(String(point.x));
    setYInput(String(point.y));
    setSelected(point);
    void fetchSpectrum(point);
  };

  const submitCoordinates = () => {
    const rawX = xInput.trim();
    const rawY = yInput.trim();
    if (!/^\d+$/.test(rawX) || !/^\d+$/.test(rawY)) {
      toast.error("请输入非负整数坐标");
      return;
    }
    const parsedX = Number(rawX);
    const parsedY = Number(rawY);
    const point: Point = {
      x: dims ? clampPixelCoordinate(parsedX, dims.width) : Math.max(0, Math.floor(parsedX) || 0),
      y: dims ? clampPixelCoordinate(parsedY, dims.height) : Math.max(0, Math.floor(parsedY) || 0),
    };
    setXInput(String(point.x));
    setYInput(String(point.y));
    setSelected(point);
    void fetchSpectrum(point);
  };

  const chartData = spectrum
    ? spectrum.values.map((value, index) => ({
        band: index + 1,
        value: typeof value === "number" && Number.isFinite(value) ? value : null,
      }))
    : [];
  const hasValues = chartData.some((item) => item.value !== null);

  return (
    <Surface>
      <SectionHeader
        title={
          <span className="inline-flex items-center gap-2">
            <RiLineChartLine className="size-5 text-accent-400" aria-hidden />
            光谱曲线
          </span>
        }
        subtitle="点击假彩色预览图选取像素，或输入坐标查询像素光谱曲线。"
      />
      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        <div className="flex flex-col gap-3">
          <div className="relative overflow-hidden rounded-xl bg-background-primary-default">
            {version.preview_rgb_url ? (
              <>
                <img
                  src={version.preview_rgb_url}
                  alt="假彩色预览（点击选取像素）"
                  className="block h-auto w-full cursor-crosshair select-none"
                  draggable={false}
                  onClick={handleImageClick}
                  onLoad={(event) =>
                    setNaturalSize({
                      width: event.currentTarget.naturalWidth,
                      height: event.currentTarget.naturalHeight,
                    })
                  }
                />
                {markerVisible && marker && (
                  <span
                    aria-hidden
                    className="pointer-events-none absolute size-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-background-primary-default bg-accent-500 shadow-md"
                    style={{ left: `${marker.x}%`, top: `${marker.y}%` }}
                  />
                )}
              </>
            ) : (
              <div className="flex min-h-[200px] items-center justify-center px-4 py-8 text-center text-body-regular text-text-tertiary">
                该版本暂无可视化预览图，仍可输入坐标查询像素光谱。
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <Input
              label="X 坐标（列）"
              className="w-28"
              inputMode="numeric"
              placeholder="0"
              value={xInput}
              onChange={(value) => setXInput(value.replace(/\D/g, "").slice(0, 7))}
            />
            <Input
              label="Y 坐标（行）"
              className="w-28"
              inputMode="numeric"
              placeholder="0"
              value={yInput}
              onChange={(value) => setYInput(value.replace(/\D/g, "").slice(0, 7))}
            />
            <Button
              leadingIcon={RiSearchLine}
              onClick={submitCoordinates}
              disabled={loading}
            >
              {loading ? "查询中…" : "查询"}
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-2-regular text-text-tertiary">
            <span>坐标系：x 为列，y 为行，均从 0 开始。</span>
            {dims ? (
              <span>
                图像尺寸：{dims.height} × {dims.width}
              </span>
            ) : (
              <span>缺少空间尺寸，将按预览图原始像素坐标查询。</span>
            )}
          </div>
        </div>

        <div className="flex min-h-[280px] flex-col gap-3 rounded-xl bg-background-primary-default p-3">
          {loading ? (
            <div className="flex flex-1 items-center justify-center text-body-regular text-text-tertiary">
              正在读取像素光谱…
            </div>
          ) : error ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded-xl bg-status-rose-background px-4 py-6 text-center text-status-rose-text">
              <RiErrorWarningLine className="size-5" aria-hidden />
              <div className="text-body-medium">光谱查询失败</div>
              <p className="break-all text-caption-1-medium">{error}</p>
            </div>
          ) : spectrum ? (
            <>
              <div className="flex flex-wrap items-center gap-2 text-caption-1-medium text-text-tertiary">
                <span className="font-mono text-text-secondary">
                  ({spectrum.x}, {spectrum.y})
                </span>
                <Chip
                  variant="bold"
                  color={spectrum.class_id && spectrum.class_id > 0 ? "cyan" : "neutral"}
                >
                  {spectrumClassLabel(spectrum.class_id, version.class_names)}
                </Chip>
                <span>
                  类别 ID：{spectrum.class_id && spectrum.class_id > 0 ? spectrum.class_id : "—"}
                </span>
                <span>波段：{spectrum.bands}</span>
              </div>
              {spectrum.truncated && (
                <div className="rounded-lg bg-status-yellow-background px-3 py-2 text-caption-1-medium text-status-yellow-text">
                  波段数量较多，已截断显示前 {spectrum.values.length} 个波段。
                </div>
              )}
              {hasValues ? (
                <div className="min-h-[220px] flex-1">
                  <ResponsiveContainer width="100%" height={240}>
                    <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                      <CartesianGrid
                        stroke="var(--color-border-secondary)"
                        strokeDasharray="3 3"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="band"
                        tickLine={false}
                        axisLine={false}
                        minTickGap={24}
                        tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }}
                      />
                      <YAxis
                        tickLine={false}
                        axisLine={false}
                        width={56}
                        tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }}
                        tickFormatter={(value) => formatSpectrumValue(Number(value), 2)}
                      />
                      <Tooltip
                        contentStyle={{
                          background: "var(--color-background-primary-default)",
                          border: "1px solid var(--color-border-secondary)",
                          borderRadius: 12,
                          color: "var(--color-text-primary)",
                        }}
                        labelFormatter={(label) => `波段 ${label}`}
                        formatter={(value: any) => [
                          formatSpectrumValue(
                            typeof value === "number" ? value : value == null ? null : Number(value),
                          ),
                          "光谱值",
                        ]}
                      />
                      <Line
                        type="monotone"
                        dataKey="value"
                        name="光谱值"
                        stroke="var(--color-chart-2)"
                        strokeWidth={2}
                        dot={false}
                        connectNulls
                        isAnimationActive={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <div className="flex flex-1 items-center justify-center text-body-regular text-text-tertiary">
                  该像素没有有效光谱值。
                </div>
              )}
            </>
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 px-4 text-center">
              <RiLineChartLine className="size-6 text-foreground-icon-tertiary" aria-hidden />
              <div className="text-body-medium text-text-primary">点击预览图选择像素</div>
              <p className="text-caption-1-medium text-text-tertiary">
                也可以输入 x / y 坐标后点击“查询”。
              </p>
            </div>
          )}
        </div>
      </div>
    </Surface>
  );
}
