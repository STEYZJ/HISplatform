import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RiAddLine, RiBox3Line, RiRefreshLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { api, toast, uploadModelPackage } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Accordion, AccordionItem } from "@/components/base/accordion/accordion";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { FileUpload } from "@/components/base/file-upload/file-upload";
import { Modal, ModalBody, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { tagLabel } from "@/lib/tags";
import type { ModelInfo } from "@/types";

type ModelBaseGroup = { base: string; family: string; variants: ModelInfo[] };

function BaseModelCard({ group, canEdit, onTrain }: { group: ModelBaseGroup; canEdit: boolean; onTrain: (id: number) => void }) {
  const first = group.variants[0];
  const supported = new Set<string>();
  group.variants.forEach((variant) => variant.supported_datasets.forEach((dataset) => supported.add(dataset)));
  const allDatasets = supported.has("*");
  const runTotal = group.variants.reduce((sum, variant) => sum + (variant.run_count ?? 0), 0);
  const multiple = group.variants.length > 1;
  const [variantId, setVariantId] = useState(first.id);
  return (
    <Surface className="flex min-w-0 flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to={`/models/${multiple ? variantId : first.id}`} className="truncate text-title-3-semibold text-text-primary hover:text-accent-400">{group.base}</Link>
          <div className="truncate font-mono text-caption-2-regular text-text-tertiary">
            {first.slug}{multiple ? ` · ${group.variants.length} 个代码变体 · ${runTotal} 次实验` : ""}
          </div>
        </div>
        <StatusChip status={first.status} />
      </div>
      <p className="line-clamp-2 min-h-10 text-body-regular text-text-tertiary">{first.description || "暂无描述"}</p>
      <div className="flex flex-wrap gap-1.5">
        <Tag domain="model_code" value={first.code_availability} />
        <Chip color="neutral" variant="caption">{allDatasets ? "全部数据集" : `${supported.size} 数据集`}</Chip>
        {multiple && <Chip color="purple" variant="caption">{group.variants.length} 个代码变体</Chip>}
        {Boolean(first.capabilities?.per_epoch_metrics) && <Tag domain="capability" value="per_epoch_metrics" />}
        {Boolean(first.capabilities?.classification_map) && <Tag domain="capability" value="classification_map" />}
      </div>
      <div className="mt-auto flex items-end justify-between gap-2 pt-3">
        {multiple ? (
          <>
            <Select
              aria-label="代码变体"
              size="sm"
              selectedKey={String(variantId)}
              onSelectionChange={(key) => setVariantId(Number(key))}
              className="min-w-0 flex-1"
            >
              {group.variants.map((variant) => (
                <SelectItem key={variant.id} id={String(variant.id)}>
                  {variant.name}{variant.variant_label ? ` · ${variant.variant_label}` : ""}
                </SelectItem>
              ))}
            </Select>
            {canEdit && <Button size="small" variant="secondary" onClick={() => onTrain(variantId)}>新建实验</Button>}
          </>
        ) : (
          <>
            <span className="text-caption-1-medium text-text-tertiary">{runTotal} 次实验 · {first.param_schema?.length ?? 0} 个参数</span>
            {canEdit && <Button size="small" variant="secondary" onClick={() => onTrain(first.id)}>新建实验</Button>}
          </>
        )}
      </div>
    </Surface>
  );
}

export default function ModelsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { canEdit } = useAuth();
  const [query, setQuery] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const models = useMemo(
    () => (data || []).filter((item) => `${item.name} ${item.slug} ${item.family} ${item.base_model} ${item.variant_label}`.toLowerCase().includes(query.toLowerCase())),
    [data, query],
  );
  const baseGroups = useMemo(() => {
    const map = new Map<string, ModelBaseGroup>();
    models.forEach((item) => {
      const base = item.base_model || item.name;
      const key = `${item.family}::${base}`;
      const group = map.get(key) || { base, family: item.family, variants: [] };
      group.variants.push(item);
      map.set(key, group);
    });
    return [...map.values()].sort((a, b) => a.base.localeCompare(b.base));
  }, [models]);
  const groups = useMemo(() => {
    const map = new Map<string, ModelBaseGroup[]>();
    baseGroups.forEach((group) => map.set(group.family, [...(map.get(group.family) || []), group]));
    return [...map.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [baseGroups]);

  const sync = async () => {
    setSyncing(true);
    try {
      await api.syncModels();
      toast("模型库已同步");
      queryClient.invalidateQueries();
    } catch (error) {
      toast(`同步失败：${(error as Error).message}`);
    } finally {
      setSyncing(false);
    }
  };

  return (
    <AppFrame
      title="模型库"
      eyebrow="模型库"
      actions={canEdit ? (
        <>
          <Button variant="secondary" leadingIcon={RiUploadCloud2Line} onClick={() => setImportOpen(true)}>导入模型包</Button>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={sync} disabled={syncing}>{syncing ? "同步中…" : "同步模型库"}</Button>
          <Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button>
        </>
      ) : undefined}
    >
      <Surface className="flex flex-wrap items-end gap-3">
        <Input aria-label="搜索模型" placeholder="搜索模型名称、family、slug 或变体" className="min-w-[260px] flex-1" value={query} onChange={setQuery} leadingIcon={RiSearchLine} />
        <span className="ms-auto text-body-regular text-text-tertiary">
          <span className="font-mono text-text-primary">{baseGroups.length}</span> 个基模型 ·{" "}
          <span className="font-mono text-text-primary">{models.length}</span> 个代码变体 · {groups.length} 个家族
        </span>
      </Surface>

      {isLoading ? <Surface><div className="py-16 text-center text-text-tertiary">加载模型库…</div></Surface> : groups.length ? groups.map(([family, items]) => (
        <Accordion key={family} variant="divided" defaultExpandedKeys={[family]}>
          <AccordionItem
            id={family}
            headingLevel={2}
            title={(
              <span className="flex w-full items-center justify-between gap-3">
                <span>{tagLabel("model_family", family)}</span>
                <span className="text-caption-1-medium text-text-tertiary">{items.length} 个基模型</span>
              </span>
            )}
          >
            <div className="grid gap-4 pt-1 md:grid-cols-2 xl:grid-cols-3">
              {items.map((group) => (
                <BaseModelCard
                  key={`${group.family}-${group.base}`}
                  group={group}
                  canEdit={canEdit}
                  onTrain={(id) => navigate(`/runs/new?model_id=${id}`)}
                />
              ))}
            </div>
          </AccordionItem>
        </Accordion>
      )) : (
        <EmptyState icon={<RiBox3Line className="size-6" />} title="模型库为空" description="同步模型库以加载原生模型和 adapters。" action={canEdit ? <Button onClick={sync}>同步模型库</Button> : undefined} />
      )}

      <Modal isOpen={importOpen} onOpenChange={(open) => { if (!open) setImportOpen(false); }}>
        <ModalHeader title="导入模型包" description="zip 内需要 adapter.yaml 和模型代码；平台会安全解压并登记为外部适配器。" />
        <ModalBody>
          <FileUpload
            allowedExtensions={["zip"]}
            maxBytes={1024 * 1024 * 1024}
            onUploadComplete={async (file) => {
              try {
                const model = await uploadModelPackage(file);
                toast(`模型已导入：${model.name}`);
                setImportOpen(false);
                queryClient.invalidateQueries({ queryKey: ["models"] });
              } catch (error) {
                toast(`导入失败：${(error as Error).message}`);
              }
            }}
          />
        </ModalBody>
      </Modal>
    </AppFrame>
  );
}
