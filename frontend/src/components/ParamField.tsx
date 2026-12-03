import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { SwitchField } from "@/src/components/SwitchField";
import type { ParamSpec } from "@/types";

export function ParamField({
  item,
  value,
  onChange,
}: {
  item: ParamSpec;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  if (item.type === "bool") {
    return (
      <SwitchField
        label={item.label}
        isSelected={Boolean(value)}
        onChange={onChange}
        hint={item.help}
      />
    );
  }
  if (item.type === "select" || item.choices?.length) {
    return (
      <Select
        label={item.label}
        selectedKey={String(value ?? "")}
        onSelectionChange={(key) => onChange(String(key))}
      >
        {(item.choices || []).map((choice) => <SelectItem key={choice} id={choice}>{choice}</SelectItem>)}
      </Select>
    );
  }
  return (
    <Input
      label={item.label}
      type={item.type === "int" || item.type === "float" ? "number" : "text"}
      value={value === undefined || value === null ? "" : String(value)}
      onChange={(raw) => onChange(item.type === "int" || item.type === "float" ? Number(raw) : raw)}
      hint={item.help}
    />
  );
}
