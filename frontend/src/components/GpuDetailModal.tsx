import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { ProgressCircle } from "@/components/base/progress/progress";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";

function Gauge({
  value,
  maxValue = 100,
  center,
  label,
  detail,
  className,
}: {
  value: number;
  maxValue?: number;
  center?: string;
  label: string;
  detail: string;
  className: string;
}) {
  const percentage = Math.max(0, Math.min(100, (value / Math.max(1, maxValue)) * 100));
  return (
    <div className="flex min-w-[130px] flex-col items-center gap-2">
      <div className="relative inline-flex">
        <ProgressCircle size="xl" value={value} maxValue={maxValue} aria-label={label} className={className} />
        <span className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="font-mono text-title-3-semibold tabular-nums text-text-primary">{center ?? `${Math.round(percentage)}%`}</span>
          <span className="text-caption-2-medium text-text-tertiary">{label}</span>
        </span>
      </div>
      <div className="font-mono text-caption-1-medium text-text-tertiary">{detail}</div>
    </div>
  );
}

export function GpuDetailModal({
  gpuIndex,
  onClose,
}: {
  gpuIndex: number | null;
  onClose: () => void;
}) {
  const { data, isLoading, refetch } = useQuery({
    queryKey: ["gpu", gpuIndex],
    queryFn: () => api.gpuDetail(gpuIndex as number),
    enabled: gpuIndex !== null,
    refetchInterval: gpuIndex !== null ? 5000 : false,
  });

  return (
    <Modal size="xl" isOpen={gpuIndex !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
      <ModalHeader
        title={`GPU ${gpuIndex ?? ""} · ${data?.name || ""}`}
        description="利用率与显存占用；每 5 秒自动刷新。"
      />
      <ModalBody>
        {isLoading || !data ? (
          <div className="py-10 text-center text-body-regular text-text-tertiary">读取 GPU 详情…</div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-center gap-8 rounded-2xl bg-background-primary-default p-5">
              <Gauge
                value={data.utilization}
                label="利用率"
                detail={`${data.utilization}%`}
                className="text-chart-1"
              />
              <Gauge
                value={(data.memory_used_mb / Math.max(1, data.memory_total_mb)) * 100}
                label="显存"
                detail={`${Math.round(data.memory_used_mb / 1024)} / ${Math.round(data.memory_total_mb / 1024)} GB`}
                className="text-chart-2"
              />
              <Gauge
                value={data.process_count}
                maxValue={Math.max(8, data.process_count)}
                center={String(data.process_count)}
                label="进程数"
                detail={`${data.process_count} 个进程`}
                className="text-chart-3"
              />
            </div>
            <div className="mt-4">
              {data.processes.length ? (
                <Table aria-label="GPU 进程" size="sm">
                  <TableHeader>
                    <TableColumn isRowHeader>用户</TableColumn>
                    <TableColumn>PID</TableColumn>
                    <TableColumn>进程</TableColumn>
                    <TableColumn className="text-right">显存</TableColumn>
                    <TableColumn>平台实验</TableColumn>
                    <TableColumn>命令</TableColumn>
                  </TableHeader>
                  <TableBody>
                    {data.processes.map((process) => (
                      <TableRow key={process.pid} id={String(process.pid)}>
                        <TableCell className="font-mono text-caption-1-medium text-text-primary">{process.user}</TableCell>
                        <TableCell className="font-mono text-caption-1-medium text-text-secondary">{process.pid}</TableCell>
                        <TableCell><span className="block max-w-[180px] truncate text-caption-1-medium text-text-secondary" title={process.process_name}>{process.process_name.split("/").pop()}</span></TableCell>
                        <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{process.used_memory_mb} MB</TableCell>
                        <TableCell className="text-caption-1-medium">
                          {process.run_id ? <Link to={`/runs/${process.run_id}`} className="text-accent-400 hover:underline">#{process.run_id} {process.run_name}</Link> : <span className="text-text-tertiary">—</span>}
                        </TableCell>
                        <TableCell><span className="block max-w-[260px] truncate font-mono text-caption-2-regular text-text-tertiary" title={process.command}>{process.command}</span></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <div className="py-8 text-center text-body-regular text-text-tertiary">当前没有计算进程占用该 GPU。</div>
              )}
            </div>
          </>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="secondary" onClick={() => refetch()}>刷新</Button>
        <Button onClick={onClose}>关闭</Button>
      </ModalFooter>
    </Modal>
  );
}
