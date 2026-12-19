export const COMPARE_MAX_RUNS = 8;

export interface CompareSelection {
  runIds: number[];
  groupIds: number[];
}

export interface SearchParamsReader {
  getAll(name: string): string[];
}

export function parseIdValues(values: readonly (string | null | undefined)[]): number[] {
  const ids: number[] = [];
  const seen = new Set<number>();
  for (const value of values) {
    if (!value) continue;
    for (const token of value.split(/[,\s]+/)) {
      if (!/^\d+$/.test(token)) continue;
      const id = Number(token);
      if (!Number.isSafeInteger(id) || id <= 0 || seen.has(id)) continue;
      seen.add(id);
      ids.push(id);
    }
  }
  return ids;
}

export function parseCompareSelection(
  runsValues: readonly (string | null | undefined)[],
  groupsValues: readonly (string | null | undefined)[],
): CompareSelection {
  return {
    runIds: parseIdValues(runsValues),
    groupIds: parseIdValues(groupsValues),
  };
}

export function selectionFromSearchParams(params: SearchParamsReader): CompareSelection {
  return parseCompareSelection(params.getAll("runs"), params.getAll("groups"));
}

export function buildCompareSearchParams(selection: CompareSelection): URLSearchParams {
  const params = new URLSearchParams();
  if (selection.runIds.length) params.set("runs", selection.runIds.join(","));
  if (selection.groupIds.length) params.set("groups", selection.groupIds.join(","));
  return params;
}

export function compareSearchKey(selection: CompareSelection): string {
  return `${selection.runIds.join(",")}|${selection.groupIds.join(",")}`;
}

export function hasCompareSelection(selection: CompareSelection): boolean {
  return selection.runIds.length >= 2 || selection.groupIds.length >= 1;
}

export function compareSelectionError(selection: CompareSelection): string | null {
  if (selection.runIds.length > COMPARE_MAX_RUNS) {
    return `最多选择 ${COMPARE_MAX_RUNS} 个实验`;
  }
  if (!hasCompareSelection(selection)) {
    return "至少选择 2 个实验或 1 个实验组";
  }
  return null;
}
