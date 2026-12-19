import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { StatusChip } from "@/src/components/ui";
import type { ModelDoctorResult } from "@/types";

export function ModelDoctorDialog({
  open,
  onOpenChange,
  targetName,
  targetSlug,
  result,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  targetName: string;
  targetSlug?: string;
  result: ModelDoctorResult | null;
}) {
  return (
    <Modal isOpen={open} onOpenChange={onOpenChange} size="lg">
      <ModalHeader
        title="模型诊断"
        description={targetSlug ? `${targetName} · ${targetSlug}` : targetName}
      />
      <ModalBody className="flex flex-col gap-4">
        {result && (
          <>
            <div className="flex flex-wrap items-center gap-2 rounded-xl bg-background-primary-default px-3 py-2.5">
              <span className="text-body-medium text-text-primary">诊断结果</span>
              <Chip color={result.ok ? "lime" : "rose"} variant="bold">{result.ok ? "通过" : "未通过"}</Chip>
              <StatusChip domain="model_status" status={result.status} />
              <span className="font-mono text-caption-1-medium text-text-tertiary">{result.checks.length} 项检查</span>
            </div>
            {result.checks.length ? (
              <Table aria-label="模型诊断检查项" size="sm">
                <TableHeader>
                  <TableColumn isRowHeader>检查项</TableColumn>
                  <TableColumn>结果</TableColumn>
                  <TableColumn>详情</TableColumn>
                </TableHeader>
                <TableBody>
                  {result.checks.map((check, index) => (
                    <TableRow key={`${check.name}-${index}`} id={`${check.name}-${index}`}>
                      <TableCell className="font-mono text-caption-1-medium text-text-primary">{check.name}</TableCell>
                      <TableCell>
                        <span className={check.ok ? "text-status-lime-text" : "text-status-rose-text"}>
                          {check.ok ? "通过" : "失败"}
                        </span>
                      </TableCell>
                      <TableCell className="whitespace-normal break-all text-caption-1-medium text-text-secondary">
                        {check.detail || "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="text-body-regular text-text-tertiary">诊断没有返回检查项。</p>
            )}
          </>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={() => onOpenChange(false)}>关闭</Button>
      </ModalFooter>
    </Modal>
  );
}
