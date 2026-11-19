import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { SettingsGroup, SettingsRow } from "@/components/settings/shared/SettingsControls";
import { Button } from "@/components/ui/button";

/** 关于页与加载态共用品牌和版本区。 */
export function AboutSettingsLayout({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  return <div className="flex flex-1 flex-col gap-5">
    <div className="flex flex-col items-center gap-3 py-6 text-center">
      <img src="/brand/nanobot_mark.svg" alt="" className="h-16 w-16 select-none" draggable={false} />
      <h1 className="text-[30px] font-semibold leading-tight tracking-tight text-primary">{t("app.brand")}</h1>
    </div>
    <SettingsGroup>{children}</SettingsGroup>
  </div>;
}

/** 只展示当前网关的版本与提交标识。 */
export function AboutSettingsView({ version, commit, onViewPendingUpdate }: {
  version?: string;
  commit?: string | null;
  onViewPendingUpdate?: () => void;
}) {
  const { t } = useTranslation();
  const versionLabel = version ? `v${version}` : t("remote.compatibility.unreported");
  return <AboutSettingsLayout>
    <SettingsRow title={<>
      <div>{t("settings.about.version")}</div>
      <div className="mt-1 text-muted-foreground tabular-nums">{commit ? `${versionLabel} (${commit.slice(0, 7)})` : versionLabel}</div>
    </>}>
      {onViewPendingUpdate && <Button variant="outline" onClick={onViewPendingUpdate}>{t("settings.about.viewUpdateDetails")}</Button>}
    </SettingsRow>
  </AboutSettingsLayout>;
}
