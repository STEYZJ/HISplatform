import { RiRefreshLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { formatDateTime } from "@/lib/format";
import type { ComparisonSummary } from "@/types";

const EXPORT_FORMATS = [
  { key: "json", label: "JSON" },
  { key: "csv", label: "CSV" },
  { key: "markdown", label: "Markdown" },
] as const;

export function SavedComparisonsPanel({
  items,
  loading,
  error,
  activeId,
  onRetry,
  onView,
  onDelete,
}: {
  items: ComparisonSummary[];
  loading: boolean;
  error: unknown;
  activeId?: number | null;
  onRetry: () => void;
  onView: (id: number) => void;
  onDelete: (item: ComparisonSummary) => void;
}) {
  return (
    <Surface>
      <SectionHeader
        title="已保存的对比"
        subtitle={items.length ? `${items.length} 个已保存对比` : "保存当前对比后，可随时重新查看或导出"}
        actions={(
          <Button
            size="small"
            variant="secondary"
            leadingIcon={RiRefreshLine}
            onClick={onRetry}
            disabled={loading}
          >
            刷新
          </Button>
        )}
      />
      <div className="mt-3">
        {error ? (
          <ErrorState title="加载已保存对比失败" error={error} onRetry={onRetry} className="min-h-[180px]" />
        ) : loading ? (
          <div className="py-10 text-center text-body-regular text-text-tertiary">加载已保存对比…</div>
        ) : items.length ? (
          <Table aria-label="已保存的对比" size="sm" containerClassName="w-full overflow-auto">
            <TableHeader>
              <TableColumn isRowHeader>名称</TableColumn>
              <TableColumn>来源</TableColumn>
              <TableColumn>备注</TableColumn>
              <TableColumn>保存时间</TableColumn>
              <TableColumn>操作</TableColumn>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.id} id={String(item.id)}>
                  <TableCell>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-body-medium text-text-primary">{item.name}</span>
                      {activeId === item.id && (
                        <span className="rounded-md bg-accent-500/15 px-1.5 py-0.5 text-caption-2-medium text-accent-400">当前查看</span>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-caption-1-medium text-text-secondary">
                    {item.run_ids?.length || 0} 实验 · {item.group_ids?.length || 0} 组
                  </TableCell>
                  <TableCell className="max-w-[220px]">
                    <span className="block truncate text-caption-1-medium text-text-secondary" title={item.notes || ""}>
                      {item.notes || "—"}
                    </span>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-caption-1-medium text-text-tertiary">
                    {formatDateTime(item.created_at)}
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap items-center gap-1">
                      <Button
                        size="xs"
                        variant={activeId === item.id ? "primary" : "secondary"}
                        onClick={() => onView(item.id)}
                      >
                        查看
                      </Button>
                      {EXPORT_FORMATS.map((format) => (
                        <ButtonLink
                          key={format.key}
                          size="xs"
                          variant="secondary"
                          href={api.comparisonExportUrl(item.id, format.key)}
                          download
                          aria-label={`导出对比 ${item.name} 为 ${format.label}`}
                        >
                          {format.label}
                        </ButtonLink>
                      ))}
                      <Button
                        size="xs"
                        variant="danger"
                        onClick={() => onDelete(item)}
                        aria-label={`删除对比 ${item.name}`}
                      >
                        删除
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <EmptyState
            title="还没有保存的对比"
            description="完成一次对比后，填写名称与备注即可保存，并支持导出 JSON / CSV / Markdown。"
            className="min-h-[160px]"
          />
        )}
      </div>
    </Surface>
  );
}
