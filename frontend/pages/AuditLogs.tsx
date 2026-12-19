import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate } from "react-router-dom";
import { RiFileListLine, RiRefreshLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, ErrorState, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { formatDateTime } from "@/lib/format";

const PAGE_SIZE = 100;

export default function AuditLogsPage() {
  const { isAdmin } = useAuth();
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const [result, setResult] = useState("");
  const [page, setPage] = useState(0);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["audit-logs", q, method, result, page],
    queryFn: () => api.auditLogs({
      q: q || undefined,
      method: method || undefined,
      result: result || undefined,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    enabled: isAdmin,
  });

  if (!isAdmin) return <Navigate to="/" replace />;

  const logs = data?.items || [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const reset = () => {
    setQ("");
    setMethod("");
    setResult("");
    setPage(0);
  };

  return (
    <AppFrame title="操作日志" eyebrow="审计">
      <Surface className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <Input
            label="搜索"
            placeholder="用户、路径、资源或详情"
            className="min-w-[260px] flex-1"
            value={q}
            onChange={(value) => { setQ(value); setPage(0); }}
            leadingIcon={RiSearchLine}
          />
          <Select
            label="方法"
            selectedKey={method || "all"}
            onSelectionChange={(key) => { setMethod(String(key) === "all" ? "" : String(key)); setPage(0); }}
            className="w-full sm:w-[150px]"
          >
            <SelectItem id="all">全部方法</SelectItem>
            <SelectItem id="GET">GET</SelectItem>
            <SelectItem id="POST">POST</SelectItem>
            <SelectItem id="PUT">PUT</SelectItem>
            <SelectItem id="PATCH">PATCH</SelectItem>
            <SelectItem id="DELETE">DELETE</SelectItem>
          </Select>
          <Select
            label="结果"
            selectedKey={result || "all"}
            onSelectionChange={(key) => { setResult(String(key) === "all" ? "" : String(key)); setPage(0); }}
            className="w-full sm:w-[150px]"
          >
            <SelectItem id="all">全部结果</SelectItem>
            <SelectItem id="success">成功</SelectItem>
            <SelectItem id="failed">失败</SelectItem>
          </Select>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={reset}>重置筛选</Button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 text-body-regular text-text-tertiary">
          <span>{q || method || result ? "筛选结果" : "全部操作"}</span>
          <span><span className="font-mono text-text-primary">{total}</span> 条记录</span>
        </div>
      </Surface>

      <Surface>
        {isError ? (
          <ErrorState title="加载操作日志失败" error={error} onRetry={() => refetch()} />
        ) : isLoading ? <div className="py-16 text-center text-text-tertiary">加载操作日志…</div> : logs.length ? (
          <>
            <Table aria-label="操作日志" size="sm" containerClassName="w-full">
              <TableHeader>
                <TableColumn isRowHeader>时间</TableColumn>
                <TableColumn>用户</TableColumn>
                <TableColumn>方法</TableColumn>
                <TableColumn>路径</TableColumn>
                <TableColumn>结果</TableColumn>
                <TableColumn>IP</TableColumn>
                <TableColumn className="text-right">耗时</TableColumn>
              </TableHeader>
              <TableBody>
                {logs.map((log) => {
                  const success = log.status_code != null && log.status_code < 400;
                  return (
                    <TableRow key={log.id} id={String(log.id)}>
                      <TableCell className="whitespace-nowrap text-caption-1-medium text-text-tertiary">
                        {formatDateTime(log.created_at)}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-0.5">
                          <span className="text-body-regular text-text-secondary">
                            {log.actor_username ? `@${log.actor_username}` : "—"}
                          </span>
                          {log.actor_role && <Tag domain="user_role" value={log.actor_role} className="self-start" />}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Tag domain="http_method" value={log.method} />
                      </TableCell>
                      <TableCell>
                        <span className="block max-w-[360px] truncate font-mono text-caption-1-medium text-text-secondary" title={log.path}>
                          {log.path || log.message || "—"}
                        </span>
                        {log.detail && <span className="block max-w-[360px] truncate text-caption-2-regular text-text-tertiary">{log.detail}</span>}
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <Tag domain="audit_result" value={success ? "success" : "failed"} />
                          <span className="font-mono text-caption-1-medium text-text-tertiary">{log.status_code ?? "—"}</span>
                        </div>
                      </TableCell>
                      <TableCell className="font-mono text-caption-1-medium text-text-tertiary">{log.ip_address || "—"}</TableCell>
                      <TableCell className="text-right font-mono text-caption-1-medium text-text-tertiary">
                        {log.duration_ms != null ? `${log.duration_ms} ms` : "—"}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 pt-3">
              <span className="text-caption-1-medium text-text-tertiary">
                第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, total)} 条，共 {total} 条
              </span>
              <div className="flex items-center gap-2">
                <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
                <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {pageCount}</span>
                <Button size="small" variant="secondary" disabled={page + 1 >= pageCount} onClick={() => setPage((value) => value + 1)}>下一页</Button>
              </div>
            </div>
          </>
        ) : (
          <EmptyState icon={<RiFileListLine className="size-6" />} title="暂无操作日志" description="用户登录和写操作会自动记录在这里。" />
        )}
      </Surface>
    </AppFrame>
  );
}
