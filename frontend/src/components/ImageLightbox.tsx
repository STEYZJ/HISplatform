import { useState } from "react";
import { Maximize2 } from "lucide-react";
import { cn } from "../lib/format";
import { Modal } from "./ui";

export function ImageLightbox({
  src,
  alt,
  className,
  caption,
  fit = "contain",
}: {
  src: string | null;
  alt: string;
  className?: string;
  caption?: string;
  fit?: "contain" | "cover";
}) {
  const [open, setOpen] = useState(false);
  if (!src) {
    return (
      <div className={cn("flex items-center justify-center rounded-xl border border-dashed border-line bg-panel2/40 text-xs text-slate-600", className)}>
        暂无图像
      </div>
    );
  }
  return (
    <>
      <button
        type="button"
        className={cn("group relative overflow-hidden rounded-xl border border-line bg-black/40", className)}
        onClick={() => setOpen(true)}
      >
        <img src={src} alt={alt} className={cn("h-full w-full transition duration-300 group-hover:scale-[1.02]", fit === "cover" ? "object-cover" : "object-contain")} />
        <span className="absolute right-2 top-2 rounded-md bg-black/60 p-1 text-slate-300 opacity-0 transition group-hover:opacity-100">
          <Maximize2 size={14} />
        </span>
        {caption && (
          <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 to-transparent px-2 py-1 text-left text-[10px] text-slate-300">
            {caption}
          </span>
        )}
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title={alt} width="max-w-6xl">
        <img src={src} alt={alt} className="max-h-[75vh] w-full object-contain" />
      </Modal>
    </>
  );
}
