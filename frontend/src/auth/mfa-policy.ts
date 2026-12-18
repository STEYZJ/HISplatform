/** 双因素认证（TOTP / 恢复码）相关的纯函数，便于登录页与账号设置复用。 */

export const MFA_CODE_LENGTH = 6;
export const RECOVERY_CODE_GROUP_SIZE = 4;

/** 登录失败消息是否表示需要进入双因素验证步骤（包含“双因素”或“验证码”）。 */
export function isMfaRequiredMessage(message?: string | null): boolean {
  const text = typeof message === "string" ? message : "";
  return /双因素|验证码/.test(text);
}

/** 错误消息是否明确指向验证码/恢复码校验失败，用于在 MFA 步骤保留并展示错误。 */
export function isMfaVerifyErrorMessage(message?: string | null): boolean {
  const text = typeof message === "string" ? message : "";
  if (!text) return false;
  return /双因素|验证码|恢复码/.test(text) && /错误|无效|不正确|失败/.test(text);
}

/** 去除 TOTP 验证码中的空白字符，与后端验证前的标准化保持一致。 */
export function normalizeMfaCode(code?: string | null): string {
  return typeof code === "string" ? code.replace(/\s+/g, "") : "";
}

/** 是否为 6 位数字 TOTP 验证码（忽略空白字符）。 */
export function isMfaCodeFormat(code?: string | null): boolean {
  const normalized = normalizeMfaCode(code);
  return new RegExp(`^\\d{${MFA_CODE_LENGTH}}$`).test(normalized);
}

/** 标准化恢复码：转大写并去除空白与连字符，与后端恢复码哈希规则一致。 */
export function normalizeRecoveryCode(code?: string | null): string {
  if (typeof code !== "string") return "";
  return code.toUpperCase().replace(/[\s-]+/g, "");
}

/** 将恢复码按 4 位一组用连字符格式化展示，例如 ``ABCD-EFGH``。 */
export function formatRecoveryCode(code?: string | null): string {
  const normalized = normalizeRecoveryCode(code);
  if (!normalized) return "";
  const groups: string[] = [];
  for (let index = 0; index < normalized.length; index += RECOVERY_CODE_GROUP_SIZE) {
    groups.push(normalized.slice(index, index + RECOVERY_CODE_GROUP_SIZE));
  }
  return groups.join("-");
}

/** 批量格式化恢复码列表，过滤空值并保持原顺序。 */
export function formatRecoveryCodes(codes?: string[] | null): string[] {
  if (!Array.isArray(codes)) return [];
  return codes.map(formatRecoveryCode).filter(Boolean);
}
