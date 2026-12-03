import { X } from "lucide-react";
import type { ReactNode } from "react";
import { cn, statusMeta } from "../lib/format";

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const meta = statusMeta(status);
  return (
    <span className={cn("chip", meta.className, className)}>
      <span className={cn("h-1.5 w-1.5 rounded-full", meta.dot)} />
      {meta.label}
    </span>
  );
}

export function Chip({
  children,
  tone = "slate",
  className,
}: {
  children: ReactNode;
  tone?: "slate" | "cyan" | "mint" | "amber" | "rose" | "violet";
  className?: string;
}) {
  const tones: Record<string, string> = {
    slate: "border-line bg-panel2 text-slate-300",
    cyan: "border-cyan/30 bg-cyan/10 text-cyan-200",
    mint: "border-mint/30 bg-mint/10 text-emerald-200",
    amber: "border-amber/30 bg-amber/10 text-amber-200",
    rose: "border-rose-500/30 bg-rose-500/10 text-rose-200",
    violet: "border-violet-500/30 bg-violet-500/10 text-violet-200",
  };
  return <span className={cn("chip", tones[tone], className)}>{children}</span>;
}

export function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("panel", className)}>{children}</div>;
}

export function PageHeader({
  title,
  subtitle,
  actions,
  eyebrow,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  eyebrow?: string;
}) {
  return (
    <div className="mb-6 flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
      <div>
        {eyebrow && <div className="mb-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-cyan-300/80">{eyebrow}</div>}
        <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-white md:text-[27px]">{title}</h1>
        {subtitle && <p className="mt-1.5 max-w-2xl text-[13px] leading-6 text-slate-400">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  unit,
  hint,
  tone = "text-white",
  icon,
  accent,
}: {
  label: string;
  value: ReactNode;
  unit?: string;
  hint?: string;
  tone?: string;
  icon?: ReactNode;
  accent?: string;
}) {
  return (
    <div className="panel relative flex h-full min-h-[108px] flex-col justify-between overflow-hidden p-4">
      <div
        className="pointer-events-none absolute inset-x-0 top-0 h-px opacity-80"
        style={{ background: accent || "linear-gradient(90deg, transparent, #22d3ee88, transparent)" }}
      />
      <div className="flex items-start justify-between gap-2">
        <div className="text-xs font-medium uppercase tracking-wider text-slate-400">{label}</div>
        {icon && <div className="text-slate-500">{icon}</div>}
      </div>
      <div className="mt-2 flex items-baseline gap-1">
        <span className={cn("mono tabular text-[26px] font-semibold leading-none tracking-[-0.03em]", tone)}>{value}</span>
        {unit && <span className="text-xs text-slate-500">{unit}</span>}
      </div>
      {hint && <div className="mt-1 text-[11px] text-slate-500">{hint}</div>}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-line/80 bg-panel/40 px-6 py-14 text-center">
      {icon && <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-panel2 text-slate-400">{icon}</div>}
      <div className="text-base font-medium text-slate-200">{title}</div>
      {description && <div className="mt-1 max-w-md text-sm leading-6 text-slate-500">{description}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-block h-4 w-4 animate-spin rounded-full border-2 border-slate-600 border-t-cyan-300",
        className,
      )}
    />
  );
}

export function Modal({
  open,
  onClose,
  title,
  children,
  width = "max-w-2xl",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  width?: string;
}) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm">
      <div className={cn("panel fade-in max-h-[90vh] w-full overflow-auto", width)}>
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line/80 bg-panel/95 px-5 py-3.5 backdrop-blur">
          <div className="text-sm font-semibold text-white">{title}</div>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function Progress({ value, className }: { value: number; className?: string }) {
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-slate-800", className)}>
      <div
        className="h-full rounded-full bg-gradient-to-r from-mint to-cyan transition-all"
        style={{ width: `${Math.max(0, Math.min(100, value))}%` }}
      />
    </div>
  );
}

export function InfoRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-line/40 py-2 last:border-0">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="max-w-[70%] break-all text-right text-xs text-slate-300">{value}</div>
    </div>
  );
}
