import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "@/components/base/buttons/button";
import { reportClientError } from "@/lib/error-reporting";

export interface ErrorBoundaryProps {
  children: ReactNode;
  /** When any value changes, a crashed boundary resets and re-renders children. */
  resetKeys?: readonly unknown[];
}

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

function resetKeysChanged(previous: readonly unknown[] | undefined, next: readonly unknown[] | undefined): boolean {
  if (previous === next) return false;
  if (!previous || !next || previous.length !== next.length) return true;
  return previous.some((value, index) => !Object.is(value, next[index]));
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, error: null };

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    return {
      hasError: true,
      error: error instanceof Error ? error : new Error(typeof error === "string" ? error : "页面渲染失败"),
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    reportClientError(error, { componentStack: info.componentStack ?? undefined });
  }

  componentDidUpdate(previousProps: ErrorBoundaryProps): void {
    if (this.state.hasError && resetKeysChanged(previousProps.resetKeys, this.props.resetKeys)) {
      // oxlint-disable-next-line react/no-did-update-set-state -- resetKeys intentionally clears a caught error when the key changes
      this.setState({ hasError: false, error: null });
    }
  }

  private handleReload = () => {
    window.location.reload();
  };

  private handleHome = () => {
    window.location.assign("/");
  };

  render() {
    if (!this.state.hasError) return this.props.children;

    const message = this.state.error?.message;

    return (
      <div className="flex min-h-dvh items-center justify-center bg-background-full px-4 py-10">
        <div
          role="alert"
          className="flex w-full max-w-md flex-col items-center rounded-2xl bg-background-secondary-default px-6 py-8 text-center shadow-lg"
        >
          <div className="flex size-12 items-center justify-center rounded-2xl bg-background-quaternary-error font-mono text-title-3-semibold text-text-error-primary">
            !
          </div>
          <h1 className="mt-4 text-title-2-semibold text-text-primary">页面出错了</h1>
          <p className="mt-2 text-body-regular text-text-tertiary">
            页面渲染时发生异常，错误信息已自动记录。请刷新页面重试，或返回首页继续使用。
          </p>
          {message && (
            <p className="mt-4 w-full break-words rounded-lg bg-background-primary-default/60 px-3 py-2 font-mono text-caption-1-medium text-text-secondary">
              {message}
            </p>
          )}
          <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
            <Button variant="primary" onClick={this.handleReload}>
              刷新页面
            </Button>
            <Button variant="secondary" onClick={this.handleHome}>
              返回首页
            </Button>
          </div>
        </div>
      </div>
    );
  }
}

export default ErrorBoundary;
