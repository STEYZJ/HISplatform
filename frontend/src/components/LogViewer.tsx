import { useEffect, useRef } from "react";
import { cn } from "../lib/format";

export function LogViewer({
  text,
  streaming,
  height = "h-[420px]",
}: {
  text: string;
  streaming?: boolean;
  height?: string;
}) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [text]);
  const lines = text.split("\n");
  return (
    <div className={cn("relative overflow-hidden rounded-xl border border-line bg-[#050912]", height)}>
      <div className="flex items-center justify-between border-b border-line/70 bg-panel2/60 px-3 py-1.5">
        <div className="flex items-center gap-2 text-[11px] text-slate-400">
          <span className={cn("h-1.5 w-1.5 rounded-full", streaming ? "animate-pulse bg-mint" : "bg-slate-600")} />
          {streaming ? "实时日志" : "运行日志"}
        </div>
        <div className="mono text-[10px] text-slate-600">{lines.length} lines</div>
      </div>
      <pre
        ref={ref}
        className="mono h-[calc(100%-32px)] overflow-auto whitespace-pre-wrap break-words px-4 py-3 text-[11px] leading-5 text-slate-300"
      >
        {lines.map((line, index) => {
          const isError = /error|traceback|exception|failed/i.test(line);
          const isEpoch = /\bepoch\b/i.test(line);
          return (
            <div
              key={index}
              className={cn(
                isError ? "text-rose-300" : isEpoch ? "text-cyan-200/90" : "text-slate-300/90",
              )}
            >
              {line || " "}
            </div>
          );
        })}
        {streaming && <span className="text-mint">▍</span>}
      </pre>
    </div>
  );
}
