import type { ParamSpec } from "../types";

export function ParamForm({
  schema,
  values,
  onChange,
  columns = 2,
}: {
  schema: ParamSpec[];
  values: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
  columns?: number;
}) {
  if (!schema.length) {
    return <div className="text-sm text-slate-500">该模型没有可调参数</div>;
  }
  return (
    <div className={`grid gap-4 ${columns === 3 ? "md:grid-cols-3" : "md:grid-cols-2"}`}>
      {schema.map((item) => {
        const value = values[item.key];
        const id = `param-${item.key}`;
        if (item.type === "bool") {
          return (
            <label
              key={item.key}
              htmlFor={id}
              className="flex cursor-pointer items-start gap-3 rounded-xl border border-line/70 bg-panel2/50 p-3"
            >
              <input
                id={id}
                type="checkbox"
                className="mt-0.5 h-4 w-4 accent-cyan-400"
                checked={Boolean(value)}
                onChange={(event) => onChange(item.key, event.target.checked)}
              />
              <span>
                <span className="block text-[13px] font-medium text-slate-200">{item.label}</span>
                {item.help && <span className="mt-0.5 block text-[11px] leading-5 text-slate-500">{item.help}</span>}
              </span>
            </label>
          );
        }
        return (
          <div key={item.key}>
            <label className="label" htmlFor={id}>
              {item.label}
              {item.cli && <span className="ml-2 font-mono text-[10px] normal-case text-slate-600">{item.cli}</span>}
            </label>
            {item.type === "select" && item.choices?.length ? (
              <select
                id={id}
                className="select"
                value={String(value ?? item.default ?? "")}
                onChange={(event) => onChange(item.key, event.target.value)}
              >
                {item.choices.map((choice) => (
                  <option key={choice} value={choice}>
                    {choice}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id={id}
                className="input"
                type={item.type === "int" || item.type === "float" ? "number" : "text"}
                step={item.step ?? (item.type === "float" ? "any" : 1)}
                min={item.min}
                max={item.max}
                value={value === undefined || value === null ? "" : String(value)}
                onChange={(event) => {
                  const raw = event.target.value;
                  if (item.type === "int" || item.type === "float") {
                    onChange(item.key, raw === "" ? null : Number(raw));
                  } else {
                    onChange(item.key, raw);
                  }
                }}
              />
            )}
            {item.help && <div className="mt-1 text-[11px] leading-5 text-slate-500">{item.help}</div>}
            {(item.min !== undefined || item.max !== undefined) && (
              <div className="mt-0.5 text-[10px] text-slate-600">
                {item.min !== undefined ? `min ${item.min}` : ""}
                {item.min !== undefined && item.max !== undefined ? " · " : ""}
                {item.max !== undefined ? `max ${item.max}` : ""}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
