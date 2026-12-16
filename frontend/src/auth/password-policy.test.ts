import { describe, expect, it } from "vitest";
import { DEFAULT_PASSWORD_HINT, resolvePasswordHint } from "./password-policy";

describe("resolvePasswordHint", () => {
  it("uses the backend hint when provided", () => {
    expect(resolvePasswordHint(" 密码至少 10 位 ")).toBe("密码至少 10 位");
  });

  it("falls back to the default hint for missing or blank values", () => {
    expect(resolvePasswordHint()).toBe(DEFAULT_PASSWORD_HINT);
    expect(resolvePasswordHint(null)).toBe(DEFAULT_PASSWORD_HINT);
    expect(resolvePasswordHint("   ")).toBe(DEFAULT_PASSWORD_HINT);
  });

  it("mentions the minimum length and stronger recommendation", () => {
    expect(DEFAULT_PASSWORD_HINT).toContain("8 位");
    expect(DEFAULT_PASSWORD_HINT).toContain("12 位");
  });
});
