import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEDUPE_WINDOW_MS,
  MAX_COMPONENT_STACK_LENGTH,
  MAX_MESSAGE_LENGTH,
  MAX_REPORTS_PER_PAGE,
  MAX_STACK_LENGTH,
  MAX_URL_LENGTH,
  MAX_USER_AGENT_LENGTH,
  buildErrorPayload,
  installGlobalErrorReporting,
  reportClientError,
  reportErrorWith,
  resetClientErrorReporting,
  truncateText,
} from "./error-reporting";

function createFetchMock() {
  const mock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => ({ ok: true }));
  return { mock, fetchImpl: mock as unknown as typeof fetch };
}

function getFetchCall(mock: ReturnType<typeof createFetchMock>["mock"], index = 0): [string, RequestInit] {
  const calls = mock.mock.calls as unknown as Array<[string, RequestInit]>;
  return calls[index];
}

function createFakeWindow() {
  const listeners = new Map<string, Set<EventListener>>();
  const addEventListener = vi.fn((type: string, listener: EventListener) => {
    const set = listeners.get(type) ?? new Set<EventListener>();
    set.add(listener);
    listeners.set(type, set);
  });
  const removeEventListener = vi.fn((type: string, listener: EventListener) => {
    listeners.get(type)?.delete(listener);
  });
  return {
    location: { href: "https://his.test/dashboard" },
    addEventListener,
    removeEventListener,
    emit(type: string, event: unknown) {
      listeners.get(type)?.forEach((listener) => listener(event as Event));
    },
  };
}

afterEach(() => {
  resetClientErrorReporting();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("truncateText", () => {
  it("keeps short text and truncates long text to the limit", () => {
    expect(truncateText("abc", 5)).toBe("abc");
    expect(truncateText("abcdef", 3)).toBe("abc");
    expect(truncateText("abcdef", 6)).toBe("abcdef");
    expect(truncateText("abcdef", 0)).toBe("");
    expect(truncateText("abcdef", -1)).toBe("");
  });
});

describe("buildErrorPayload", () => {
  it("extracts all fields and truncates them to contract limits", () => {
    const error = new Error(`message-${"m".repeat(MAX_MESSAGE_LENGTH + 200)}`);
    error.stack = `stack-head\n${"s".repeat(MAX_STACK_LENGTH + 400)}`;

    const payload = buildErrorPayload(error, {
      componentStack: `component-head\n${"c".repeat(MAX_COMPONENT_STACK_LENGTH + 400)}`,
      url: `https://his.test/${"u".repeat(MAX_URL_LENGTH + 200)}`,
      userAgent: `Agent/${"a".repeat(MAX_USER_AGENT_LENGTH + 200)}`,
    });

    expect(payload.message).toHaveLength(MAX_MESSAGE_LENGTH);
    expect(payload.message.startsWith("message-")).toBe(true);
    expect(payload.stack).toHaveLength(MAX_STACK_LENGTH);
    expect(payload.stack?.startsWith("stack-head")).toBe(true);
    expect(payload.component_stack).toHaveLength(MAX_COMPONENT_STACK_LENGTH);
    expect(payload.component_stack?.startsWith("component-head")).toBe(true);
    expect(payload.url).toHaveLength(MAX_URL_LENGTH);
    expect(payload.url?.startsWith("https://his.test/")).toBe(true);
    expect(payload.user_agent).toHaveLength(MAX_USER_AGENT_LENGTH);
    expect(payload.user_agent?.startsWith("Agent/")).toBe(true);
    expect(Object.keys(payload).sort()).toEqual([
      "component_stack",
      "message",
      "stack",
      "url",
      "user_agent",
    ]);
  });

  it("handles unknown values and does not include extra sensitive fields", () => {
    const payload = buildErrorPayload(
      { message: "object failure", token: "secret-token", password: "secret-password" },
      { url: "", userAgent: "" },
    );
    expect(payload).toEqual({ message: "object failure" });
    expect(JSON.stringify(payload)).not.toContain("secret");

    expect(buildErrorPayload("plain failure", { url: "", userAgent: "" })).toEqual({ message: "plain failure" });
    expect(buildErrorPayload(null, { url: "", userAgent: "" }).message).toBe("null");
    expect(buildErrorPayload(undefined, { url: "", userAgent: "" }).message).toBe("未知错误");
    expect(buildErrorPayload(42, { url: "", userAgent: "" }).message).toBe("42");
  });

  it("falls back to the current location and user agent when not overridden", () => {
    vi.stubGlobal("location", { href: `https://his.test/current/${"x".repeat(MAX_URL_LENGTH)}` });
    vi.stubGlobal("navigator", { userAgent: "BrowserAgent/1.0" });

    const payload = buildErrorPayload(new Error("with globals"));

    expect(payload.url).toHaveLength(MAX_URL_LENGTH);
    expect(payload.url?.startsWith("https://his.test/current/")).toBe(true);
    expect(payload.user_agent).toBe("BrowserAgent/1.0");
  });
});

describe("reportErrorWith", () => {
  it("POSTs the payload to the client-errors endpoint with keepalive", () => {
    const { mock, fetchImpl } = createFetchMock();
    const error = new Error("render failed");
    error.stack = "Error: render failed\n    at Component";

    const started = reportErrorWith(error, {
      fetchImpl,
      now: 1_000,
      context: {
        componentStack: "    at ErrorBoundary",
        url: "https://his.test/runs/1",
        userAgent: "TestAgent/2.0",
      },
    });

    expect(started).toBe(true);
    expect(mock).toHaveBeenCalledTimes(1);
    const [url, init] = getFetchCall(mock);
    expect(url).toBe("/api/client-errors");
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ "Content-Type": "application/json" });
    expect(init.keepalive).toBe(true);
    expect(JSON.parse(String(init.body))).toEqual({
      message: "render failed",
      stack: error.stack,
      component_stack: "    at ErrorBoundary",
      url: "https://his.test/runs/1",
      user_agent: "TestAgent/2.0",
    });
  });

  it("deduplicates the same message, URL, and stack prefix within 10 seconds", () => {
    const { mock, fetchImpl } = createFetchMock();
    const context = { url: "https://his.test/a", userAgent: "" };
    const stack = "stack-".repeat(40);
    const error = new Error("duplicate");
    error.stack = `${stack}-tail-1`;

    expect(reportErrorWith(error, { fetchImpl, context, now: 10_000 })).toBe(true);
    expect(reportErrorWith(error, { fetchImpl, context, now: 10_000 + DEDUPE_WINDOW_MS - 1 })).toBe(false);

    const samePrefix = new Error("duplicate");
    samePrefix.stack = `${stack}-tail-2`;
    expect(reportErrorWith(samePrefix, { fetchImpl, context, now: 10_001 })).toBe(false);

    expect(mock).toHaveBeenCalledTimes(1);
    expect(reportErrorWith(error, { fetchImpl, context, now: 10_000 + DEDUPE_WINDOW_MS })).toBe(true);
    expect(mock).toHaveBeenCalledTimes(2);
  });

  it("does not merge different errors, URLs, or stack prefixes", () => {
    const { mock, fetchImpl } = createFetchMock();
    const base = { url: "https://his.test/a", userAgent: "" };
    const first = new Error("alpha");
    first.stack = "Error: alpha\n    at First";
    const second = new Error("beta");
    second.stack = "Error: beta\n    at Second";

    expect(reportErrorWith(first, { fetchImpl, context: base, now: 1 })).toBe(true);
    expect(reportErrorWith(second, { fetchImpl, context: base, now: 2 })).toBe(true);
    expect(reportErrorWith(first, { fetchImpl, context: { ...base, url: "https://his.test/b" }, now: 3 })).toBe(true);

    const differentStack = new Error("alpha");
    differentStack.stack = "Error: alpha\n    at Different";
    expect(reportErrorWith(differentStack, { fetchImpl, context: base, now: 4 })).toBe(true);

    expect(mock).toHaveBeenCalledTimes(4);
  });

  it("caps reports per page and resets cleanly", () => {
    const { mock, fetchImpl } = createFetchMock();
    const context = { url: "https://his.test/cap", userAgent: "" };

    for (let index = 0; index < MAX_REPORTS_PER_PAGE; index += 1) {
      expect(reportErrorWith(new Error(`error-${index}`), { fetchImpl, context, now: index })).toBe(true);
    }
    expect(reportErrorWith(new Error("overflow"), { fetchImpl, context, now: 100 })).toBe(false);
    expect(mock).toHaveBeenCalledTimes(MAX_REPORTS_PER_PAGE);

    resetClientErrorReporting();
    expect(reportErrorWith(new Error("overflow"), { fetchImpl, context, now: 101 })).toBe(true);
    expect(mock).toHaveBeenCalledTimes(MAX_REPORTS_PER_PAGE + 1);
  });

  it("silently swallows rejected and synchronous fetch failures", async () => {
    const rejecting = vi.fn(async () => {
      throw new Error("network down");
    });
    const context = { url: "https://his.test/failure", userAgent: "" };

    expect(() =>
      reportErrorWith(new Error("rejected request"), {
        fetchImpl: rejecting as unknown as typeof fetch,
        context,
        now: 1,
      }),
    ).not.toThrow();
    await Promise.resolve();
    await Promise.resolve();

    const throwing = vi.fn(() => {
      throw new Error("sync failure");
    });
    expect(
      reportErrorWith(new Error("sync request"), {
        fetchImpl: throwing as unknown as typeof fetch,
        context,
        now: 2,
      }),
    ).toBe(false);
  });

  it("ignores ResizeObserver loop noise", () => {
    const { mock, fetchImpl } = createFetchMock();
    const error = new Error("ResizeObserver loop limit exceeded");

    expect(reportErrorWith(error, { fetchImpl, context: { url: "", userAgent: "" }, now: 1 })).toBe(false);
    expect(mock).not.toHaveBeenCalled();
  });

  it("skips reporting when no fetch exists or in a webdriver browser", () => {
    vi.stubGlobal("fetch", undefined);
    expect(reportErrorWith(new Error("no fetch"), { now: 1 })).toBe(false);

    vi.stubGlobal("navigator", { userAgent: "Playwright", webdriver: true });
    const { mock, fetchImpl } = createFetchMock();
    expect(reportErrorWith(new Error("automated"), { fetchImpl, now: 1 })).toBe(false);
    expect(mock).not.toHaveBeenCalled();
  });
});

describe("reportClientError / global listeners", () => {
  it("reportClientError sends via global fetch and keeps componentStack", async () => {
    const { mock } = createFetchMock();
    vi.stubGlobal("fetch", mock);
    vi.stubGlobal("location", { href: "https://his.test/route" });
    vi.stubGlobal("navigator", { userAgent: "UnitTest/1.0" });

    reportClientError(new Error("boundary error"), { componentStack: "    at Page" });
    await Promise.resolve();

    expect(mock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(getFetchCall(mock)[1].body)) as Record<string, unknown>;
    expect(body).toMatchObject({
      message: "boundary error",
      component_stack: "    at Page",
      url: "https://his.test/route",
      user_agent: "UnitTest/1.0",
    });
  });

  it("installs listeners once, reports errors, and removes them on cleanup", () => {
    const fakeWindow = createFakeWindow();
    const { mock } = createFetchMock();
    vi.stubGlobal("window", fakeWindow);
    vi.stubGlobal("fetch", mock);
    vi.stubGlobal("navigator", { userAgent: "UnitTest/2.0", webdriver: false });

    const cleanup = installGlobalErrorReporting();
    const secondCleanup = installGlobalErrorReporting();

    expect(secondCleanup).toBe(cleanup);
    expect(fakeWindow.addEventListener).toHaveBeenCalledTimes(2);
    expect(fakeWindow.addEventListener.mock.calls.map((call) => call[0]).sort()).toEqual([
      "error",
      "unhandledrejection",
    ]);

    const error = new Error("window boom");
    error.stack = "Error: window boom\n    at Window";
    fakeWindow.emit("error", { error, message: error.message });
    expect(mock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(getFetchCall(mock)[1].body)) as Record<string, unknown>;
    expect(body).toMatchObject({
      message: "window boom",
      url: "https://his.test/dashboard",
      user_agent: "UnitTest/2.0",
    });

    // Same error again is deduped.
    fakeWindow.emit("error", { error, message: error.message });
    expect(mock).toHaveBeenCalledTimes(1);

    fakeWindow.emit("unhandledrejection", { reason: new Error("unhandled boom") });
    expect(mock).toHaveBeenCalledTimes(2);

    cleanup();
    expect(fakeWindow.removeEventListener).toHaveBeenCalledTimes(2);
    fakeWindow.emit("error", { error: new Error("after cleanup"), message: "after cleanup" });
    expect(mock).toHaveBeenCalledTimes(2);

    // Reinstalling after cleanup registers fresh listeners.
    const nextCleanup = installGlobalErrorReporting();
    expect(fakeWindow.addEventListener).toHaveBeenCalledTimes(4);
    nextCleanup();
  });

  it("resetClientErrorReporting removes listeners and clears dedupe state", () => {
    const fakeWindow = createFakeWindow();
    const { mock } = createFetchMock();
    vi.stubGlobal("window", fakeWindow);
    vi.stubGlobal("fetch", mock);
    vi.stubGlobal("navigator", { userAgent: "UnitTest/3.0", webdriver: false });

    installGlobalErrorReporting();
    const error = new Error("repeatable");
    error.stack = "Error: repeatable\n    at Repeat";
    fakeWindow.emit("error", { error, message: error.message });
    expect(mock).toHaveBeenCalledTimes(1);

    resetClientErrorReporting();
    expect(fakeWindow.removeEventListener).toHaveBeenCalledTimes(2);

    fakeWindow.emit("error", { error, message: error.message });
    expect(mock).toHaveBeenCalledTimes(1);

    reportClientError(error);
    expect(mock).toHaveBeenCalledTimes(2);
  });

  it("is a safe no-op without window, fetch, or in webdriver environments", () => {
    vi.stubGlobal("window", undefined);
    const withoutWindow = installGlobalErrorReporting();
    expect(() => withoutWindow()).not.toThrow();

    const fakeWindow = createFakeWindow();
    vi.stubGlobal("window", fakeWindow);
    vi.stubGlobal("fetch", undefined);
    const withoutFetch = installGlobalErrorReporting();
    expect(fakeWindow.addEventListener).not.toHaveBeenCalled();
    withoutFetch();

    vi.stubGlobal("fetch", vi.fn());
    vi.stubGlobal("navigator", { userAgent: "Playwright", webdriver: true });
    const automated = installGlobalErrorReporting();
    expect(fakeWindow.addEventListener).not.toHaveBeenCalled();
    automated();
  });
});
