import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/base/buttons/button";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";

export function DeleteConfirmDialog({
  open,
  title,
  description,
  children,
  confirmLabel = "确认删除",
  busy = false,
  onOpenChange,
  onConfirm,
}: {
  open: boolean;
  title: string;
  description: ReactNode;
  children?: ReactNode;
  confirmLabel?: string;
  busy?: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
}) {
  const [countdown, setCountdown] = useState(5);
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (open) setCountdown(5);
  }

  useEffect(() => {
    if (!open || countdown <= 0) return;
    const timer = window.setTimeout(() => setCountdown((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [open, countdown]);

  return (
    <Modal isOpen={open} onOpenChange={(next) => { if (!busy) onOpenChange(next); }}>
      <ModalHeader title={title} description="删除后不可恢复" />
      <ModalBody>
        <div className="flex flex-col gap-2 text-body-regular text-text-secondary">
          <div>{description}</div>
          {children}
        </div>
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={busy}>取消</Button>
        <Button
          variant={countdown > 0 ? "secondary" : "danger"}
          disabled={countdown > 0 || busy}
          onClick={onConfirm}
        >
          {busy ? "删除中…" : countdown > 0 ? `${confirmLabel}（${countdown}s）` : confirmLabel}
        </Button>
      </ModalFooter>
    </Modal>
  );
}
