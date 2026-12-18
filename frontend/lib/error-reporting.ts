/**
 * Lightweight client-side error reporting.
 *
 * Reports are sent to the same-origin endpoint `POST /api/client-errors` as
 * JSON payloads containing only error details and page context. Cookies,
 * tokens, passwords, and request headers are never read or included.
 */

export const MAX_MESSAGE_LENGTH = 1000;
export const MAX_STACK_LENGTH = 6000;
export const MAX_COMPONENT_STACK_LENGTH = 6000;
export const MAX_URL_LENGTH = 500;
export const MAX_USER_AGENT_LENGTH = 500;
export const DEDUPE_WINDOW_MS = 10_000;
export const DEDUPE_STACK_PREFIX_LENGTH = 200;
export const MAX_REPORTS_PER_PAGE = 20;

const CLIENT_ERRORS_ENDPOINT = "/api/client-errors";

export interface ClientErrorPayload {
  message: string;
  stack?: string;
  component_stack?: string;
  url?: string;
  user_agent?: string;
}

export interface ClientErrorContext {
  componentStack?: string;
  /** Optional overrides, primarily useful for tests. */
  url?: string;
  userAgent?: string;
}

export interface ReportErrorOptions {
  context?: ClientErrorContext;
  /** Injectable fetch implementation for tests. Defaults to globalThis.fetch. */
  fetchImpl?: typeof fetch;
  /** Injectable timestamp in milliseconds. Defaults to Date.now(). */
  now?: number;
}

type ErrorWithDetails = {
  message?: unknown;
  stack?: unknown;
  name?: unknown;
};

const recentReports = new Map<string, number>();
let reportsSent = 0;
let installedCleanup: (() => void) | null = null;

export function truncateText(value: string, maxLength: number): string {
  if (maxLength <= 0) return "";
  return value.length > maxLength ? value.slice(0, maxLength) : value;
}

function extractMessage(error: unknown): string {
  if (error instanceof Error) {
    return error.message || error.name || "未知错误";
  }
  if (typeof error === "string") {
    return error.trim() || "未知错误";
  }
  if (error && typeof error === "object") {
    const candidate = error as ErrorWithDetails & { error?: unknown };
    if (typeof candidate.message === "string" && candidate.message.trim()) {
      return candidate.message;
    }
    if (candidate.error !== undefined && candidate.error !== error) {
      return extractMessage(candidate.error);
    }
    if (typeof candidate.name === "string" && candidate.name.trim()) {
      return candidate.name;
    }
    try {
      const serialized = JSON.stringify(error, (key, value) => (
        /token|password|passwd|secret|api[_-]?key|authorization|cookie|session/i.test(key)
          ? "[redacted]"
          : value
      ));
      if (serialized && serialized !== "{}") return serialized;
    } catch {
      // Fall through to String() for circular objects.
    }
  }
  if (error === null) return "null";
  if (error === undefined) return "未知错误";
  try {
    return String(error);
  } catch {
    return "未知错误";
  }
}

function extractStack(error: unknown): string | undefined {
  if (error instanceof Error && typeof error.stack === "string" && error.stack.trim()) {
    return error.stack;
  }
  if (error && typeof error === "object") {
    const stack = (error as ErrorWithDetails).stack;
    if (typeof stack === "string" && stack.trim()) return stack;
  }
  return undefined;
}

function getCurrentUrl(): string | undefined {
  const windowValue = (globalThis as { window?: { location?: { href?: unknown } } }).window;
  const globalLocation = (globalThis as { location?: { href?: unknown } }).location;
  const location = windowValue?.location ?? globalLocation;
  return typeof location?.href === "string" && location.href ? location.href : undefined;
}

function getCurrentUserAgent(): string | undefined {
  const navigatorValue = (globalThis as { navigator?: { userAgent?: unknown } }).navigator;
  return typeof navigatorValue?.userAgent === "string" && navigatorValue.userAgent
    ? navigatorValue.userAgent
    : undefined;
}

function isIgnorableMessage(message: string): boolean {
  return /^ResizeObserver loop (limit exceeded|completed with undelivered notifications)/i.test(message);
}

function getFetch(): typeof fetch | undefined {
  return typeof fetch === "function" ? fetch : undefined;
}

function isAutomatedBrowser(): boolean {
  const navigatorValue = (globalThis as { navigator?: { webdriver?: unknown } }).navigator;
  return Boolean(navigatorValue?.webdriver);
}

/**
 * Build the JSON payload for `/api/client-errors`. Pure except for reading
 * `location.href` / `navigator.userAgent` when not explicitly provided.
 */
export function buildErrorPayload(error: unknown, context: ClientErrorContext = {}): ClientErrorPayload {
  const message = truncateText(extractMessage(error), MAX_MESSAGE_LENGTH) || "未知错误";
  const payload: ClientErrorPayload = { message };

  const stack = extractStack(error);
  if (stack) {
    const trimmed = truncateText(stack, MAX_STACK_LENGTH);
    if (trimmed) payload.stack = trimmed;
  }

  if (typeof context.componentStack === "string" && context.componentStack.trim()) {
    const componentStack = truncateText(context.componentStack, MAX_COMPONENT_STACK_LENGTH);
    if (componentStack) payload.component_stack = componentStack;
  }

  const url = context.url ?? getCurrentUrl();
  if (url) {
    // 不把查询参数/哈希（可能含搜索词或令牌）发送到错误上报。
    const sanitizedUrl = url.split(/[?#]/, 1)[0] || url;
    const trimmedUrl = truncateText(sanitizedUrl, MAX_URL_LENGTH);
    if (trimmedUrl) payload.url = trimmedUrl;
  }

  const userAgent = context.userAgent ?? getCurrentUserAgent();
  if (userAgent) {
    const trimmedUserAgent = truncateText(userAgent, MAX_USER_AGENT_LENGTH);
    if (trimmedUserAgent) payload.user_agent = trimmedUserAgent;
  }

  return payload;
}

function buildSignature(payload: ClientErrorPayload): string {
  const stackPrefix = payload.stack ? payload.stack.slice(0, DEDUPE_STACK_PREFIX_LENGTH) : "";
  return `${payload.message}\u0000${payload.url ?? ""}\u0000${stackPrefix}`;
}

function pruneRecentReports(now: number): void {
  for (const [signature, timestamp] of recentReports) {
    if (now - timestamp >= DEDUPE_WINDOW_MS) {
      recentReports.delete(signature);
    }
  }
}

/**
 * Report an error using an injectable fetch implementation and clock.
 * Returns true when a network request was initiated, false when skipped
 * (deduped, rate-limited, ignored, or no fetch available). Send failures are
 * swallowed silently.
 */
export function reportErrorWith(error: unknown, options: ReportErrorOptions = {}): boolean {
  const fetchImpl = options.fetchImpl ?? getFetch();
  if (!fetchImpl) return false;
  if (isAutomatedBrowser()) return false;

  const payload = buildErrorPayload(error, options.context);
  if (isIgnorableMessage(payload.message)) return false;

  const now = options.now ?? Date.now();
  pruneRecentReports(now);

  const signature = buildSignature(payload);
  const lastReportedAt = recentReports.get(signature);
  if (lastReportedAt !== undefined && now - lastReportedAt < DEDUPE_WINDOW_MS) {
    return false;
  }
  if (reportsSent >= MAX_REPORTS_PER_PAGE) return false;

  recentReports.set(signature, now);
  reportsSent += 1;

  try {
    const request = fetchImpl(CLIENT_ERRORS_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
    });
    void Promise.resolve(request).catch(() => undefined);
    return true;
  } catch {
    return false;
  }
}

export function reportClientError(error: unknown, context?: ClientErrorContext): void {
  reportErrorWith(error, { context });
}

function handleWindowError(event: Event): void {
  const errorEvent = event as ErrorEvent;
  const error = errorEvent.error ?? errorEvent.message;
  if (error === undefined || error === null || error === "") return;
  reportClientError(error);
}

function handleUnhandledRejection(event: Event): void {
  const rejectionEvent = event as PromiseRejectionEvent;
  if (rejectionEvent.reason === undefined || rejectionEvent.reason === null) return;
  reportClientError(rejectionEvent.reason);
}

/**
 * Install global `error` and `unhandledrejection` listeners. Idempotent:
 * repeated calls return the existing cleanup function without adding more
 * listeners. Safe no-op outside the browser, when fetch is missing, or in
 * WebDriver-controlled test browsers.
 */
export function installGlobalErrorReporting(): () => void {
  if (typeof window === "undefined" || typeof window.addEventListener !== "function") {
    return () => undefined;
  }
  if (typeof fetch !== "function") return () => undefined;
  if (isAutomatedBrowser()) return () => undefined;
  if (installedCleanup) return installedCleanup;

  window.addEventListener("error", handleWindowError);
  window.addEventListener("unhandledrejection", handleUnhandledRejection);

  const cleanup = () => {
    window.removeEventListener("error", handleWindowError);
    window.removeEventListener("unhandledrejection", handleUnhandledRejection);
    if (installedCleanup === cleanup) {
      installedCleanup = null;
    }
  };
  installedCleanup = cleanup;
  return cleanup;
}

/** Visible for tests: clears dedupe/rate-limit state and installed listeners. */
export function resetClientErrorReporting(): void {
  recentReports.clear();
  reportsSent = 0;
  if (installedCleanup) {
    installedCleanup();
    installedCleanup = null;
  }
}
