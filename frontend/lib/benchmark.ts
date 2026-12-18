import type {
  BenchmarkCell,
  BenchmarkMetric,
  BenchmarkQueryParams,
  ParamSpec,
  SweepValue,
} from "@/types";

export interface BenchmarkFilterState {
  metric: BenchmarkMetric;
  modelFamily: string;
  sourceType: string;
  datasetSlug: string;
  stage: string;
  q: string;
  minRuns: string;
  since: string;
  until: string;
}

export const EMPTY_BENCHMARK_FILTERS: BenchmarkFilterState = {
  metric: "oa",
  modelFamily: "",
  sourceType: "",
  datasetSlug: "",
  stage: "",
  q: "",
  minRuns: "1",
  since: "",
  until: "",
};

export function metricLabel(metric: string | null | undefined): string {
  switch (String(metric ?? "").toLowerCase()) {
    case "oa":
      return "OA";
    case "aa":
      return "AA";
    case "kappa":
      return "Kappa";
    default:
      return metric ? String(metric).toUpperCase() : "—";
  }
}

export function formatBenchmarkValue(
  mean: number | null | undefined,
  std?: number | null,
  digits = 2,
): string {
  if (mean === null || mean === undefined || !Number.isFinite(Number(mean))) return "—";
  const base = Number(mean).toFixed(digits);
  if (std === null || std === undefined || !Number.isFinite(Number(std))) return base;
  return `${base} ± ${Number(std).toFixed(digits)}`;
}

export function sourceTypeLabel(sourceType: string | null | undefined): string {
  if (sourceType === "native") return "原生";
  if (sourceType === "external") return "外部";
  return sourceType || "—";
}

export function benchmarkCellKey(modelId: number, datasetId: number): string {
  return `${modelId}:${datasetId}`;
}

export function benchmarkCellMap(cells: readonly BenchmarkCell[]): Map<string, BenchmarkCell> {
  const map = new Map<string, BenchmarkCell>();
  cells.forEach((cell) => {
    map.set(benchmarkCellKey(cell.model_id, cell.dataset_id), cell);
  });
  return map;
}

/**
 * Returns the keys (`model_id:dataset_id`) of the best mean cell for each
 * dataset. Ties are all marked; cells without a numeric mean are ignored.
 */
export function bestCellKeys(cells: readonly BenchmarkCell[]): Set<string> {
  const bestByDataset = new Map<number, { value: number; keys: string[] }>();
  cells.forEach((cell) => {
    if (cell.mean === null || cell.mean === undefined) return;
    const value = Number(cell.mean);
    if (!Number.isFinite(value)) return;
    const key = benchmarkCellKey(cell.model_id, cell.dataset_id);
    const current = bestByDataset.get(cell.dataset_id);
    if (!current || value > current.value + 1e-12) {
      bestByDataset.set(cell.dataset_id, { value, keys: [key] });
    } else if (Math.abs(value - current.value) <= 1e-12) {
      current.keys.push(key);
    }
  });
  const keys = new Set<string>();
  bestByDataset.forEach((entry) => entry.keys.forEach((key) => keys.add(key)));
  return keys;
}

export function benchmarkQueryFromFilters(filters: BenchmarkFilterState): BenchmarkQueryParams {
  const rawMinRuns = Number(filters.minRuns);
  const minRuns = Number.isFinite(rawMinRuns) && rawMinRuns >= 1 ? Math.trunc(rawMinRuns) : 1;
  const params: BenchmarkQueryParams = {
    metric: filters.metric || "oa",
    min_runs: minRuns,
  };
  if (filters.modelFamily.trim()) params.model_family = filters.modelFamily.trim();
  if (filters.sourceType.trim()) params.source_type = filters.sourceType.trim();
  if (filters.datasetSlug.trim()) params.dataset_slug = filters.datasetSlug.trim();
  if (filters.stage.trim()) params.stage = filters.stage.trim();
  if (filters.q.trim()) params.q = filters.q.trim();
  if (filters.since.trim()) params.since = filters.since.trim();
  if (filters.until.trim()) params.until = filters.until.trim();
  return params;
}

export function filterQueryString(params: BenchmarkQueryParams): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === "") return;
    search.set(key, String(value));
  });
  return search.toString();
}

export interface SweepRowState {
  key: string;
  values: string;
}

export interface SweepPreview {
  combos: number;
  total: number;
  errors: string[];
  sweep: Record<string, SweepValue[]>;
}

/** Parameter specs that can be swept (boolean flags are excluded). */
export function sweepSelectableSpecs(schema: readonly ParamSpec[]): ParamSpec[] {
  const seen = new Set<string>();
  const specs: ParamSpec[] = [];
  schema.forEach((item) => {
    if (!item.key || seen.has(item.key)) return;
    if (item.type === "bool" || item.type === "boolean") return;
    seen.add(item.key);
    specs.push(item);
  });
  return specs;
}

export function splitSweepTokens(raw: string): string[] {
  return raw
    .split(/[,，\n]/)
    .map((token) => token.trim())
    .filter(Boolean);
}

export function parseSweepValues(raw: string, type = "str"): SweepValue[] {
  const tokens = splitSweepTokens(raw);
  if (type === "int" || type === "float") {
    return tokens
      .map((token) => Number(token))
      .filter((value) => Number.isFinite(value));
  }
  if (type === "bool" || type === "boolean") {
    return tokens.map((token) => ["true", "1", "yes", "on"].includes(token.toLowerCase()));
  }
  return tokens;
}

export function sweepTokenErrors(raw: string, type = "str"): string[] {
  const tokens = splitSweepTokens(raw);
  if (type === "int") {
    return tokens.filter((token) => !/^[+-]?\d+$/.test(token) || !Number.isSafeInteger(Number(token)));
  }
  if (type === "float") {
    return tokens.filter((token) => !Number.isFinite(Number(token)));
  }
  return [];
}

/** Cartesian product size of sweep values; 0 when empty or any list is empty. */
export function sweepCombinationCount(sweep: Record<string, ReadonlyArray<unknown>>): number {
  const entries = Object.entries(sweep);
  if (!entries.length) return 0;
  return entries.reduce((total, [, values]) => total * values.length, 1);
}

export function sweepTotalRuns(combos: number, seedCount: number): number {
  if (!Number.isFinite(combos) || !Number.isFinite(seedCount)) return 0;
  if (combos <= 0 || seedCount <= 0) return 0;
  return combos * seedCount;
}

/** Mirrors the backend `seed + i for i in range(repeats)` convention. */
export function expandSeeds(seed: string | number, repeats: string | number, maxRepeats = 32): number[] {
  const parsedSeed = Number(seed);
  const base = Number.isFinite(parsedSeed) ? Math.trunc(parsedSeed) : 42;
  const parsedRepeats = Number(repeats);
  const count = Number.isFinite(parsedRepeats)
    ? Math.min(maxRepeats, Math.max(1, Math.trunc(parsedRepeats)))
    : 1;
  return Array.from({ length: count }, (_, index) => base + index);
}

/** Remove swept keys from fixed params before submitting a sweep. */
export function fixedParamsForSweep(
  values: Record<string, unknown>,
  sweepKeys: Iterable<string>,
): Record<string, unknown> {
  const excluded = new Set(sweepKeys);
  const fixed: Record<string, unknown> = {};
  Object.entries(values).forEach(([key, value]) => {
    if (!excluded.has(key)) fixed[key] = value;
  });
  return fixed;
}

export const SWEEP_MAX_COMBOS = 200;
export const SWEEP_MAX_TOTAL_RUNS = 400;

export function buildSweepPreview(
  rows: readonly SweepRowState[],
  specs: readonly Pick<ParamSpec, "key" | "type">[],
  seedCount: number,
): SweepPreview {
  const specByKey = new Map(specs.map((item) => [item.key, item]));
  const errors: string[] = [];
  const sweep: Record<string, SweepValue[]> = {};
  const seen = new Set<string>();

  rows.forEach((row, index) => {
    const key = row.key.trim();
    if (!key) {
      errors.push(`第 ${index + 1} 个 Sweep 参数未选择`);
      return;
    }
    if (seen.has(key)) {
      errors.push(`参数 ${key} 重复`);
      return;
    }
    seen.add(key);
    const spec = specByKey.get(key);
    if (!spec) {
      errors.push(`参数 ${key} 不受当前模型支持`);
      return;
    }
    const type = spec.type || "str";
    if (type === "bool" || type === "boolean") {
      errors.push(`参数 ${key} 为布尔类型，不支持 Sweep`);
      return;
    }
    const tokens = splitSweepTokens(row.values);
    if (!tokens.length) {
      errors.push(`参数 ${key} 至少需要一个值`);
      return;
    }
    const invalid = sweepTokenErrors(row.values, type);
    if (invalid.length) {
      errors.push(`参数 ${key} 含无效值：${invalid.join("、")}`);
      return;
    }
    const parsed = parseSweepValues(row.values, type);
    if (!parsed.length) {
      errors.push(`参数 ${key} 至少需要一个值`);
      return;
    }
    sweep[key] = parsed;
  });

  const combos = sweepCombinationCount(sweep);
  const total = sweepTotalRuns(combos, seedCount);
  if (rows.length && combos > SWEEP_MAX_COMBOS) {
    errors.push(`组合数 ${combos} 超过上限 ${SWEEP_MAX_COMBOS}`);
  }
  if (rows.length && total > SWEEP_MAX_TOTAL_RUNS) {
    errors.push(`总实验数 ${total} 超过上限 ${SWEEP_MAX_TOTAL_RUNS}`);
  }
  return { combos, total, errors, sweep };
}
