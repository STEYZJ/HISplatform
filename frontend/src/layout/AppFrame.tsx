import type { ReactNode } from "react";
import { useState } from "react";
import { useLocation } from "react-router-dom";
import {
  RiBarChart2Line,
  RiBookOpenLine,
  RiBox3Line,
  RiCloseLine,
  RiContrastLine,
  RiDashboardLine,
  RiDatabase2Line,
  RiFlaskLine,
  RiMenuLine,
  RiNodeTree,
  RiPlayListLine,
  RiRobot2Line,
} from "@remixicon/react";
import { DashboardSidebar, type DashboardNavItem } from "@/components/application/dashboard/dashboard-sidebar";
import { Avatar } from "@/components/base/avatar/avatar";
import { Breadcrumb, BreadcrumbItem } from "@/components/base/breadcrumb/breadcrumb";
import { IconButton } from "@/components/base/buttons/icon-button";
import { cx } from "@/utils/cx";

const NAV: DashboardNavItem[] = [
  { key: "dashboard", label: "仪表盘", icon: RiDashboardLine, href: "/" },
  { key: "runs", label: "实验记录", icon: RiFlaskLine, href: "/runs" },
  { key: "benchmark", label: "基准矩阵", icon: RiBarChart2Line, href: "/benchmark" },
  { key: "datasets", label: "数据集", icon: RiDatabase2Line, href: "/datasets" },
  { key: "models", label: "模型库", icon: RiBox3Line, href: "/models" },
  { key: "assets", label: "模型资产", icon: RiContrastLine, href: "/model-assets" },
  { key: "papers", label: "论文库", icon: RiBookOpenLine, href: "/papers" },
  { key: "knowledge", label: "知识库", icon: RiNodeTree, href: "/knowledge" },
  { key: "agent", label: "智能体", icon: RiRobot2Line, href: "/agent" },
  { key: "compare", label: "对比中心", icon: RiPlayListLine, href: "/compare" },
];

function selectedKey(path: string): string {
  if (path === "/") return "dashboard";
  if (path.startsWith("/runs")) return "runs";
  if (path.startsWith("/benchmark")) return "benchmark";
  if (path.startsWith("/datasets")) return "datasets";
  if (path.startsWith("/models") || path.startsWith("/model-assets")) {
    return path.startsWith("/model-assets") ? "assets" : "models";
  }
  if (path.startsWith("/compare")) return "compare";
  if (path.startsWith("/papers")) return "papers";
  if (path.startsWith("/knowledge")) return "knowledge";
  if (path.startsWith("/agent")) return "agent";
  if (path.startsWith("/settings")) return "settings";
  return "";
}

export function AppFrame({
  title,
  eyebrow,
  actions,
  children,
  rail,
}: {
  title: string;
  eyebrow?: string;
  actions?: ReactNode;
  children: ReactNode;
  rail?: ReactNode;
}) {
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const selected = selectedKey(location.pathname);

  return (
    <div className="relative flex h-dvh w-full gap-4 overflow-hidden bg-background-full p-3">
      <DashboardSidebar items={NAV} selected={selected} className="hidden lg:flex" />
      {open && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <button
            type="button"
            aria-label="关闭导航"
            className="absolute inset-0 cursor-pointer bg-black/40"
            onClick={() => setOpen(false)}
          />
          <div className="relative flex h-full p-3">
            <DashboardSidebar mobile items={NAV} selected={selected} onClose={() => setOpen(false)} className="flex" />
          </div>
        </div>
      )}

      <main className="relative flex min-h-0 min-w-0 flex-1 justify-center overflow-x-hidden overflow-y-auto bg-background-full sm:pt-3">
        <div className="flex w-full max-w-[1300px] flex-col gap-4 pb-6">
          <header className="flex w-full flex-col gap-2">
            <Breadcrumb>
              <BreadcrumbItem href="/">
                <Avatar size="xs" color="blue" initials="H" />
                HIS Platform
              </BreadcrumbItem>
              <BreadcrumbItem current>{eyebrow || title}</BreadcrumbItem>
            </Breadcrumb>
            <div className="flex w-full flex-wrap items-end justify-between gap-3">
              <div className="flex min-w-0 items-center gap-1.5">
                <IconButton
                  icon={open ? RiCloseLine : RiMenuLine}
                  aria-label="打开导航"
                  className="lg:hidden"
                  onClick={() => setOpen((value) => !value)}
                />
                <h1 className="px-1 text-title-2-medium whitespace-nowrap text-text-primary">
                  {title}
                </h1>
              </div>
              <div className="flex flex-wrap items-center justify-end gap-2.5">{actions}</div>
            </div>
          </header>
          <div className={cx("flex w-full flex-col gap-4", rail ? "xl:flex-row xl:items-start" : "")}>
            <div className="flex min-w-0 flex-1 flex-col gap-4">{children}</div>
            {rail}
          </div>
        </div>
      </main>
    </div>
  );
}
