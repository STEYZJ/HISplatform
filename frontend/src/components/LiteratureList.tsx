import type { ModelLiterature } from "@/types";

export function LiteratureList({
  items,
  emptyText = "暂无文献记录。",
}: {
  items?: ModelLiterature[];
  emptyText?: string;
}) {
  if (!items?.length) {
    return <div className="py-6 text-body-regular text-text-tertiary">{emptyText}</div>;
  }
  return (
    <div className="mt-3 flex flex-col gap-2">
      {items.map((item) => (
        <article key={`${item.title}-${item.year || ""}`} className="rounded-xl bg-background-primary-default p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              {item.url ? (
                <a href={item.url} target="_blank" rel="noreferrer" className="text-title-3-semibold text-text-primary hover:text-accent-400">
                  {item.title}
                </a>
              ) : (
                <div className="text-title-3-semibold text-text-primary">{item.title}</div>
              )}
              {item.authors && <div className="mt-1 text-body-regular text-text-secondary">{item.authors}</div>}
              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-medium text-text-tertiary">
                {item.venue && <span>{item.venue}</span>}
                {item.year && <span>{item.year}</span>}
                {item.doi && <span className="font-mono">DOI: {item.doi}</span>}
              </div>
              {item.note && <div className="mt-2 text-caption-1-medium text-text-tertiary">{item.note}</div>}
            </div>
            {item.pdf_url && (
              <a href={item.pdf_url} target="_blank" rel="noreferrer" className="shrink-0 text-caption-1-medium text-accent-400 hover:underline">
                打开 PDF
              </a>
            )}
          </div>
        </article>
      ))}
    </div>
  );
}
