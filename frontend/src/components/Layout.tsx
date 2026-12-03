import { useQuery } from "@tanstack/react-query";
import {
  Boxes,
  Cpu,
  Database,
  FlaskConical,
  GitCompareArrows,
  LayoutDashboard,
  Menu,
  Plus,
  Settings,
  TerminalSquare,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { cn } from "../lib/format";

const NAV = [
  { to: "/", label: "仪表盘", icon: LayoutDashboard, end: true },
  { to: "/runs", label: "实验", icon: FlaskConical },
  { to: "/datasets", label: "数据集", icon: Database },
  { to: "/models", label: "模型库", icon: Boxes },
  { to: "/compare", label: "对比", icon: GitCompareArrows },
  { to: "/settings", label: "设置", icon: Settings },
];

const TITLES: Record<string, string> = {
  "/": "仪表盘",
  "/runs": "实验",
  "/runs/new": "新建实验",
  "/datasets": "数据集",
  "/models": "模型库",
  "/compare": "对比中心",
  "/settings": "系统设置",
};

export function Layout() {
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const { data: system } = useQuery({ queryKey: ["system"], queryFn: api.system, refetchInterval: 30000 });
  const path = location.pathname;
  const title =
    TITLES[path] ||
    (path.startsWith("/runs/") ? "实验详情" : path.startsWith("/datasets/") ? "数据集详情" : path.startsWith("/models/") ? "模型详情" : path.startsWith("/groups/") ? "实验组" : "HIS Platform");
  const store = system?.storage?.backend;
  const gpus = system?.gpus || [];

  const sidebar = (
    <aside className="flex h-full w-[242px] flex-col border-r border-line/70 bg-[#080d19]/95">
      <div className="flex h-16 items-center gap-3 px-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-mint to-cyan text-sm font-black text-slate-950">
          HS
        </div>
        <div>
          <div className="text-sm font-semibold tracking-tight text-white">HIS Platform</div>
          <div className="text-[10px] uppercase tracking-[0.16em] text-slate-500">experiment lab</div>
        </div>
      </div>
      <nav className="mt-2 flex-1 space-y-1 px-2.5">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] transition",
                isActive
                  ? "border border-cyan/20 bg-cyan/10 text-cyan-100"
                  : "border border-transparent text-slate-400 hover:bg-panel2/70 hover:text-slate-100",
              )
            }
          >
            <item.icon size={16} />
            {item.label}
          </NavLink>
        ))}
        <div className="pt-3">
          <Link
            to="/runs/new"
            onClick={() => setMobileOpen(false)}
            className="btn btn-primary w-full justify-start px-3 py-2 text-[13px]"
          >
            <Plus size={15} />
            新建实验
          </Link>
        </div>
      </nav>
      <div className="space-y-2 border-t border-line/60 p-3">
        <div className="rounded-lg border border-line/60 bg-panel2/40 p-2.5">
          <div className="flex items-center justify-between text-[10px] text-slate-500">
            <span>对象存储</span>
            <span className={cn("h-1.5 w-1.5 rounded-full", store?.ready ? "bg-mint" : "bg-rose-400")} />
          </div>
          <div className="mt-1 truncate text-[11px] text-slate-300">{store?.backend || "connecting"}</div>
        </div>
        <div className="rounded-lg border border-line/60 bg-panel2/40 p-2.5">
          <div className="flex items-center justify-between text-[10px] text-slate-500">
            <span>GPU</span>
            <Cpu size={11} />
          </div>
          <div className="mt-1 flex flex-wrap gap-1">
            {gpus.length ? (
              gpus.map((gpu) => (
                <span key={gpu.index} className="mono rounded bg-slate-800/80 px-1.5 py-0.5 text-[9px] text-emerald-200">
                  {gpu.index} · {Math.round(gpu.memory_used_mb / 1024)}G
                </span>
              ))
            ) : (
              <span className="text-[10px] text-slate-500">CPU only</span>
            )}
          </div>
        </div>
        <a
          href="/api/docs"
          target="_blank"
          rel="noreferrer"
          className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[11px] text-slate-500 transition hover:bg-panel2/60 hover:text-slate-300"
        >
          <TerminalSquare size={13} /> API 文档
        </a>
      </div>
    </aside>
  );

  return (
    <div className="flex min-h-screen">
      <div className="hidden lg:block">{sidebar}</div>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setMobileOpen(false)} />
          <div className="relative h-full w-[242px]">{sidebar}</div>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-line/60 bg-[#060a15]/80 px-4 backdrop-blur md:px-6">
          <div className="flex items-center gap-3">
            <button className="btn btn-ghost btn-sm lg:hidden" onClick={() => setMobileOpen(true)}>
              <Menu size={18} />
            </button>
            <div>
              <div className="text-[10px] uppercase tracking-[0.18em] text-slate-600">HIS Classification</div>
              <div className="text-sm font-medium text-slate-200">{title}</div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Link to="/runs/new" className="btn btn-sm hidden sm:inline-flex">
              <Plus size={14} />
              新建
            </Link>
            <div className="mono rounded-lg border border-line bg-panel2/60 px-2.5 py-1.5 text-[10px] text-slate-500">
              {system?.version || "0.1.0"}
            </div>
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1680px] flex-1 px-4 py-6 md:px-6 lg:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
