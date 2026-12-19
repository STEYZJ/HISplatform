import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RiDownload2Line, RiRefreshLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Tab, TabList, TabPanel, Tabs } from "@/components/base/tabs/tabs";
import { ErrorState, SectionHeader, Surface } from "@/src/components/ui";
import { KnowledgeDetails } from "@/src/components/knowledge/KnowledgeDetails";
import { KnowledgeEntityIndex } from "@/src/components/knowledge/KnowledgeEntityIndex";
import { KnowledgeGraphCanvas } from "@/src/components/knowledge/KnowledgeGraphCanvas";
import { KNOWLEDGE_TYPES, KNOWLEDGE_TYPE_META } from "@/src/components/knowledge/meta";
import { formatDateTime } from "@/lib/format";
import type { KnowledgeNodeType } from "@/types";

const GRAPH_HEIGHT = "h-[calc(100dvh-360px)] min-h-[520px] max-h-[860px]";

export default function KnowledgePage() {
  const [view, setView] = useState<"graph" | "index">("graph");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [visibleTypes, setVisibleTypes] = useState<Set<KnowledgeNodeType>>(
    () => new Set(KNOWLEDGE_TYPES),
  );

  const { data, isLoading, isError, error, isFetching, refetch } = useQuery({
    queryKey: ["knowledge-graph"],
    queryFn: api.knowledgeGraph,
    staleTime: 0,
    refetchInterval: 15_000,
    refetchOnWindowFocus: true,
  });

  const counts = useMemo<Record<KnowledgeNodeType, number>>(() => ({
    paper: data?.stats.papers ?? 0,
    author: data?.stats.authors ?? 0,
    venue: data?.stats.venues ?? 0,
    tag: data?.stats.tags ?? 0,
    keyword: data?.stats.keywords ?? 0,
    year: data?.stats.years ?? 0,
    partition: data?.stats.partitions ?? 0,
  }), [data]);

  const selected = selectedId && data?.nodes.some((node) => node.id === selectedId)
    ? selectedId
    : null;

  const toggleType = (type: KnowledgeNodeType, checked: boolean) => {
    setVisibleTypes((current) => {
      const next = new Set(current);
      if (checked) next.add(type);
      else next.delete(type);
      return next;
    });
  };

  const selectEntity = (id: string) => {
    setSelectedId(id);
    setView("graph");
  };

  return (
    <AppFrame
      title="知识库"
      eyebrow="论文库"
      actions={(
        <>
          <ButtonLink
            href="/api/knowledge/obsidian"
            variant="secondary"
            leadingIcon={RiDownload2Line}
          >
            导出 Obsidian 库
          </ButtonLink>
          <Button
            variant="secondary"
            leadingIcon={RiRefreshLine}
            onClick={() => refetch()}
            disabled={isFetching}
          >
            {isFetching ? "更新中…" : "刷新图谱"}
          </Button>
        </>
      )}
    >
      {isError ? (
        <Surface>
          <ErrorState title="知识图谱加载失败" error={error} onRetry={() => refetch()} />
        </Surface>
      ) : isLoading ? (
        <Surface>
          <div className="flex flex-col items-center gap-2 py-20 text-center">
            <div className="text-body-large-medium text-text-primary">正在构建知识图谱…</div>
            <p className="max-w-md text-body-regular text-text-tertiary">
              平台正在从论文、作者、期刊、标签和正文关键词生成实体关系；首次构建需要几秒，之后会使用缓存并在论文变化时自动更新。
            </p>
          </div>
        </Surface>
      ) : !data ? (
        <Surface>
          <ErrorState title="知识图谱加载失败" onRetry={() => refetch()} />
        </Surface>
      ) : (
        <>
          <Surface className="flex flex-col gap-3">
            <SectionHeader
              title="论文知识图谱"
              subtitle={`${data.stats.nodes} 个节点 · ${data.stats.edges} 条关系 · 最后构建 ${formatDateTime(data.updated_at)} · 每 15 秒自动检查更新`}
              actions={(
                <Button
                  size="small"
                  variant="secondary"
                  onClick={() => setVisibleTypes(new Set(KNOWLEDGE_TYPES))}
                >
                  全部显示
                </Button>
              )}
            />
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {KNOWLEDGE_TYPES.map((type) => {
                const meta = KNOWLEDGE_TYPE_META[type];
                return (
                  <Checkbox
                    key={type}
                    size="sm"
                    isSelected={visibleTypes.has(type)}
                    onChange={(checked) => toggleType(type, checked)}
                  >
                    <span className="flex items-center gap-1.5">
                      <span className="size-2.5 rounded-full" style={{ background: meta.color }} />
                      <span>{meta.label}</span>
                      <span className="font-mono text-caption-2-regular text-text-tertiary">
                        {counts[type]}
                      </span>
                    </span>
                  </Checkbox>
                );
              })}
            </div>
            <p className="text-caption-1-medium text-text-tertiary">
              可导出为 Markdown + wikilink 仓库；在 Obsidian 中「打开文件夹作为仓库」即可看到同源的论文—作者—期刊—关键词图谱。
            </p>
          </Surface>

          <Tabs selectedKey={view} onSelectionChange={(key) => setView(key as "graph" | "index")}>
            <TabList aria-label="知识库视图">
              <Tab id="graph">知识图谱</Tab>
              <Tab id="index">实体索引</Tab>
            </TabList>

            <TabPanel id="graph" className="flex flex-col gap-4">
              <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
                <Surface className="overflow-hidden p-0">
                  <div className={GRAPH_HEIGHT}>
                    <KnowledgeGraphCanvas
                      graph={data}
                      visibleTypes={visibleTypes}
                      selectedId={selected}
                      onSelect={setSelectedId}
                    />
                  </div>
                </Surface>
                <Surface className={`overflow-y-auto ${GRAPH_HEIGHT}`}>
                  <KnowledgeDetails graph={data} selectedId={selected} onSelect={setSelectedId} />
                </Surface>
              </div>
            </TabPanel>

            <TabPanel id="index">
              <Surface>
                <KnowledgeEntityIndex graph={data} onSelect={selectEntity} />
              </Surface>
            </TabPanel>
          </Tabs>
        </>
      )}
    </AppFrame>
  );
}
