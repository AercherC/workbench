import * as Slider from "@radix-ui/react-slider";
import { ChevronDown, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

export interface ChatReasoningControlProps {
  model: string;
  levels: string[];
  /** 空值表示使用预设，包括预设已指定的档位。 */
  effort: string | null;
  onChange: (effort: string | null) => void;
}

function effortLabel(effort: string | null): string {
  return effort ? effort[0].toUpperCase() + effort.slice(1) : "Default";
}

/** 聊天底栏的离散滑块，Default 作为可直接选中的第一档。 */
export function ChatReasoningControl({ model, levels, effort, onChange }: ChatReasoningControlProps) {
  const { t } = useTranslation();
  const title = t("settings.models.reasoningEffort");
  const label = effortLabel(effort);
  const steps = [null, ...levels];
  const position = Math.max(0, steps.indexOf(effort));

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={`${title} ${label}`}
          title={title}
          className="flex h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          <span>{label}</span>
          <ChevronDown className="size-3" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" sideOffset={8} aria-label={title}
        className="w-[min(15rem,calc(100vw-2rem))] rounded-xl px-2.5 pb-2 pt-2">
        <div className="flex items-center justify-between gap-2 px-1">
          <span className="truncate text-xs font-medium text-foreground" title={model}>{model}</span>
          <button type="button" disabled={effort === null} onClick={() => onChange(null)}
            aria-label={t("thread.composer.resetReasoning")} title={t("thread.composer.resetReasoning")}
            className="grid size-6 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35">
            <RotateCcw className="size-3.5" aria-hidden />
          </button>
        </div>
        <Slider.Root value={[position]} max={steps.length - 1} step={1}
          onValueChange={([next]) => onChange(steps[next])}
          className="relative flex h-7 cursor-pointer touch-none select-none items-center"
          style={{ marginInline: `calc(${50 / steps.length}% - 7px)` }}>
          <Slider.Track className="relative h-1.5 grow overflow-hidden rounded-full bg-muted">
            <Slider.Range className="absolute h-full rounded-full bg-blue-500" />
          </Slider.Track>
          <Slider.Thumb aria-label={title} aria-valuetext={label}
            className="block size-3.5 rounded-full border border-blue-500 bg-background shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          />
        </Slider.Root>
        <div className="flex">
          {steps.map((level, index) => (
            <button key={level ?? "default"} type="button" aria-pressed={index === position}
              onClick={() => onChange(level)}
              className={cn("min-w-0 flex-1 rounded-md py-1 text-center text-[11px] font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
                index === position ? "text-blue-600 dark:text-blue-400" : "text-muted-foreground")}>
              {effortLabel(level)}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
