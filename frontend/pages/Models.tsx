import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RiAddLine, RiBox3Line, RiRefreshLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { api, toast, uploadModelPackage } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { FileUpload } from "@/components/base/file-upload/file-upload";
import { Modal, ModalBody, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState, SectionHeader, StatusChip, Surface } from "@/src/components/ui";

export default function ModelsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { canEdit } = useAuth();
  const [query, setQuery] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const models = useMemo(
    () => (data || []).filter((item) => `${item.name} ${item.slug} ${item.family}`.toLowerCase().includes(query.toLowerCase())),
    [data, query],
  );
  const groups = useMemo(() => {
    const map = new Map<string, typeof models>();
    models.forEach((item) => map.set(item.family, [...(map.get(item.family) || []), item]));
    return [...map.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [models]);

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
        <Input aria-label="搜索模型" placeholder="搜索模型名称、family 或 slug" className="min-w-[260px] flex-1" value={query} onChange={setQuery} leadingIcon={RiSearchLine} />
        <span className="ms-auto text-body-regular text-text-tertiary"><span className="font-mono text-text-primary">{models.length}</span> 个模型 · {groups.length} 个家族</span>
      </Surface>

      {isLoading ? <Surface><div className="py-16 text-center text-text-tertiary">加载模型库…</div></Surface> : groups.length ? groups.map(([family, items]) => (
        <section key={family} className="flex flex-col gap-3">
          <div className="flex items-center gap-3">
            <h2 className="text-title-3-semibold text-text-primary">{family}</h2>
            <div className="h-px flex-1 bg-border-secondary" />
            <span className="text-caption-1-medium text-text-tertiary">{items.length}</span>
          </div>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {items.map((model) => (
              <Surface key={model.id} className="flex min-w-0 flex-col gap-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <Link to={`/models/${model.id}`} className="truncate text-title-3-semibold text-text-primary hover:text-accent-400">{model.name}</Link>
                    <div className="truncate font-mono text-caption-2-regular text-text-tertiary">{model.slug}</div>
                  </div>
                  <StatusChip status={model.status} />
                </div>
                <p className="line-clamp-2 min-h-10 text-body-regular text-text-tertiary">{model.description || "暂无描述"}</p>
                <div className="flex flex-wrap gap-1.5">
                  <Chip color={model.source_type === "native" ? "lime" : "purple"} variant="caption">{model.source_type === "native" ? "原生训练" : "外部适配"}</Chip>
                  <Chip color="neutral" variant="caption">{model.supported_datasets.includes("*") ? "全部数据集" : `${model.supported_datasets.length} 数据集`}</Chip>
                  {Boolean(model.capabilities?.per_epoch_metrics) && <Chip color="cyan" variant="caption">逐 epoch</Chip>}
                  {Boolean(model.capabilities?.classification_map) && <Chip color="lime" variant="caption">分类图</Chip>}
                </div>
                <div className="mt-auto flex items-center justify-between border-t border-border-secondary pt-3">
                  <span className="text-caption-1-medium text-text-tertiary">{model.run_count ?? 0} 次实验 · {model.param_schema?.length ?? 0} 个参数</span>
                  {canEdit && <Button size="small" variant="secondary" onClick={() => navigate(`/runs/new?model_id=${model.id}`)}>新建实验</Button>}
                </div>
              </Surface>
            ))}
          </div>
        </section>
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
