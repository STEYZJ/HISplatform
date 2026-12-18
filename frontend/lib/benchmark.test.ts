import { describe, expect, it } from "vitest";
import {
  buildSweepPreview,
  bestCellKeys,
  benchmarkCellMap,
  benchmarkCellKey,
  benchmarkQueryFromFilters,
  expandSeeds,
  filterQueryString,
  fixedParamsForSweep,
  formatBenchmarkValue,
  metricLabel,
  parseSweepValues,
  sourceTypeLabel,
  sweepCombinationCount,
  sweepSelectableSpecs,
  sweepTokenErrors,
  sweepTotalRuns,
  EMPTY_BENCHMARK_FILTERS,
} from "./benchmark";
import type { BenchmarkCell, ParamSpec } from "@/types";

function cell(partial: Partial<BenchmarkCell> & { model_id: number; dataset_id: number }): BenchmarkCell {
  return {
    dataset_slug: `dataset-${partial.dataset_id}`,
    runs_count: 1,
    mean: 0,
    std: 0,
    min: 0,
    max: 0,
    best: 0,
    best_run_id: 1,
    mean_aa: null,
    mean_kappa: null,
    avg_duration_sec: null,
    last_run_at: null,
    ...partial,
  };
}

describe("metricLabel", () => {
  it("maps known metrics and falls back to uppercase", () => {
    expect(metricLabel("oa")).toBe("OA");
    expect(metricLabel("aa")).toBe("AA");
    expect(metricLabel("kappa")).toBe("Kappa");
    expect(metricLabel("mIoU")).toBe("MIOU");
    expect(metricLabel(undefined)).toBe("—");
  });
});

describe("formatBenchmarkValue", () => {
  it("formats mean ± std with two digits", () => {
    expect(formatBenchmarkValue(95.1234, 0.456)).toBe("95.12 ± 0.46");
    expect(formatBenchmarkValue(90, 0)).toBe("90.00 ± 0.00");
  });

  it("handles missing mean or std", () => {
    expect(formatBenchmarkValue(null, 0.5)).toBe("—");
    expect(formatBenchmarkValue(undefined)).toBe("—");
    expect(formatBenchmarkValue(Number.NaN, 1)).toBe("—");
    expect(formatBenchmarkValue(88.5, null)).toBe("88.50");
  });

  it("respects custom digit count", () => {
    expect(formatBenchmarkValue(95.1234, 0.456, 1)).toBe("95.1 ± 0.5");
  });
});

describe("sourceTypeLabel", () => {
  it("labels native and external sources", () => {
    expect(sourceTypeLabel("native")).toBe("原生");
    expect(sourceTypeLabel("external")).toBe("外部");
    expect(sourceTypeLabel("custom")).toBe("custom");
    expect(sourceTypeLabel(null)).toBe("—");
  });
});

describe("bestCellKeys", () => {
  it("marks the highest mean per dataset and ignores missing values", () => {
    const cells = [
      cell({ model_id: 1, dataset_id: 10, mean: 90 }),
      cell({ model_id: 2, dataset_id: 10, mean: 93 }),
      cell({ model_id: 1, dataset_id: 20, mean: 80 }),
      cell({ model_id: 2, dataset_id: 20, mean: null }),
      cell({ model_id: 3, dataset_id: 30, mean: null }),
    ];
    const keys = bestCellKeys(cells);
    expect(keys.has(benchmarkCellKey(2, 10))).toBe(true);
    expect(keys.has(benchmarkCellKey(1, 10))).toBe(false);
    expect(keys.has(benchmarkCellKey(1, 20))).toBe(true);
    expect(keys.has(benchmarkCellKey(3, 30))).toBe(false);
    expect(keys.size).toBe(2);
  });

  it("marks ties on the same dataset", () => {
    const keys = bestCellKeys([
      cell({ model_id: 1, dataset_id: 1, mean: 91.5 }),
      cell({ model_id: 2, dataset_id: 1, mean: 91.5 }),
      cell({ model_id: 3, dataset_id: 1, mean: 91.4 }),
    ]);
    expect(keys.has(benchmarkCellKey(1, 1))).toBe(true);
    expect(keys.has(benchmarkCellKey(2, 1))).toBe(true);
    expect(keys.has(benchmarkCellKey(3, 1))).toBe(false);
  });
});

describe("benchmark cell map", () => {
  it("indexes cells by model and dataset", () => {
    const map = benchmarkCellMap([
      cell({ model_id: 1, dataset_id: 2, mean: 80 }),
      cell({ model_id: 2, dataset_id: 2, mean: 81 }),
    ]);
    expect(map.get("1:2")?.mean).toBe(80);
    expect(map.get("2:2")?.mean).toBe(81);
    expect(map.get("9:9")).toBeUndefined();
  });
});

describe("benchmark filters and query string", () => {
  it("builds API params from defaults", () => {
    expect(benchmarkQueryFromFilters({ ...EMPTY_BENCHMARK_FILTERS })).toEqual({
      metric: "oa",
      min_runs: 1,
    });
  });

  it("normalizes min runs and trims filled filters", () => {
    const params = benchmarkQueryFromFilters({
      ...EMPTY_BENCHMARK_FILTERS,
      metric: "kappa",
      modelFamily: " CNN ",
      sourceType: "native",
      datasetSlug: "potato",
      stage: "final",
      q: " resnet ",
      minRuns: "0",
      since: "2026-01-01",
      until: "2026-12-31",
    });
    expect(params).toEqual({
      metric: "kappa",
      min_runs: 1,
      model_family: "CNN",
      source_type: "native",
      dataset_slug: "potato",
      stage: "final",
      q: "resnet",
      since: "2026-01-01",
      until: "2026-12-31",
    });
    expect(
      benchmarkQueryFromFilters({ ...EMPTY_BENCHMARK_FILTERS, minRuns: "3.9" }).min_runs,
    ).toBe(3);
    expect(
      benchmarkQueryFromFilters({ ...EMPTY_BENCHMARK_FILTERS, minRuns: "abc" }).min_runs,
    ).toBe(1);
  });

  it("serializes query strings while skipping empty values", () => {
    expect(filterQueryString({ metric: "oa", min_runs: 2, q: "", model_family: null })).toBe(
      "metric=oa&min_runs=2",
    );
    expect(filterQueryString({ format: "markdown", q: "res net" })).toBe(
      "format=markdown&q=res+net",
    );
    expect(filterQueryString({})).toBe("");
  });
});

describe("sweep helpers", () => {
  const specs: ParamSpec[] = [
    { key: "lr", label: "学习率", type: "float" },
    { key: "epochs", label: "轮数", type: "int" },
    { key: "amp", label: "AMP", type: "bool" },
    { key: "backbone", label: "骨干", type: "select", choices: ["a", "b"] },
    { key: "lr", label: "重复学习率", type: "float" },
  ];

  it("filters boolean and duplicate specs", () => {
    expect(sweepSelectableSpecs(specs).map((item) => item.key)).toEqual(["lr", "epochs", "backbone"]);
  });

  it("parses comma separated values by type", () => {
    expect(parseSweepValues("1e-3, 1e-4，5e-4", "float")).toEqual([0.001, 0.0001, 0.0005]);
    expect(parseSweepValues("10, 20,30", "int")).toEqual([10, 20, 30]);
    expect(parseSweepValues(" a , b ,, a ", "str")).toEqual(["a", "b", "a"]);
    expect(parseSweepValues("true,0,yes", "bool")).toEqual([true, false, true]);
    expect(parseSweepValues("abc,12", "int")).toEqual([12]);
  });

  it("detects invalid numeric tokens", () => {
    expect(sweepTokenErrors("10, 20.5, x", "int")).toEqual(["20.5", "x"]);
    expect(sweepTokenErrors("0.1, abc", "float")).toEqual(["abc"]);
    expect(sweepTokenErrors("anything", "str")).toEqual([]);
  });

  it("counts sweep combinations and total runs", () => {
    expect(sweepCombinationCount({})).toBe(0);
    expect(sweepCombinationCount({ lr: [1, 2, 3] })).toBe(3);
    expect(sweepCombinationCount({ lr: [1, 2], epochs: [10, 20, 30] })).toBe(6);
    expect(sweepCombinationCount({ lr: [1, 2], epochs: [] })).toBe(0);
    expect(sweepTotalRuns(6, 3)).toBe(18);
    expect(sweepTotalRuns(0, 3)).toBe(0);
    expect(sweepTotalRuns(Number.NaN, 3)).toBe(0);
  });

  it("expands seeds using the backend convention", () => {
    expect(expandSeeds("42", "3")).toEqual([42, 43, 44]);
    expect(expandSeeds(7, 1)).toEqual([7]);
    expect(expandSeeds("bad", "0")).toEqual([42]);
    expect(expandSeeds(10, 50)).toHaveLength(32);
    expect(expandSeeds(10, 50)[31]).toBe(41);
  });

  it("removes sweep keys from fixed params", () => {
    expect(fixedParamsForSweep({ lr: 0.1, epochs: 10, patch_size: 13 }, ["lr", "epochs"])).toEqual({
      patch_size: 13,
    });
  });

  it("builds a valid sweep preview", () => {
    const preview = buildSweepPreview(
      [
        { key: "lr", values: "0.01, 0.001" },
        { key: "epochs", values: "10, 20" },
      ],
      specs,
      2,
    );
    expect(preview.errors).toEqual([]);
    expect(preview.sweep).toEqual({ lr: [0.01, 0.001], epochs: [10, 20] });
    expect(preview.combos).toBe(4);
    expect(preview.total).toBe(8);
  });

  it("reports preview validation problems", () => {
    const empty = buildSweepPreview([{ key: "lr", values: " , " }], specs, 1);
    expect(empty.errors).toEqual(["参数 lr 至少需要一个值"]);
    expect(empty.combos).toBe(0);

    const invalid = buildSweepPreview([{ key: "epochs", values: "10, x" }], specs, 1);
    expect(invalid.errors).toEqual(["参数 epochs 含无效值：x"]);

    const duplicate = buildSweepPreview(
      [
        { key: "lr", values: "1" },
        { key: "lr", values: "2" },
      ],
      specs,
      1,
    );
    expect(duplicate.errors).toEqual(["参数 lr 重复"]);

    const boolKey = buildSweepPreview([{ key: "amp", values: "true,false" }], specs, 1);
    expect(boolKey.errors).toEqual(["参数 amp 为布尔类型，不支持 Sweep"]);

    const missingKey = buildSweepPreview([{ key: "", values: "1" }], specs, 1);
    expect(missingKey.errors).toEqual(["第 1 个 Sweep 参数未选择"]);

    const unknownKey = buildSweepPreview([{ key: "unknown", values: "1" }], specs, 1);
    expect(unknownKey.errors).toEqual(["参数 unknown 不受当前模型支持"]);
  });

  it("enforces combo and total run limits", () => {
    const combos = Array.from({ length: 201 }, (_, index) => index).join(",");
    const tooManyCombos = buildSweepPreview([{ key: "epochs", values: combos }], specs, 1);
    expect(tooManyCombos.combos).toBe(201);
    expect(tooManyCombos.errors).toContain("组合数 201 超过上限 200");

    const totalRows = Array.from({ length: 10 }, (_, index) => index + 1).join(",");
    const tooManyRuns = buildSweepPreview([{ key: "epochs", values: totalRows }], specs, 41);
    expect(tooManyRuns.total).toBe(410);
    expect(tooManyRuns.errors).toEqual(["总实验数 410 超过上限 400"]);
  });
});
