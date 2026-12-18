import { describe, expect, it } from "vitest";
import {
  formatRecoveryCode,
  formatRecoveryCodes,
  isMfaCodeFormat,
  isMfaRequiredMessage,
  isMfaVerifyErrorMessage,
  normalizeMfaCode,
  normalizeRecoveryCode,
} from "./mfa-policy";

describe("isMfaRequiredMessage", () => {
  it("detects messages containing 双因素 or 验证码", () => {
    expect(isMfaRequiredMessage("需要双因素验证码")).toBe(true);
    expect(isMfaRequiredMessage("双因素验证码错误")).toBe(true);
    expect(isMfaRequiredMessage("请输入验证码")).toBe(true);
  });

  it("ignores unrelated or empty error messages", () => {
    expect(isMfaRequiredMessage("用户名或密码错误")).toBe(false);
    expect(isMfaRequiredMessage("登录尝试过于频繁，请稍后再试")).toBe(false);
    expect(isMfaRequiredMessage("")).toBe(false);
    expect(isMfaRequiredMessage(null)).toBe(false);
    expect(isMfaRequiredMessage(undefined)).toBe(false);
  });
});

describe("isMfaVerifyErrorMessage", () => {
  it("recognizes code and recovery-code verification failures", () => {
    expect(isMfaVerifyErrorMessage("双因素验证码错误")).toBe(true);
    expect(isMfaVerifyErrorMessage("恢复码无效")).toBe(true);
    expect(isMfaVerifyErrorMessage("验证码不正确")).toBe(true);
  });

  it("does not treat a plain MFA-required hint as a verification failure", () => {
    expect(isMfaVerifyErrorMessage("需要双因素验证码")).toBe(false);
    expect(isMfaVerifyErrorMessage("用户名或密码错误")).toBe(false);
    expect(isMfaVerifyErrorMessage(null)).toBe(false);
  });
});

describe("normalizeMfaCode / isMfaCodeFormat", () => {
  it("strips whitespace and validates exactly six digits", () => {
    expect(normalizeMfaCode(" 123 456 ")).toBe("123456");
    expect(normalizeMfaCode(null)).toBe("");
    expect(isMfaCodeFormat("123456")).toBe(true);
    expect(isMfaCodeFormat(" 123 456 ")).toBe(true);
  });

  it("rejects wrong lengths, letters and empty input", () => {
    expect(isMfaCodeFormat("12345")).toBe(false);
    expect(isMfaCodeFormat("1234567")).toBe(false);
    expect(isMfaCodeFormat("12345a")).toBe(false);
    expect(isMfaCodeFormat("")).toBe(false);
    expect(isMfaCodeFormat(null)).toBe(false);
  });
});

describe("normalizeRecoveryCode", () => {
  it("uppercases and removes spaces and hyphens", () => {
    expect(normalizeRecoveryCode(" abcd-efgh ")).toBe("ABCDEFGH");
    expect(normalizeRecoveryCode("AbCd EfGh")).toBe("ABCDEFGH");
    expect(normalizeRecoveryCode(null)).toBe("");
  });
});

describe("formatRecoveryCode / formatRecoveryCodes", () => {
  it("groups normalized recovery codes every four characters", () => {
    expect(formatRecoveryCode("abcdefgh")).toBe("ABCD-EFGH");
    expect(formatRecoveryCode("AB-CD EFGH")).toBe("ABCD-EFGH");
    expect(formatRecoveryCode("ABC")).toBe("ABC");
    expect(formatRecoveryCode("")).toBe("");
    expect(formatRecoveryCode(null)).toBe("");
  });

  it("formats a list and tolerates missing values", () => {
    expect(formatRecoveryCodes(["abcd-efgh", "", "12345678"])).toEqual(["ABCD-EFGH", "1234-5678"]);
    expect(formatRecoveryCodes([])).toEqual([]);
    expect(formatRecoveryCodes(null)).toEqual([]);
    expect(formatRecoveryCodes(undefined)).toEqual([]);
  });
});
