import { describe, expect, it } from "vitest";
import {
  MAX_REPEATS,
  paramValueToDraft,
  parseNumericDraft,
  validateFixedCountInputs,
  validateRatioInputs,
  validateSeedRepeats,
} from "./params";

describe("paramValueToDraft", () => {
  it("formats numbers and handles missing values", () => {
    expect(paramValueToDraft(0.0005)).toBe("0.0005");
    expect(paramValueToDraft(-3)).toBe("-3");
    expect(paramValueToDraft(undefined)).toBe("");
    expect(paramValueToDraft(null)).toBe("");
  });
});

describe("parseNumericDraft", () => {
  it("accepts decimals, negatives and scientific notation for floats", () => {
    expect(parseNumericDraft("0.0005", { type: "float" })).toMatchObject({ valid: true, value: 0.0005 });
    expect(parseNumericDraft("-12.5", { type: "float" })).toMatchObject({ valid: true, value: -12.5 });
    expect(parseNumericDraft("1e-4", { type: "float" })).toMatchObject({ valid: true, value: 0.0001 });
    expect(parseNumericDraft("0.", { type: "float" })).toMatchObject({ valid: true, value: 0 });
  });

  it("treats empty and incomplete input as pending without an error", () => {
    for (const raw of ["", " ", "-", "+", ".", "-."]) {
      expect(parseNumericDraft(raw, { type: "float" })).toEqual({
        valid: false,
        value: null,
        error: null,
        empty: true,
      });
    }
  });

  it("rejects decimals for int and enforces range and step", () => {
    expect(parseNumericDraft("3.5", { type: "int" })).toMatchObject({ valid: false, error: "请输入整数" });
    expect(parseNumericDraft("abc")).toMatchObject({ valid: false, error: "请输入数字" });
    expect(parseNumericDraft("2", { type: "int", min: 3 })).toMatchObject({ valid: false, error: "不能小于 3" });
    expect(parseNumericDraft("9", { type: "int", max: 8 })).toMatchObject({ valid: false, error: "不能大于 8" });
    expect(parseNumericDraft("0.0005", { type: "float", min: 0, max: 1, step: 0.0001 })).toMatchObject({ valid: true, value: 0.0005 });
    expect(parseNumericDraft("0.00055", { type: "float", step: 0.0001 })).toMatchObject({ valid: false, error: "步长必须为 0.0001" });
    expect(parseNumericDraft("0.3", { type: "float", step: 0.1 })).toMatchObject({ valid: true, value: 0.3 });
    expect(parseNumericDraft("99999999999999999999", { type: "int" })).toMatchObject({ valid: false, error: "整数超出范围" });
  });
});

describe("validateSeedRepeats", () => {
  it("accepts valid seed and repeats", () => {
    expect(validateSeedRepeats("42", "3")).toEqual({
      valid: true,
      seed: 42,
      repeats: 3,
      errors: [],
    });
  });

  it("reports missing, negative, fractional and out-of-range values", () => {
    expect(validateSeedRepeats("", "0").valid).toBe(false);
    expect(validateSeedRepeats("-1", "1").errors[0]).toContain("基础种子");
    expect(validateSeedRepeats("4.2", "2").errors[0]).toContain("基础种子");
    expect(validateSeedRepeats("42", String(MAX_REPEATS + 1)).errors[0]).toContain("重复次数");
    expect(validateSeedRepeats("42", "x").errors[0]).toContain("重复次数");
  });
});

describe("validateRatioInputs", () => {
  it("accepts ratios summing to 100", () => {
    expect(validateRatioInputs("10", "10", "80")).toEqual({
      valid: true,
      train: 10,
      val: 10,
      test: 80,
      errors: [],
    });
  });

  it("rejects empty, invalid, out-of-range and non-100 totals", () => {
    expect(validateRatioInputs("", "10", "90").errors[0]).toContain("训练集比例");
    expect(validateRatioInputs("10", "x", "90").errors[0]).toContain("验证集比例");
    expect(validateRatioInputs("0", "10", "90").errors.join(" ")).toContain("训练集比例");
    expect(validateRatioInputs("10", "95", "0").errors.join(" ")).toContain("验证集比例");
    expect(validateRatioInputs("10", "10", "70").errors.join(" ")).toContain("100%");
    expect(validateRatioInputs("10", "10", "80").valid).toBe(true);
  });
});

describe("validateFixedCountInputs", () => {
  it("accepts blanks for val/test and validates required train", () => {
    expect(validateFixedCountInputs("20", "", "")).toEqual({
      valid: true,
      train: 20,
      val: 0,
      test: null,
      errors: [],
    });
    expect(validateFixedCountInputs("20", "10", "5")).toEqual({
      valid: true,
      train: 20,
      val: 10,
      test: 5,
      errors: [],
    });
  });

  it("rejects invalid counts", () => {
    expect(validateFixedCountInputs("", "", "").errors[0]).toContain("每类训练样本数");
    expect(validateFixedCountInputs("0", "", "").errors[0]).toContain("每类训练样本");
    expect(validateFixedCountInputs("20", "-1", "").errors[0]).toContain("每类验证样本");
    expect(validateFixedCountInputs("20", "", "1.5").errors[0]).toContain("每类测试样本");
  });
});
