import { Chip } from "@/components/base/badges/chip";
import { tagMeta, type TagDomain, type TagVariant } from "@/lib/tags";

export function Tag({
  domain,
  value,
  label,
  variant,
  className,
}: {
  domain: TagDomain;
  value: string | null | undefined;
  label?: string;
  variant?: TagVariant;
  className?: string;
}) {
  const meta = tagMeta(domain, value);
  return (
    <Chip variant={variant ?? meta.variant ?? "caption"} color={meta.color} className={className}>
      {label ?? meta.label}
    </Chip>
  );
}
