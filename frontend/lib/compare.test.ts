import { describe, expect, it } from "vitest";
import {
  COMPARE_MAX_RUNS,
  buildCompareSearchParams,
  compareSearchKey,
  compareSelectionError,
  hasCompareSelection,
  parseCompareSelection,
  parseIdValues,
  selectionFromSearchParams,
} from "./compare";

describe("parseIdValues", () => {
  it("parses comma and whitespace separated positive ids", () => {
    expect(parseIdValues(["1,2, 3", "4"])).toEqual([1, 2, 3, 4]);
    expect(parseIdValues([" 7 ", null, undefined, ""])).toEqual([7]);
  });

  it("drops invalid, zero, negative, duplicate and unsafe ids", () => {
    expect(parseIdValues(["0,-1,abc,2,2,1.5,99999999999999999999,3"])).toEqual([2, 3]);
  });
});

describe("compare selection helpers", () => {
  it("parses runs and groups from search params", () => {
    const params = new URLSearchParams("runs=1,2&runs=2,3&groups=5");
    expect(selectionFromSearchParams(params)).toEqual({ runIds: [1, 2, 3], groupIds: [5] });
  });

  it("returns empty selection for missing params", () => {
    expect(selectionFromSearchParams(new URLSearchParams())).toEqual({ runIds: [], groupIds: [] });
    expect(parseCompareSelection([], [])).toEqual({ runIds: [], groupIds: [] });
  });

  it("builds search params and keys with both kinds of ids", () => {
    expect(buildCompareSearchParams({ runIds: [1, 2], groupIds: [4] }).toString()).toBe("runs=1%2C2&groups=4");
    expect(buildCompareSearchParams({ runIds: [], groupIds: [] }).toString()).toBe("");
    expect(compareSearchKey({ runIds: [1, 2], groupIds: [4] })).toBe("1,2|4");
  });

  it("enables preview with two runs or one group", () => {
    expect(hasCompareSelection({ runIds: [1], groupIds: [] })).toBe(false);
    expect(hasCompareSelection({ runIds: [1, 2], groupIds: [] })).toBe(true);
    expect(hasCompareSelection({ runIds: [], groupIds: [8] })).toBe(true);
  });

  it("validates maximum runs and minimum selection", () => {
    expect(compareSelectionError({ runIds: [1], groupIds: [] })).toContain("至少选择");
    expect(compareSelectionError({ runIds: Array.from({ length: COMPARE_MAX_RUNS }, (_, index) => index + 1), groupIds: [] })).toBeNull();
    expect(compareSelectionError({ runIds: Array.from({ length: COMPARE_MAX_RUNS + 1 }, (_, index) => index + 1), groupIds: [] })).toContain("最多选择");
  });
});
