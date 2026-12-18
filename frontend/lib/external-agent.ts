export const EXTERNAL_AGENT_SCOPES = ["read", "write", "agent"] as const;

export const TOKEN_PLACEHOLDER = "<你的个人 API Token，如 hsi_pat_...>";

export function normalizeOrigin(origin: string): string {
  const trimmed = String(origin || "").trim().replace(/\/+$/g, "");
  return trimmed || "http://127.0.0.1:8010";
}

export function externalAgentUrls(origin: string) {
  const base = normalizeOrigin(origin);
  const gatewayBase = `${base}/api/agent/gateway/v1`;
  return {
    origin: base,
    mcp: `${base}/api/mcp`,
    gatewayBase,
    models: `${gatewayBase}/models`,
    chatCompletions: `${gatewayBase}/chat/completions`,
  };
}

export function parseTokenScopes(
  scopes: string | readonly string[] | null | undefined,
): string[] {
  const raw = Array.isArray(scopes)
    ? scopes
    : typeof scopes === "string"
      ? scopes.split(",")
      : [];
  const normalized = new Set(
    raw.map((item) => String(item || "").trim().toLowerCase()).filter(Boolean),
  );
  return EXTERNAL_AGENT_SCOPES.filter((scope) => normalized.has(scope));
}

export function hasExternalAgentScopes(
  scopes: string | readonly string[] | null | undefined,
): boolean {
  const parsed = parseTokenScopes(scopes);
  return EXTERNAL_AGENT_SCOPES.every((scope) => parsed.includes(scope));
}

export function buildMcpHttpConfig(
  origin: string,
  token: string = TOKEN_PLACEHOLDER,
): string {
  const urls = externalAgentUrls(origin);
  return JSON.stringify(
    {
      mcpServers: {
        hisplatform: {
          url: urls.mcp,
          headers: {
            Authorization: `Bearer ${token}`,
          },
        },
      },
    },
    null,
    2,
  );
}

export function buildMcpStdioConfig(
  origin: string,
  token: string = TOKEN_PLACEHOLDER,
  options: { python?: string; script?: string } = {},
): string {
  const urls = externalAgentUrls(origin);
  return JSON.stringify(
    {
      mcpServers: {
        hisplatform: {
          command: options.python || "python",
          args: [options.script || "sdk/hsi_mcp.py"],
          env: {
            HISPLATFORM_BASE_URL: urls.origin,
            HISPLATFORM_TOKEN: token,
          },
        },
      },
    },
    null,
    2,
  );
}

export function buildGatewayEnvLines(
  origin: string,
  model: string,
  token: string = TOKEN_PLACEHOLDER,
): string {
  const urls = externalAgentUrls(origin);
  return [
    `OPENAI_BASE_URL=${urls.gatewayBase}`,
    `OPENAI_API_KEY=${token}`,
    `OPENAI_MODEL=${String(model || "").trim() || "配置的个人模型"}`,
  ].join("\n");
}
