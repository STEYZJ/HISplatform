import { useQuery } from "@tanstack/react-query";
import {
  Boxes,
  Cpu,
  Database,
  FlaskConical,
  GitCompareArrows,
  LayoutDashboard,
  Menu,
  PackageOpen,
  Plus,
  Settings,
  TerminalSquare,
} from "lucide-react";
import { useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { cn } from "../lib/format";

type NavItem = { to: string; label: string; icon: typeof LayoutDashboard; end?: boolean };

const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "工作区",
    items: [
      { to: "/", label: "仪表盘", icon: LayoutDashboard, end: true },
      { to: "/runs", label: "实验", icon: FlaskConical },
      { to: "/datasets", label: "数据集", icon: Database },
    ],
  },
  {
    label: "模型",
    items: [
      { to: "/models", label: "模型库", icon: Boxes },
      { to: "/model-assets", label: "模型资产", icon: PackageOpen },
    ],
  },
  {
    label: "分析",
    items: [
      { to: "/compare", label: "对比中心", icon: GitCompareArrows },
      { to: "/settings", label: "系统设置", icon: Settings },
    ],
  },
];

const TITLES: Record<string, string> = {
  "/": "仪表盘",
  "/runs": "实验",
  "/runs/new": "新建实验",
  "/datasets": "数据集",
  "/models": "模型库",
  "/model-assets": "模型资产",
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
    (path.startsWith("/runs/")
      ? "实验详情"
      : path.startsWith("/datasets/")
        ? "数据集详情"
        : path.startsWith("/models/")
          ? "模型详情"
          : path.startsWith("/groups/")
            ? "实验组"
            : "HIS Platform");
  const store = system?.storage?.backend;
  const gpus = system?.gpus || [];

  const sidebar = (
    <aside className="flex h-full w-[252px] flex-col border-r border-line/70 bg-[#080d19]">
      <div className="flex h-16 items-center gap-3 px-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-mint to-cyan text-[12px] font-black tracking-tight text-slate-950 shadow-lg shadow-cyan/10">
          HIS
        </div>
        <div className="min-w-0">
          <div className="truncate text-[13px] font-semibold tracking-tight text-white">HIS Platform</div>
          <div className="text-[9px] uppercase tracking-[0.18em] text-slate-500">classification lab</div>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 pb-4">
        <Link
          to="/runs/new"
          onClick={() => setMobileOpen(false)}
          className="btn btn-primary mb-5 w-full justify-start px-3"
        >
          <Plus size={15} /> 新建实验
        </Link>
        {NAV_GROUPS.map((group) => (
          <div key={group.label} className="mb-4 last:mb-0">
            <div className="mb-1.5 px-3 text-[9px] font-semibold uppercase tracking-[0.18em] text-slate-600">
              {group.label}
            </div>
            <div className="space-y-0.5">
              {group.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  onClick={() => setMobileOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      "relative flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] transition",
                      isActive
                        ? "bg-cyan/10 text-cyan-100"
                        : "text-slate-400 hover:bg-panel2/70 hover:text-slate-100",
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      {isActive && <span className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-cyan" />}
                      <item.icon size={16} className={isActive ? "text-cyan-300" : ""} />
                      {item.label}
                    </>
                  )}
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>

      <div className="space-y-2 border-t border-line/60 p-3">
        <div className="surface-muted p-2.5">
          <div className="flex items-center justify-between text-[10px] text-slate-500">
            <span>对象存储</span>
            <span className={cn("h-1.5 w-1.5 rounded-full", store?.ready ? "bg-mint" : "bg-rose-400")} />
          </div>
          <div className="mt-0.5 truncate text-[11px] text-slate-300">{store?.backend || "connecting"}</div>
        </div>
        <div className="surface-muted p-2.5">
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
          <div className="absolute inset-0 bg-black/65" onClick={() => setMobileOpen(false)} />
          <div className="relative h-full w-[252px]">{sidebar}</div>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-line/60 bg-[#060a15]/85 backdrop-blur-xl">
          <div className="page-shell flex h-16 items-center justify-between px-4 md:px-6 lg:px-8">
            <div className="flex items-center gap-3">
              <button className="btn btn-ghost btn-sm lg:hidden" aria-label="打开导航" onClick={() => setMobileOpen(true)}>
                <Menu size={18} />
              </button>
              <div>
                <div className="flex items-center gap-1.5 text-[9px] uppercase tracking-[0.2em] text-slate-600">
                  <span>HIS Platform</span>
                  <span className="text-slate-700">/</span>
                  <span className="text-slate-500">workspace</span>
                </div>
                <div className="mt-0.5 text-[13px] font-medium text-slate-200">{title}</div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <div className="hidden items-center gap-1.5 rounded-lg border border-line/70 bg-panel2/50 px-2.5 py-1.5 text-[10px] text-slate-400 sm:flex">
                <span className={cn("h-1.5 w-1.5 rounded-full", store?.ready ? "bg-mint" : "bg-rose-400")} />
                {store?.backend || "storage"}
              </div>
              <div className="hidden items-center gap-1.5 rounded-lg border border-line/70 bg-panel2/50 px-2.5 py-1.5 text-[10px] text-slate-400 md:flex">
                <Cpu size={11} /> {gpus.length} GPU
              </div>
              <Link to="/runs/new" className="btn btn-sm btn-primary">
                <Plus size={14} />
                <span className="hidden sm:inline">新建</span>
              </Link>
              <div className="mono rounded-lg border border-line/70 bg-panel2/50 px-2 py-1.5 text-[9px] text-slate-500">
                v{system?.version || "0.1.0"}
              </div>
            </div>
          </div>
        </header>
        <main className="page-shell flex-1 px-4 py-6 md:px-6 lg:px-8 lg:py-8">
          <Outlet />
        </main>
        <footer className="page-shell px-4 pb-5 pt-2 text-center text-[10px] text-slate-700 md:px-6 lg:px-8">
          HISplatform · local-first hyperspectral classification experiment platform
        </footer>
      </div>
    </div>
  );
}
