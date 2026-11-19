import { useRef, useState } from "react";
import { Check } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ComboboxOption, useComboboxNavigation } from "@/components/ui/combobox";
import { Input } from "@/components/ui/input";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { useProviderModelCatalog } from "@/hooks/useProviderModelCatalog";
import { formatReasoningEffort } from "@/lib/reasoning-effort";
import type { SettingsPayload } from "@/lib/types";

const NO_PROVIDER = {};
const DEFAULT_VALUE = ":default";

/** 按所选模型展示思考档位，编辑值使用服务商请求参数。 */
export function ReasoningEffortPicker({ token, provider, model, savedValues, value, onChange }: {
  token: string;
  provider: SettingsPayload["providers"][number] | undefined;
  model: string;
  savedValues?: string[];
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [typing, setTyping] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const restoreFocus = useRef(false);
  const { payload } = useProviderModelCatalog({
    revision: provider ?? NO_PROVIDER,
    token,
    provider: provider?.name ?? "",
    enabled: open && !!model && !!provider?.configured && provider.model_catalog !== "unsupported",
  });
  const modelInfo = payload?.models.find((entry) => entry.id === model);
  const efforts = modelInfo?.reasoning_efforts ?? savedValues ?? [];
  const defaultEffort = modelInfo?.default_reasoning_effort;
  // 空值交给服务商决定，关闭思考是另一个显式档位。
  const defaultLabel = defaultEffort
    ? t("settings.models.providerDefaultEffort", { effort: formatReasoningEffort(t, defaultEffort) })
    : formatReasoningEffort(t);
  const values = [DEFAULT_VALUE, ...new Set(efforts.filter(Boolean))];
  const close = () => { restoreFocus.current = true; setTyping(false); setOpen(false); };
  const navigation = useComboboxNavigation({
    open,
    values,
    selectedValue: value || DEFAULT_VALUE,
    onSelect: (selected) => { onChange(selected === DEFAULT_VALUE ? "" : selected); close(); },
    onClose: close,
  });
  return (
    <Popover open={open} onOpenChange={(nextOpen) => {
      if (!nextOpen) setTyping(false);
      setOpen(nextOpen);
    }}>
      <PopoverAnchor asChild>
        <div className="w-full">
          <Input
            ref={input}
            {...navigation.inputProps}
            aria-label={t("settings.models.reasoningEffort")}
            value={value && !typing ? formatReasoningEffort(t, value) : value}
            placeholder={defaultLabel}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            onClick={(event) => {
              if (!open && !typing) event.currentTarget.select();
              setOpen(true);
            }}
            onFocus={(event) => { if (!typing) event.currentTarget.select(); }}
            onBlur={() => { if (!open) setTyping(false); }}
            onChange={(event) => { setTyping(true); onChange(event.target.value); }}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing) return;
              if (event.key === "Enter" && typing) {
                event.preventDefault();
                close();
                return;
              }
              if (!open && ["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) {
                event.preventDefault();
                setTyping(false);
                setOpen(true);
                return;
              }
              if (!open) return;
              if (["ArrowDown", "ArrowUp"].includes(event.key)) setTyping(false);
              navigation.inputProps.onKeyDown(event);
            }}
            className="h-9 text-[13px]"
          />
        </div>
      </PopoverAnchor>
      <PopoverContent
        align="end"
        className="w-[var(--radix-popover-trigger-width)] max-w-[calc(100vw-2rem)] p-1.5"
        onOpenAutoFocus={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (restoreFocus.current) input.current?.focus({ preventScroll: true });
          restoreFocus.current = false;
        }}
        onEscapeKeyDown={() => { restoreFocus.current = true; }}
        onInteractOutside={(event) => { if (event.target === input.current) event.preventDefault(); }}
      >
        <div {...navigation.listProps}>
          {values.map((effort) => (
            <ComboboxOption key={effort} {...navigation.getOptionProps(effort)}
              className="flex items-center justify-between gap-2 px-3 py-2 text-[13px]">
              <span>{effort === DEFAULT_VALUE ? defaultLabel : formatReasoningEffort(t, effort)}</span>
              {effort === (value || DEFAULT_VALUE) ? <Check className="h-4 w-4" aria-hidden /> : null}
            </ComboboxOption>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
