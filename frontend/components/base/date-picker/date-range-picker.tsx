"use client";

import { useTemplateCopy } from "@/components/foundations/template-copy/template-copy";
import { useEffect, useRef, useState } from "react";
import { Dialog, I18nProvider, Popover, RangeCalendar } from "react-aria-components";
import type { CalendarDate } from "@internationalized/date";
import { RiCalendarLine } from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import {
  MonthPanel,
  formatChipDate,
  formatTriggerDate,
  popoverClassName,
  triggerButtonClassName,
} from "@/components/base/date-picker/shared";
import { cx } from "@/utils/cx";
import { useDismissOnOutsidePress } from "@/utils/use-dismiss-on-outside-press";

export interface DateRange {
  start: CalendarDate;
  end: CalendarDate;
}

export interface DateRangePickerProps {
  value?: DateRange | null;
  onChange?: (value: DateRange | null) => void;
  isDisabled?: boolean;
  className?: string;
  "aria-label"?: string;
  placeholder?: string;
  cancelLabel?: string;
  applyLabel?: string;
  displayLocale?: string;
}

/**
 * Board UI range picker built from the same anatomy as the single DatePicker:
 * shared trigger surface, popover chrome, month panels and day cells. Two
 * months are shown on desktop; small screens fall back to one month.
 */
export function DateRangePicker({
  value,
  onChange,
  isDisabled,
  className,
  "aria-label": ariaLabel = "Date range",
  placeholder = "选择日期范围",
  cancelLabel = "取消",
  applyLabel = "应用",
  displayLocale = "zh-CN",
}: DateRangePickerProps) {
  const localize = useTemplateCopy();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [pendingValue, setPendingValue] = useState<DateRange | null>(value ?? null);
  const [openKey, setOpenKey] = useState(0);

  useEffect(() => {
    if (isOpen) {
      setPendingValue(value ?? null);
      setOpenKey((key) => key + 1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- resync on open only
  }, [isOpen]);

  useDismissOnOutsidePress(isOpen, () => setIsOpen(false), [triggerRef, popoverRef]);

  const commit = () => {
    if (!pendingValue?.start || !pendingValue.end) return;
    onChange?.(pendingValue);
    setIsOpen(false);
  };

  return localize((
    <I18nProvider locale={displayLocale}>
      <button
        ref={triggerRef}
        type="button"
        disabled={isDisabled}
        onClick={() => setIsOpen((open) => !open)}
        className={cx(triggerButtonClassName, "w-full justify-start", className)}
      >
        <RiCalendarLine className="size-5 shrink-0 text-foreground-icon-primary" aria-hidden />
        <span className="flex min-w-0 items-center gap-1 truncate whitespace-nowrap px-1 text-body-medium text-text-primary">
          {value ? (
            <>
              <span>{formatTriggerDate(value.start, displayLocale)}</span>
              <span className="text-text-tertiary">–</span>
              <span>{formatTriggerDate(value.end, displayLocale)}</span>
            </>
          ) : placeholder}
        </span>
      </button>
      <Popover
        ref={popoverRef}
        triggerRef={triggerRef}
        isOpen={isOpen}
        onOpenChange={setIsOpen}
        offset={4}
        placement="bottom start"
        isNonModal
        className={popoverClassName}
      >
        <Dialog aria-label={ariaLabel} className="outline-none">
          <RangeCalendar
            key={openKey}
            aria-label={ariaLabel}
            value={pendingValue}
            onChange={(range) => setPendingValue(range as DateRange | null)}
          >
            <div className="flex flex-col gap-3 p-2 pb-3">
              <div className="flex gap-3">
                <MonthPanel offset={0} showPrev />
                <div className="hidden sm:block">
                  <MonthPanel offset={1} showNext />
                </div>
              </div>
              <div className="flex items-center justify-between gap-3 px-4">
                <span className="flex items-center gap-1.5 rounded-lg bg-background-primary-default px-2.5 py-1.5 font-mono text-caption-1-medium text-text-secondary">
                  {pendingValue?.start && pendingValue?.end
                    ? `${formatChipDate(pendingValue.start)} – ${formatChipDate(pendingValue.end)}`
                    : "请选择开始和结束日期"}
                </span>
                <div className="flex items-center gap-2.5">
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setPendingValue(value ?? null);
                      setIsOpen(false);
                    }}
                  >
                    {cancelLabel}
                  </Button>
                  <Button onClick={commit} disabled={!pendingValue?.start || !pendingValue?.end}>
                    {applyLabel}
                  </Button>
                </div>
              </div>
            </div>
          </RangeCalendar>
        </Dialog>
      </Popover>
    </I18nProvider>
  ));
}
