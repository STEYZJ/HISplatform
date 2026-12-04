import { useQuery } from "@tanstack/react-query";
import { RiShieldCheckLine } from "@remixicon/react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { EmptyState } from "@/src/components/ui";

export function PaperDuplicatesDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ["paper-duplicates"],
    queryFn: api.paperDuplicates,
    enabled: open,
    staleTime: 0,
  });

  const groups = data?.groups || [];

  return (
    <Modal
      isOpen={open}
      onOpenChange={(value) => { if (!value) onClose(); }}
      size="lg"
    >
      <ModalHeader
        title="检查重复文献"
        description="平台按 PDF 文件 SHA-256、正文指纹、DOI 和规范化标题核对；同一文件换名后也能识别。"
      />
      <ModalBody className="flex flex-col gap-3">
        {isLoading ? (
          <div className="py-10 text-center text-body-regular text-text-tertiary">正在核对…</div>
        ) : groups.length ? (
          <>
            <div className="text-body-regular text-text-secondary">
              发现 <span className="font-mono text-text-primary">{data?.group_count}</span> 组重复，涉及{" "}
              <span className="font-mono text-text-primary">{data?.paper_count}</span> 篇论文。
            </div>
            {groups.map((group) => (
              <div key={`${group.kind}-${group.key}`} className="rounded-xl bg-background-primary-default p-3">
                <div className="flex items-center justify-between gap-2">
                  <Chip variant="bold" color={group.kind === "file" ? "rose" : group.kind === "content" ? "orange" : "neutral"}>
                    {group.label}
                  </Chip>
                  <span className="text-caption-2-regular text-text-tertiary">{group.papers.length} 篇</span>
                </div>
                <div className="mt-2 flex flex-col gap-1">
                  {group.papers.map((paper) => (
                    <Link
                      key={paper.id}
                      to={`/papers/${paper.id}`}
                      onClick={onClose}
                      className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-caption-1-medium text-text-primary">{paper.title}</span>
                        <span className="block truncate text-caption-2-regular text-text-tertiary">
                          #{paper.id} · {paper.venue || "未填写期刊"} · {paper.year || "—"} · {paper.filename || "无文件"}
                        </span>
                      </span>
                    </Link>
                  ))}
                </div>
              </div>
            ))}
          </>
        ) : (
          <EmptyState
            icon={<RiShieldCheckLine className="size-6" />}
            title="未发现重复文献"
            description="当前库内文件的 SHA-256、正文指纹、DOI 和规范化标题都没有重复。"
          />
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={onClose}>关闭</Button>
      </ModalFooter>
    </Modal>
  );
}
