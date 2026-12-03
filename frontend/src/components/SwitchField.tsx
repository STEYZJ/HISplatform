import { Switch } from "@/components/base/switch/switch";
import { cx } from "@/utils/cx";

/**
 * Boolean form field that mirrors the visual structure of BoardUI's `Input`:
 * label on top, a 36px field shell below. Keeping the same anatomy avoids
 * switch rows collapsing to a different height than neighbouring inputs.
 */
export function SwitchField({
  label,
  isSelected,
  onChange,
  hint,
  className,
}: {
  label: string;
  isSelected: boolean;
  onChange: (selected: boolean) => void;
  hint?: string;
  className?: string;
}) {
  return (
    <div className={cx("flex h-max w-full flex-col items-start gap-1", className)}>
      <span className="flex cursor-default items-center gap-0.5 text-body-medium text-text-primary">
        {label}
      </span>
      <div className="flex h-9 w-full items-center justify-between rounded-2lg bg-background-tertiary-default px-3">
        <span className={cx("text-body-regular", isSelected ? "text-text-secondary" : "text-text-tertiary")}>
          {isSelected ? "已开启" : "已关闭"}
        </span>
        <Switch isSelected={isSelected} onChange={onChange} aria-label={label} />
      </div>
      {hint && <p className="pt-px text-caption-1-medium text-text-secondary">{hint}</p>}
    </div>
  );
}
