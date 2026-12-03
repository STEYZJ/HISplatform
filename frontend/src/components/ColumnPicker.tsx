import { RiLayoutColumnLine } from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Popover, PopoverTrigger } from "@/components/base/popover/popover";

export interface ColumnOption {
  key: string;
  label: string;
}

export function ColumnPicker<T extends string>({
  options,
  visible,
  onChange,
  label = "显示列",
}: {
  options: ColumnOption[];
  visible: Record<T, boolean>;
  onChange: (next: Record<T, boolean>) => void;
  label?: string;
}) {
  const selected = options.filter((option) => visible[option.key as T]).length;
  const setAll = (value: boolean) => {
    onChange(Object.fromEntries(options.map((option) => [option.key, value])) as Record<T, boolean>);
  };
  return (
    <PopoverTrigger>
      <Button size="small" variant="secondary" leadingIcon={RiLayoutColumnLine}>{label} {selected}</Button>
      <Popover aria-label={label} className="w-56" dialogClassName="gap-2">
        <div className="flex flex-col gap-1">
          {options.map((option) => (
            <Checkbox
              key={option.key}
              isSelected={Boolean(visible[option.key as T])}
              onChange={(isSelected) => onChange({ ...visible, [option.key]: isSelected })}
              className="w-full rounded-lg px-2 py-1.5 hover:bg-background-secondary-hover"
            >
              {option.label}
            </Checkbox>
          ))}
        </div>
        <div className="flex justify-end gap-2 pt-1">
          <Button size="small" variant="secondary" onClick={() => setAll(true)}>全选</Button>
          <Button size="small" variant="secondary" onClick={() => setAll(false)}>清空</Button>
        </div>
      </Popover>
    </PopoverTrigger>
  );
}
