import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RiAddLine, RiBox3Line, RiRefreshLine, RiSearchLine, RiStethoscopeLine, RiUploadCloud2Line } from "@remixicon/react";
import { api, MAX_UPLOAD_BYTES, toast, uploadModelPackage } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Accordion, AccordionItem } from "@/components/base/accordion/accordion";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { FileUpload } from "@/components/base/file-upload/file-upload";
import { Modal, ModalBody, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState, ErrorState, StatusChip, Surface } from "@/src/components/ui";
import { ModelDoctorDialog } from "@/src/components/models/ModelDoctorDialog";
import { Tag } from "@/src/components/Tag";
import { tagLabel } from "@/lib/tags";
import type { ModelDoctorResult, ModelInfo } from "@/types";

type ModelBaseGroup = { base: string; family: string; variants: ModelInfo[] };

function primaryPaper(model: ModelInfo) {
  return model.literature?.[0];
}

function BaseModelCard({
  group,
  canEdit,
  onTrain,
  onDoctor,
  doctorBusyId,
}: {
  group: ModelBaseGroup;
  canEdit: boolean;
  onTrain: (id: number) => void;
  onDoctor: (model: ModelInfo) => void;
  doctorBusyId: number | null;
}) {
  const first = group.variants[0];
  const paper = primaryPaper(first);
  const supported = new Set<string>();
  group.variants.forEach((variant) => variant.supported_datasets.forEach((dataset) => supported.add(dataset)));
  const allDatasets = supported.has("*");
  const runTotal = group.variants.reduce((sum, variant) => sum + (variant.run_count ?? 0), 0);
  const multiple = group.variants.length > 1;
  const [variantId, setVariantId] = useState(first.id);
  const selectedVariant = group.variants.find((item) => item.id === variantId) ?? first;
  return (
    <Surface className="flex min-w-0 flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to={`/models/${multiple ? variantId : first.id}`} className="truncate text-title-3-semibold text-text-primary hover:text-accent-400">{group.base}</Link>
          <div className="truncate font-mono text-caption-2-regular text-text-tertiary">
            {first.slug}{multiple ? ` · ${group.variants.length} 个代码变体 · ${runTotal} 次实验` : ""}
          </div>
        </div>
        <StatusChip domain="model_status" status={first.status} />
      </div>
      <p className="line-clamp-2 min-h-10 text-body-regular text-text-tertiary">{first.description || "暂无描述"}</p>
      <div
        className="flex items-center gap-2 text-caption-1-medium text-text-tertiary"
        title={paper ? `${paper.venue || "期刊未知"} · ${paper.year || "年份未知"}` : "期刊信息待补充"}
      >
        <span className="truncate">{paper?.venue || "期刊信息待补充"}</span>
        {paper?.year ? <span className="shrink-0">· {paper.year}</span> : null}
      </div>
      <div className="flex flex-wrap gap-1.5">
        <Tag domain="model_code" value={first.code_availability} />
        <Chip color="neutral" variant="caption">{allDatasets ? "全部数据集" : `${supported.size} 数据集`}</Chip>
        {multiple && <Chip color="purple" variant="caption">{group.variants.length} 个代码变体</Chip>}
        {Boolean(first.capabilities?.per_epoch_metrics) && <Tag domain="capability" value="per_epoch_metrics" />}
        {Boolean(first.capabilities?.classification_map) && <Tag domain="capability" value="classification_map" />}
      </div>
      <div className="mt-auto flex flex-wrap items-end justify-between gap-2 pt-3">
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
            {canEdit && (
              <div className="flex shrink-0 items-center gap-1">
                <Button
                  size="small"
                  variant="secondary"
                  leadingIcon={RiStethoscopeLine}
                  onClick={() => onDoctor(selectedVariant)}
                  disabled={doctorBusyId !== null}
                >
                  {doctorBusyId === selectedVariant.id ? "诊断中…" : "诊断"}
                </Button>
                <Button size="small" variant="secondary" onClick={() => onTrain(variantId)}>新建实验</Button>
              </div>
            )}
          </>
        ) : (
          <>
            <span className="text-caption-1-medium text-text-tertiary">{runTotal} 次实验 · {first.param_schema?.length ?? 0} 个参数</span>
            {canEdit && (
              <div className="flex shrink-0 items-center gap-1">
                <Button
                  size="small"
                  variant="secondary"
                  leadingIcon={RiStethoscopeLine}
                  onClick={() => onDoctor(first)}
                  disabled={doctorBusyId !== null}
                >
                  {doctorBusyId === first.id ? "诊断中…" : "诊断"}
                </Button>
                <Button size="small" variant="secondary" onClick={() => onTrain(first.id)}>新建实验</Button>
              </div>
            )}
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
  const [venue, setVenue] = useState("");
  const [year, setYear] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [doctorTarget, setDoctorTarget] = useState<ModelInfo | null>(null);
  const [doctorBusyId, setDoctorBusyId] = useState<number | null>(null);
  const [doctorResult, setDoctorResult] = useState<ModelDoctorResult | null>(null);
  const [doctorOpen, setDoctorOpen] = useState(false);
  const { data, isLoading, isError, error, refetch } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const venues = useMemo(() => {
    const values = new Set<string>();
    (data || []).forEach((item) => {
      const name = primaryPaper(item)?.venue;
      if (name) values.add(name);
    });
    return [...values].sort((a, b) => a.localeCompare(b));
  }, [data]);
  const years = useMemo(() => {
    const values = new Set<number>();
    (data || []).forEach((item) => {
      const value = primaryPaper(item)?.year;
      if (value) values.add(Number(value));
    });
    return [...values].sort((a, b) => b - a);
  }, [data]);
  const models = useMemo(
    () => (data || []).filter((item) => {
      const paper = primaryPaper(item);
      const keyword = query.trim().toLowerCase();
      const matchesQuery = !keyword || `${item.name} ${item.slug} ${item.family} ${item.base_model} ${item.variant_label} ${paper?.venue || ""} ${paper?.year || ""} ${paper?.title || ""}`.toLowerCase().includes(keyword);
      return matchesQuery && (!venue || paper?.venue === venue) && (!year || String(paper?.year) === year);
    }),
    [data, query, venue, year],
  );
  const hasFilters = Boolean(query || venue || year);
  const resetFilters = () => {
    setQuery("");
    setVenue("");
    setYear("");
  };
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

  const runDoctor = async (model: ModelInfo) => {
    if (doctorBusyId !== null) return;
    setDoctorBusyId(model.id);
    setDoctorTarget(model);
    try {
      const result = await api.doctorModel(model.id);
      setDoctorResult(result);
      setDoctorOpen(true);
      toast(result.ok ? `模型诊断通过：${model.name}` : `模型诊断未通过：${result.status}`);
      queryClient.invalidateQueries({ queryKey: ["models"] });
      queryClient.invalidateQueries({ queryKey: ["model", model.id] });
    } catch (error) {
      setDoctorTarget(null);
      toast.error(`模型诊断失败：${(error as Error).message}`);
    } finally {
      setDoctorBusyId(null);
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
      <Surface className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <Input
            label="搜索"
            placeholder="模型名称、期刊、年份、family 或 slug"
            className="min-w-[260px] flex-1"
            value={query}
            onChange={setQuery}
            leadingIcon={RiSearchLine}
          />
          <Select
            label="期刊来源"
            selectedKey={venue || "all"}
            onSelectionChange={(key) => setVenue(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[320px]"
          >
            <SelectItem id="all">全部期刊</SelectItem>
            {venues.map((name) => <SelectItem key={name} id={name}>{name}</SelectItem>)}
          </Select>
          <Select
            label="发表年份"
            selectedKey={year || "all"}
            onSelectionChange={(key) => setYear(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[140px]"
          >
            <SelectItem id="all">全部年份</SelectItem>
            {years.map((value) => <SelectItem key={value} id={String(value)}>{value}</SelectItem>)}
          </Select>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={resetFilters} disabled={!hasFilters}>重置筛选</Button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 text-body-regular text-text-tertiary">
          <span>{hasFilters ? "筛选结果" : "全部模型"}</span>
          <span>
            <span className="font-mono text-text-primary">{baseGroups.length}</span> 个基模型 ·{" "}
            <span className="font-mono text-text-primary">{models.length}</span> 个代码变体 · {groups.length} 个家族
          </span>
        </div>
      </Surface>

      {isError ? (
        <Surface>
          <ErrorState title="加载模型库失败" error={error} onRetry={() => refetch()} />
        </Surface>
      ) : isLoading ? <Surface><div className="py-16 text-center text-text-tertiary">加载模型库…</div></Surface> : groups.length ? groups.map(([family, items]) => (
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
                  onDoctor={(model) => void runDoctor(model)}
                  doctorBusyId={doctorBusyId}
                />
              ))}
            </div>
          </AccordionItem>
        </Accordion>
      )) : (
        <EmptyState
          icon={<RiBox3Line className="size-6" />}
          title={hasFilters ? "没有符合条件的模型" : "模型库为空"}
          description={hasFilters ? "调整期刊来源、发表年份或搜索关键词后重试。" : "同步模型库以加载原生模型和 adapters。"}
          action={hasFilters ? <Button variant="secondary" onClick={resetFilters}>重置筛选</Button> : canEdit ? <Button onClick={sync}>同步模型库</Button> : undefined}
        />
      )}

      <ModelDoctorDialog
        open={doctorOpen}
        onOpenChange={setDoctorOpen}
        targetName={doctorTarget?.name || ""}
        targetSlug={doctorTarget?.slug}
        result={doctorResult}
      />

      <Modal isOpen={importOpen} onOpenChange={(open) => { if (!open) setImportOpen(false); }}>
        <ModalHeader title="导入模型包" description="zip 内需要 adapter.yaml 和模型代码；平台会安全解压并登记为外部适配器。" />
        <ModalBody>
          <FileUpload
            allowedExtensions={["zip"]}
            maxBytes={MAX_UPLOAD_BYTES}
            onUploadComplete={async (file) => {
              try {
                const model = await uploadModelPackage(file);
                toast(model.task_id ? `模型已导入：${model.name}，已交给 ZCode 完善适配` : `模型已导入：${model.name}`);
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
