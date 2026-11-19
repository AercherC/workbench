import type { TFunction } from "i18next";

/** 将已知档位转换为界面文案，保留兼容服务商自定义的档位标识。 */
export function formatReasoningEffort(t: TFunction, effort?: string | null): string {
  if (!effort) return t("settings.values.default");
  const level = effort === "minimum" ? "minimal" : effort;
  return t(`settings.models.reasoningLevels.${level}`, { defaultValue: effort });
}
