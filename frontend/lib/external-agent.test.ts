import { describe, expect, it } from "vitest";
import {
  buildGatewayEnvLines,
  buildMcpHttpConfig,
  buildMcpStdioConfig,
  EXTERNAL_AGENT_SCOPES,
  externalAgentUrls,
  hasExternalAgentScopes,
  normalizeOrigin,
  parseTokenScopes,
  TOKEN_PLACEHOLDER,
} from "./external-agent";

describe("normalizeOrigin / externalAgentUrls", () => {
  it("trims trailing slashes and falls back to localhost", () => {
    expect(normalizeOrigin("https://hsi.example.com///")).toBe("https://hsi.example.com");
    expect(normalizeOrigin("   ")).toBe("http://127.0.0.1:8010");
    expect(normalizeOrigin("")).toBe("http://127.0.0.1:8010");
  });

  it("builds MCP and OpenAI gateway endpoints", () => {
    expect(externalAgentUrls("https://hsi.example.com/")).toEqual({
      origin: "https://hsi.example.com",
      mcp: "https://hsi.example.com/api/mcp",
      gatewayBase: "https://hsi.example.com/api/agent/gateway/v1",
      models: "https://hsi.example.com/api/agent/gateway/v1/models",
      chatCompletions: "https://hsi.example.com/api/agent/gateway/v1/chat/completions",
    });
  });
});

describe("token scopes helpers", () => {
  it("parses, normalizes and orders known scopes", () => {
    expect(parseTokenScopes("agent, write , read,unknown")).toEqual([
      "read",
      "write",
      "agent",
    ]);
    expect(parseTokenScopes(["AGENT", "read"])).toEqual(["read", "agent"]);
    expect(parseTokenScopes(null)).toEqual([]);
    expect(parseTokenScopes(undefined)).toEqual([]);
  });

  it("requires read, write and agent for full external-agent access", () => {
    expect(hasExternalAgentScopes("read,write,agent")).toBe(true);
    expect(hasExternalAgentScopes(["agent", "write", "read"])).toBe(true);
    expect(hasExternalAgentScopes("read,write")).toBe(false);
    expect(hasExternalAgentScopes("read,agent")).toBe(false);
    expect(EXTERNAL_AGENT_SCOPES).toEqual(["read", "write", "agent"]);
  });
});

describe("config snippet builders", () => {
  it("builds remote HTTP MCP configuration", () => {
    const config = JSON.parse(buildMcpHttpConfig("https://hsi.example.com"));
    expect(config).toEqual({
      mcpServers: {
        hisplatform: {
          url: "https://hsi.example.com/api/mcp",
          headers: { Authorization: `Bearer ${TOKEN_PLACEHOLDER}` },
        },
      },
    });
    const custom = JSON.parse(
      buildMcpHttpConfig("https://hsi.example.com", "hsi_pat_abc"),
    );
    expect(custom.mcpServers.hisplatform.headers.Authorization).toBe(
      "Bearer hsi_pat_abc",
    );
  });

  it("builds stdio bridge configuration with optional python/script", () => {
    const config = JSON.parse(
      buildMcpStdioConfig("https://hsi.example.com", "hsi_pat_abc", {
        python: "/opt/conda/bin/python",
        script: "/opt/hisplatform/sdk/hsi_mcp.py",
      }),
    );
    expect(config.mcpServers.hisplatform).toEqual({
      command: "/opt/conda/bin/python",
      args: ["/opt/hisplatform/sdk/hsi_mcp.py"],
      env: {
        HISPLATFORM_BASE_URL: "https://hsi.example.com",
        HISPLATFORM_TOKEN: "hsi_pat_abc",
      },
    });
    const defaults = JSON.parse(buildMcpStdioConfig("http://127.0.0.1:8010"));
    expect(defaults.mcpServers.hisplatform.command).toBe("python");
    expect(defaults.mcpServers.hisplatform.args).toEqual(["sdk/hsi_mcp.py"]);
  });

  it("builds OpenAI-compatible gateway environment lines", () => {
    expect(
      buildGatewayEnvLines("https://hsi.example.com/", "deepseek-chat", "hsi_pat_abc"),
    ).toBe(
      [
        "OPENAI_BASE_URL=https://hsi.example.com/api/agent/gateway/v1",
        "OPENAI_API_KEY=hsi_pat_abc",
        "OPENAI_MODEL=deepseek-chat",
      ].join("\n"),
    );
    expect(buildGatewayEnvLines("http://127.0.0.1:8010", "  ")).toContain(
      "OPENAI_MODEL=配置的个人模型",
    );
  });
});
