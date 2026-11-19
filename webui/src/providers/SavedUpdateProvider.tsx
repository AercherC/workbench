import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";

import { AlertDialog, AlertDialogContent, AlertDialogTitle, AlertDialogDescription } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, readUpdateJob, type UpdateJob } from "@/lib/api";
import type { NanobotClient } from "@/lib/nanobot-client";

const STORAGE_KEY = "nanobot.pending-update.v1";
const RECOVERY_KEY = "nanobot.pending-update-recovery.v1";
const FAILED_PHASES = new Set(["preparation_failed", "handoff_failed", "restart_failed", "failed", "cancelled"]);
const EMPTY_RECOVERY = { command: "", automatic: false };
const SavedUpdateContext = createContext<(() => void) | undefined>(undefined);

function savedJobId(): string | null {
  try {
    const id = sessionStorage.getItem(STORAGE_KEY);
    return id && /^[0-9a-f-]{36}$/.test(id) ? id : null;
  } catch { return null; }
}

function savedRecovery(id: string) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(RECOVERY_KEY) || "null");
    if (saved?.id === id) return {
      command: typeof saved.command === "string" ? saved.command : "",
      automatic: saved.automatic === true,
    };
  } catch { /* 不可读的浏览器记录不影响查询网关的任务。 */ }
  return EMPTY_RECOVERY;
}

function jobStatus(job: UpdateJob) {
  const phase = job.recorded_phase;
  // 安装结束后的状态以已连接网关的运行版本为准。
  if (job.service_restored) return job.running_version === job.previous_version ? "restored" : "reconnecting";
  if (phase === "succeeded") return job.running_version === job.target_version ? "done" : "reconnecting";
  if (!job.recovery_active && FAILED_PHASES.has(phase)) return "failed";
  if (phase === "ready" && !job.execution_confirmation_id) return "ready";
  if (phase === "preparation_requested" || phase === "preparing") return "preparing";
  return phase === "installing" ? "installing" : "working";
}

/** 查询已保存的更新任务。恢复命令供用户在网关主机的终端执行。 */
export function SavedUpdateProvider({ client, token, enabled, children }: {
  client: NanobotClient; token: string; enabled: boolean; children: ReactNode;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [job, setJob] = useState<UpdateJob | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState(false);
  const [offline, setOffline] = useState(false);
  const [delayed, setDelayed] = useState(false);
  const [pollAttempt, setPollAttempt] = useState(0);
  const [recovery, setRecovery] = useState(EMPTY_RECOVERY);
  const trigger = useRef<HTMLElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const id = enabled ? savedJobId() : null;
    setJob(null);
    setChecking(false);
    setError(false);
    setOffline(false);
    setDelayed(false);
    setRecovery(id ? savedRecovery(id) : EMPTY_RECOVERY);
    setPendingId(id);
    setOpen(!!id);
  }, [client, token, enabled]);

  useEffect(() => {
    if (!enabled || !pendingId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let missingSince = 0;
    const reconnecting = () => {
      missingSince ||= Date.now();
      setOffline(true);
      setDelayed(Date.now() - missingSince > 120_000);
    };
    const refresh = async (manual = false) => {
      // 手动读取至少展示一个短暂的进度反馈，重复结果也能确认按钮已生效。
      const feedback = manual ? new Promise(resolve => setTimeout(resolve, 600)) : undefined;
      try {
        if (client.status !== "open") {
          // API 凭据属于当前网关进程，等待连接更新凭据再读任务。
          reconnecting();
        } else {
          const { job: next } = await readUpdateJob(token, pendingId).finally(() => feedback);
          if (!active) return;
          setJob(next);
          setRecovery(previous => ({
            command: next.recovery_command || previous.command,
            automatic: next.automatic_recovery === true,
          }));
          if (next.recovery_command) {
            try {
              sessionStorage.setItem(RECOVERY_KEY, JSON.stringify({
                id: next.id, command: next.recovery_command, automatic: next.automatic_recovery === true,
              }));
            } catch { /* 当前页面仍可显示恢复命令。 */ }
          }
          setOffline(false);
          setDelayed(false);
          setError(false);
          missingSince = 0;
          const status = jobStatus(next);
          if (!next.recovery_active && (status === "ready" || status === "failed" || status === "done" || status === "restored")) return;
        }
      } catch (reason) {
        if (!active) return;
        if (reason instanceof ApiError && ([403, 404, 409].includes(reason.status) || (reason.status === 401 && client.status === "open"))) {
          setOffline(false);
          setDelayed(false);
          setError(true);
          return;
        }
        reconnecting();
      } finally {
        if (feedback) {
          await feedback;
          if (active) setChecking(false);
        }
      }
      if (active) timer = setTimeout(() => void refresh(), 1500);
    };
    void refresh(pollAttempt > 0);
    return () => { active = false; clearTimeout(timer); };
  }, [client, enabled, pendingId, token, pollAttempt]);

  const status = offline ? "reconnecting" : job && jobStatus(job);
  const done = status === "done" || status === "restored";
  const failed = status === "failed";
  const needsRecovery = failed && (job?.mutation_started || job?.recorded_phase === "failed");
  const canCheck = !checking && (failed || error || status === "ready");
  const busy = checking || (!done && !canCheck);
  const title = checking ? "settings.about.checking"
    : error || status === "ready" ? "settings.about.viewUpdateDetails"
    : status ? `updates.${status}` : "settings.about.checking";
  const description = delayed ? t(recovery.automatic ? "updates.automaticRecovery" : "updates.delayed")
    : error ? t("updates.statusFailed")
    : status === "restored" ? t("updates.restoredDescription", { version: job?.previous_version })
    : status === "done" ? t("updates.doneDescription", { version: job?.target_version })
    : status === "reconnecting" ? t("updates.reconnectingDescription")
    : status === "ready" ? t("updates.localSource")
    : failed ? t(job?.mutation_started ? "updates.repairRequired" : needsRecovery ? "updates.recoveryBeforeInstall" : "updates.preparationFailed")
    : status ? t("updates.workingDescription") : t("settings.about.checking");
  const close = () => setOpen(false);
  const primary = () => {
    if (done) {
      close();
      setPendingId(null);
      try {
        sessionStorage.removeItem(STORAGE_KEY);
        sessionStorage.removeItem(RECOVERY_KEY);
      } catch { /* 关闭界面不依赖浏览器存储。 */ }
      window.location.reload();
    } else if (canCheck) {
      setChecking(true);
      setPollAttempt(value => value + 1);
    }
  };
  const show = () => {
    trigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setOpen(true);
  };
  return <SavedUpdateContext.Provider value={enabled && pendingId ? show : undefined}>
    {children}
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogContent className="max-h-[calc(100dvh-2rem)] max-w-[384px] gap-0 overflow-y-auto rounded-panel p-6 motion-reduce:animate-none"
        onOpenAutoFocus={(event) => { event.preventDefault(); heading.current?.focus(); }}
        onCloseAutoFocus={(event) => { event.preventDefault(); if (trigger.current?.isConnected) trigger.current.focus(); }}>
        <div aria-live="polite" aria-atomic="true">
          <img src="/brand/nanobot_mark.svg" alt="" draggable={false} className="mb-4 h-11 w-11 select-none" />
          <AlertDialogTitle ref={heading} tabIndex={-1} className="text-lg font-semibold leading-7 tracking-tight outline-none">{t(title)}</AlertDialogTitle>
          <AlertDialogDescription className="mt-2 text-sm leading-6">{description}</AlertDialogDescription>
        </div>
        {recovery.command && !job?.recovery_active && ((delayed && !recovery.automatic) || needsRecovery) && <div className="mt-4 space-y-2 border-t pt-4">
          <p className="text-sm font-medium">{t("updates.recoveryTitle")}</p>
          <p className="text-xs leading-5 text-muted-foreground">{t("updates.recoveryDescription")}</p>
          <Textarea aria-label={t("updates.recoveryTitle")} readOnly value={recovery.command} rows={4}
            onFocus={event => event.currentTarget.select()} className="resize-none font-mono text-xs leading-5" />
        </div>}
        <div className={`mt-6 grid shrink-0 ${done ? "grid-cols-1" : "grid-cols-2"} gap-2.5`}>
          {!done && <Button variant="secondary" onClick={close}>{t(busy ? "updates.hide" : "updates.close")}</Button>}
          <Button variant="accent" className="min-w-0 whitespace-normal" disabled={busy} aria-busy={busy} onClick={primary}>
            {busy && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />}
            {t(checking ? "settings.about.checking" : done ? "updates.return" : busy ? "updates.wait" : "updates.checkAgain")}
          </Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  </SavedUpdateContext.Provider>;
}

export function useSavedUpdate() { return useContext(SavedUpdateContext); }
