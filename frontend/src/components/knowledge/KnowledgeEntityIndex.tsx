import { useMemo, useState } from "react";
import { RiSearchLine } from "@remixicon/react";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState } from "@/src/components/ui";
import { KNOWLEDGE_TYPE_META, KNOWLEDGE_TYPES, shortLabel } from "@/src/components/knowledge/meta";
import type { KnowledgeGraph, KnowledgeNode, KnowledgeNodeType } from "@/types";

const PAGE_SIZE = 25;

export function KnowledgeEntityIndex({
  graph,
  onSelect,
}: {
  graph: KnowledgeGraph;
  onSelect: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [type, setType] = useState<KnowledgeNodeType | "all">("all");
  const filterKey = `${query.trim().toLowerCase()}\u0001${type}`;
  const [pageState, setPageState] = useState({ key: "", page: 0 });
  const page = pageState.key === filterKey ? pageState.page : 0;
  const setPage = (value: number) => setPageState({ key: filterKey, page: value });

  const paperAdjacency = useMemo(() => {
    const nodeMap = new Map(graph.nodes.map((node) => [node.id, node]));
    const map = new Map<string, KnowledgeNode[]>();
    for (const edge of graph.edges) {
      const source = nodeMap.get(edge.source);
      const target = nodeMap.get(edge.target);
      if (!source || !target) continue;
      if (source.type === "paper" && target.type !== "paper") {
        const list = map.get(target.id) ?? [];
        list.push(source);
        map.set(target.id, list);
      }
      if (target.type === "paper" && source.type !== "paper") {
        const list = map.get(source.id) ?? [];
        list.push(target);
        map.set(source.id, list);
      }
    }
    return map;
  }, [graph.nodes, graph.edges]);

  const entities = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return graph.nodes
      .filter((node) => type === "all" || node.type === type)
      .filter((node) => !keyword || node.label.toLowerCase().includes(keyword))
      .sort((a, b) => b.weight - a.weight || a.label.localeCompare(b.label));
  }, [graph.nodes, query, type]);

  const pageCount = Math.max(1, Math.ceil(entities.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const rows = entities.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <Input
          aria-label="搜索知识库实体"
          placeholder="搜索论文、作者、期刊、关键词…"
          className="min-w-[240px] flex-1"
          value={query}
          onChange={(value) => { setQuery(value); setPage(0); }}
          leadingIcon={RiSearchLine}
        />
        <Select
          label="实体类型"
          selectedKey={type}
          onSelectionChange={(key) => { setType(String(key) as KnowledgeNodeType | "all"); setPage(0); }}
          className="w-full sm:w-[160px]"
        >
          <SelectItem id="all">全部类型</SelectItem>
          {KNOWLEDGE_TYPES.map((item) => (
            <SelectItem key={item} id={item}>{KNOWLEDGE_TYPE_META[item].label}</SelectItem>
          ))}
        </Select>
        <span className="ms-auto text-body-regular text-text-tertiary">
          <span className="font-mono text-text-primary">{entities.length}</span> 个实体
        </span>
      </div>

      {rows.length ? (
        <Table aria-label="知识库实体" containerClassName="w-full">
          <TableHeader>
            <TableColumn>类型</TableColumn>
            <TableColumn isRowHeader>名称</TableColumn>
            <TableColumn className="text-right">关联数</TableColumn>
            <TableColumn>关联论文</TableColumn>
          </TableHeader>
          <TableBody>
            {rows.map((node) => {
              const papers = paperAdjacency.get(node.id) ?? [];
              const meta = KNOWLEDGE_TYPE_META[node.type];
              return (
                <TableRow key={node.id} id={node.id}>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 text-caption-1-medium text-text-secondary">
                      <span className="size-2 rounded-full" style={{ background: meta.color }} />
                      {meta.label}
                    </span>
                  </TableCell>
                  <TableCell>
                    <button
                      type="button"
                      onClick={() => onSelect(node.id)}
                      className="max-w-[420px] truncate text-left text-body-medium text-text-primary hover:text-accent-400"
                      title={node.label}
                    >
                      {node.label}
                    </button>
                  </TableCell>
                  <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">
                    {node.weight}
                  </TableCell>
                  <TableCell>
                    {papers.length ? (
                      <span className="block max-w-[360px] truncate text-caption-1-medium text-text-tertiary">
                        {shortLabel(papers[0].label, 48)}
                        {papers.length > 1 ? ` 等 ${papers.length} 篇` : ""}
                      </span>
                    ) : node.type === "paper" ? (
                      <span className="block max-w-[360px] truncate text-caption-1-medium text-text-tertiary">
                        {node.meta.venue || "未填写期刊"} · {node.meta.year || "—"}
                      </span>
                    ) : (
                      <span className="text-caption-1-medium text-text-tertiary">—</span>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      ) : (
        <EmptyState title="没有匹配的实体" description="换一个关键词或实体类型。" />
      )}

      {entities.length > PAGE_SIZE && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-caption-1-medium text-text-tertiary">
            第 {currentPage * PAGE_SIZE + 1}–{Math.min((currentPage + 1) * PAGE_SIZE, entities.length)} 个，共 {entities.length} 个实体
          </span>
          <Pagination
            page={currentPage + 1}
            totalPages={pageCount}
            onChange={(next) => setPage(next - 1)}
            previousLabel="上一页"
            nextLabel="下一页"
            aria-label="知识库实体分页"
          />
        </div>
      )}
    </div>
  );
}
