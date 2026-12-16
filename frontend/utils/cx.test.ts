import { describe, expect, it } from "vitest";
import { cx, sortCx } from "./cx";

describe("cx", () => {
  it("lets later Tailwind utilities win over conflicting earlier ones", () => {
    expect(cx("px-2 py-1", "px-4")).toBe("py-1 px-4");
    expect(cx("text-red-500", "text-blue-500")).toBe("text-blue-500");
  });

  it("keeps custom typography styles alongside text colors", () => {
    const result = cx("text-body-medium", "text-text-primary");
    expect(result).toContain("text-body-medium");
    expect(result).toContain("text-text-primary");
  });

  it("merges conflicting custom typography styles", () => {
    expect(cx("text-body-medium", "text-title-2-medium")).toBe("text-title-2-medium");
  });

  it("supports array and falsy inputs", () => {
    expect(cx("base", ["extra", null], undefined)).toBe("base extra");
    expect(cx(false, null, undefined, "")).toBe("");
  });
});

describe("sortCx", () => {
  it("is an identity helper for style objects", () => {
    const styles = { base: "flex", size: { sm: "h-8", md: "h-9" } };
    expect(sortCx(styles)).toBe(styles);
  });
});
