/** 后端未返回 password_hint 时使用的前端兜底密码策略提示。 */
export const DEFAULT_PASSWORD_HINT = "密码至少 8 位，建议 12 位以上并混合大小写字母、数字和符号";

export function resolvePasswordHint(hint?: string | null): string {
  return hint?.trim() || DEFAULT_PASSWORD_HINT;
}
