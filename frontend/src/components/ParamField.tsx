import { useState } from "react";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { SwitchField } from "@/src/components/SwitchField";
import { paramValueToDraft, parseNumericDraft } from "@/lib/params";
import type { ParamSpec } from "@/types";

function NumericParamField({
  item,
  value,
  onChange,
}: {
  item: ParamSpec;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const externalText = paramValueToDraft(value);
  const [draft, setDraft] = useState(externalText);
  const [prevValue, setPrevValue] = useState(value);
  const [pendingValue, setPendingValue] = useState<{ value: unknown } | null>(null);

  if (!Object.is(prevValue, value)) {
    setPrevValue(value);
    if (pendingValue && Object.is(pendingValue.value, value)) {
      // This prop change is the echo of our own onChange; keep the user's draft
      // (e.g. "0.0005" or "0.") instead of reformatting the number.
      setPendingValue(null);
    } else {
      setPendingValue(null);
      setDraft(externalText);
    }
  }

  const options = {
    type: item.type,
    min: item.min,
    max: item.max,
    step: item.step,
  };
  const parsed = parseNumericDraft(draft, options);
  const error = parsed.valid || parsed.empty ? null : parsed.error;

  const handleChange = (raw: string) => {
    setDraft(raw);
    const next = parseNumericDraft(raw, options);
    const nextValue = next.valid ? next.value : undefined;
    if (!Object.is(value, nextValue)) {
      setPendingValue({ value: nextValue });
      onChange(nextValue);
    } else {
      setPendingValue(null);
    }
  };

  return (
    <Input
      label={item.label}
      type="number"
      value={draft}
      onChange={handleChange}
      min={item.min}
      max={item.max}
      step={item.step ?? (item.type === "int" ? 1 : "any")}
      hint={item.help}
      isInvalid={Boolean(error)}
      errorMessage={error ?? undefined}
    />
  );
}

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
  if (item.type === "int" || item.type === "float") {
    return <NumericParamField item={item} value={value} onChange={onChange} />;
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
      type="text"
      value={value === undefined || value === null ? "" : String(value)}
      onChange={(raw) => onChange(raw)}
      hint={item.help}
    />
  );
}
