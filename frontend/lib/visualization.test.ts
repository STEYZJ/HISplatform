import { describe, expect, it } from "vitest";
import {
  clampPanOffset,
  clampPixelCoordinate,
  clampZoom,
  datasetDimensions,
  formatSpectrumValue,
  formatTokenDate,
  formatTokenExpiry,
  mapClickToPixel,
  pixelMarkerPercent,
  spectrumClassLabel,
  tokenStatus,
  ZOOM_MAX,
  ZOOM_MIN,
} from "./visualization";

describe("datasetDimensions", () => {
  it("reads [height, width] from shape", () => {
    expect(datasetDimensions([64, 128])).toEqual({ width: 128, height: 64 });
    expect(datasetDimensions([10.9, 20.2])).toEqual({ width: 20, height: 10 });
  });

  it("returns null for missing or invalid shapes", () => {
    expect(datasetDimensions(null)).toBeNull();
    expect(datasetDimensions(undefined)).toBeNull();
    expect(datasetDimensions([])).toBeNull();
    expect(datasetDimensions([64])).toBeNull();
    expect(datasetDimensions([0, 64])).toBeNull();
    expect(datasetDimensions([64, -1])).toBeNull();
    expect(datasetDimensions([64, Number.NaN])).toBeNull();
  });
});

describe("clampPixelCoordinate", () => {
  it("clamps coordinates into the valid pixel range", () => {
    expect(clampPixelCoordinate(-5, 10)).toBe(0);
    expect(clampPixelCoordinate(0, 10)).toBe(0);
    expect(clampPixelCoordinate(9, 10)).toBe(9);
    expect(clampPixelCoordinate(10, 10)).toBe(9);
    expect(clampPixelCoordinate(999, 10)).toBe(9);
    expect(clampPixelCoordinate(4.8, 10)).toBe(4);
  });

  it("handles non-finite and empty dimensions safely", () => {
    expect(clampPixelCoordinate(Number.NaN, 10)).toBe(0);
    expect(clampPixelCoordinate(5, 0)).toBe(0);
    expect(clampPixelCoordinate(5, -3)).toBe(0);
    expect(clampPixelCoordinate(5, Number.NaN)).toBe(0);
  });
});

describe("mapClickToPixel", () => {
  const rect = { left: 100, top: 50, width: 400, height: 200 };

  it("maps a click proportionally onto the dataset shape", () => {
    expect(
      mapClickToPixel({
        clientX: 300,
        clientY: 150,
        rect,
        naturalWidth: 800,
        naturalHeight: 400,
        shape: [100, 200],
      }),
    ).toEqual({ x: 100, y: 50 });
  });

  it("clamps clicks outside the image to dataset edges", () => {
    expect(
      mapClickToPixel({
        clientX: 0,
        clientY: 0,
        rect,
        naturalWidth: 800,
        naturalHeight: 400,
        shape: [100, 200],
      }),
    ).toEqual({ x: 0, y: 0 });
    expect(
      mapClickToPixel({
        clientX: 9999,
        clientY: 9999,
        rect,
        naturalWidth: 800,
        naturalHeight: 400,
        shape: [100, 200],
      }),
    ).toEqual({ x: 199, y: 99 });
  });

  it("falls back to natural dimensions when shape is unavailable", () => {
    expect(
      mapClickToPixel({
        clientX: 200,
        clientY: 100,
        rect,
        naturalWidth: 800,
        naturalHeight: 400,
        shape: undefined,
      }),
    ).toEqual({ x: 200, y: 100 });
  });

  it("falls back to rect size when natural dimensions are missing", () => {
    expect(
      mapClickToPixel({
        clientX: 300,
        clientY: 150,
        rect,
        naturalWidth: 0,
        naturalHeight: 0,
        shape: null,
      }),
    ).toEqual({ x: 200, y: 100 });
  });

  it("returns null for invalid rect or click coordinates", () => {
    expect(
      mapClickToPixel({
        clientX: 10,
        clientY: 10,
        rect: { left: 0, top: 0, width: 0, height: 10 },
        naturalWidth: 10,
        naturalHeight: 10,
      }),
    ).toBeNull();
    expect(
      mapClickToPixel({
        clientX: Number.NaN,
        clientY: 10,
        rect,
        naturalWidth: 10,
        naturalHeight: 10,
      }),
    ).toBeNull();
  });
});

describe("pixelMarkerPercent", () => {
  it("centers the marker on the selected pixel", () => {
    expect(pixelMarkerPercent({ x: 0, y: 0 }, { width: 10, height: 20 })).toEqual({
      x: 5,
      y: 2.5,
    });
    expect(pixelMarkerPercent({ x: 9, y: 19 }, { width: 10, height: 20 })).toEqual({
      x: 95,
      y: 97.5,
    });
  });

  it("clamps out-of-range pixels and ignores missing inputs", () => {
    expect(pixelMarkerPercent({ x: 99, y: -2 }, { width: 10, height: 20 })).toEqual({
      x: 95,
      y: 2.5,
    });
    expect(pixelMarkerPercent(null, { width: 10, height: 20 })).toBeNull();
    expect(pixelMarkerPercent({ x: 1, y: 1 }, null)).toBeNull();
    expect(pixelMarkerPercent({ x: 1, y: 1 }, { width: 0, height: 0 })).toBeNull();
  });
});

describe("clampZoom", () => {
  it("clamps default zoom between 100% and 400%", () => {
    expect(clampZoom(0.2)).toBe(ZOOM_MIN);
    expect(clampZoom(1)).toBe(1);
    expect(clampZoom(2.5)).toBe(2.5);
    expect(clampZoom(9)).toBe(ZOOM_MAX);
    expect(clampZoom(Number.NaN)).toBe(ZOOM_MIN);
  });

  it("supports custom bounds regardless of order", () => {
    expect(clampZoom(5, 2, 4)).toBe(4);
    expect(clampZoom(0, 4, 2)).toBe(2);
    expect(clampZoom(3, Number.NaN, 5)).toBe(3);
  });
});

describe("clampPanOffset", () => {
  it("forces offset to zero at 100% zoom", () => {
    expect(clampPanOffset({ x: 40, y: -30 }, { width: 400, height: 300 }, 1)).toEqual({
      x: 0,
      y: 0,
    });
  });

  it("limits panning to half the viewport per zoom step", () => {
    expect(clampPanOffset({ x: 500, y: -500 }, { width: 400, height: 300 }, 2)).toEqual({
      x: 200,
      y: -150,
    });
    expect(clampPanOffset({ x: 50, y: -20 }, { width: 400, height: 300 }, 2)).toEqual({
      x: 50,
      y: -20,
    });
  });

  it("tolerates invalid inputs", () => {
    expect(
      clampPanOffset({ x: Number.NaN, y: 10 }, { width: 400, height: 300 }, 2),
    ).toEqual({ x: 0, y: 10 });
    expect(
      clampPanOffset({ x: 99, y: 99 }, { width: Number.NaN, height: 0 }, 3),
    ).toEqual({ x: 0, y: 0 });
  });
});

describe("formatSpectrumValue", () => {
  it("formats finite numbers with fixed digits", () => {
    expect(formatSpectrumValue(0.12345)).toBe("0.1235");
    expect(formatSpectrumValue(12.3, 2)).toBe("12.30");
    expect(formatSpectrumValue(-0.00001, 4)).toBe("0.0000");
    expect(formatSpectrumValue(1, 0)).toBe("1");
  });

  it("returns an em dash for missing or non-finite values", () => {
    expect(formatSpectrumValue(null)).toBe("—");
    expect(formatSpectrumValue(undefined)).toBe("—");
    expect(formatSpectrumValue(Number.NaN)).toBe("—");
    expect(formatSpectrumValue(Number.POSITIVE_INFINITY)).toBe("—");
  });
});

describe("spectrumClassLabel", () => {
  it("resolves class names and treats zero/negative as background", () => {
    const names = ["玉米", "大豆", "小麦"];
    expect(spectrumClassLabel(1, names)).toBe("玉米");
    expect(spectrumClassLabel(3, names)).toBe("小麦");
    expect(spectrumClassLabel(0, names)).toBe("背景/未标注");
    expect(spectrumClassLabel(-1, names)).toBe("背景/未标注");
    expect(spectrumClassLabel(null, names)).toBe("背景/未标注");
    expect(spectrumClassLabel(undefined, names)).toBe("背景/未标注");
  });

  it("falls back to a numbered class label when the name is missing", () => {
    expect(spectrumClassLabel(4, ["玉米"])).toBe("类别 4");
    expect(spectrumClassLabel(2, null)).toBe("类别 2");
  });
});

describe("tokenStatus", () => {
  const now = new Date("2026-06-01T00:00:00Z");

  it("reports active tokens", () => {
    expect(tokenStatus({ revoked_at: null, expires_at: null }, now)).toBe("active");
    expect(
      tokenStatus({ revoked_at: null, expires_at: "2026-07-01T00:00:00Z" }, now),
    ).toBe("active");
  });

  it("reports revoked tokens even if they are also expired", () => {
    expect(
      tokenStatus(
        { revoked_at: "2026-05-01T00:00:00Z", expires_at: "2026-05-02T00:00:00Z" },
        now,
      ),
    ).toBe("revoked");
  });

  it("reports expired tokens at or after expiry", () => {
    expect(
      tokenStatus({ revoked_at: null, expires_at: "2026-06-01T00:00:00Z" }, now),
    ).toBe("expired");
    expect(
      tokenStatus({ revoked_at: null, expires_at: "2026-05-31T23:59:59Z" }, now),
    ).toBe("expired");
  });

  it("ignores invalid expiry values and accepts string/number clocks", () => {
    expect(
      tokenStatus({ revoked_at: null, expires_at: "not-a-date" }, now),
    ).toBe("active");
    expect(
      tokenStatus(
        { revoked_at: null, expires_at: "2026-06-02T00:00:00Z" },
        "2026-06-01T00:00:00Z",
      ),
    ).toBe("active");
    expect(
      tokenStatus(
        { revoked_at: null, expires_at: "2026-06-01T00:00:00Z" },
        now.getTime(),
      ),
    ).toBe("expired");
  });
});

describe("formatTokenDate / formatTokenExpiry", () => {
  it("handles empty and invalid dates", () => {
    expect(formatTokenDate(null)).toBe("—");
    expect(formatTokenDate("")).toBe("—");
    expect(formatTokenDate("not-a-date")).toBe("not-a-date");
    expect(formatTokenDate(null, "从未使用")).toBe("从未使用");
    expect(formatTokenExpiry(null)).toBe("永不过期");
    expect(formatTokenExpiry(undefined)).toBe("永不过期");
  });

  it("formats valid dates with year and time", () => {
    const formatted = formatTokenDate("2026-06-01T08:30:00Z");
    expect(formatted).not.toBe("—");
    expect(formatted).toMatch(/2026/);
    expect(formatTokenExpiry("2026-06-01T08:30:00Z")).toBe(formatted);
  });
});
