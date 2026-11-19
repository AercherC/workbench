import { Check, ChevronDown, ChevronUp, Circle, CircleAlert, CircleDot, ListTodo } from "lucide-react";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ExecutionPlanSnapshot } from "@/lib/types";
import { cn } from "@/lib/utils";

const stepAppearance = {
  pending: { icon: Circle, color: "text-muted-foreground" },
  in_progress: { icon: CircleDot, color: "text-blue-600 dark:text-blue-300" },
  completed: { icon: Check, color: "text-emerald-700 dark:text-emerald-400" },
  blocked: { icon: CircleAlert, color: "text-amber-700 dark:text-amber-400" },
};

/** 输入区上方的会话计划。折叠仅影响展示，步骤状态由 Gateway 提供。 */
export function ExecutionPlanPanel({ plan }: { plan: ExecutionPlanSnapshot }) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(true);
  const detailsId = useId();
  const completed = plan.steps.filter((step) => step.status === "completed").length;
  const current = plan.steps.find((step) => step.status === "in_progress")
    ?? plan.steps.find((step) => step.status === "blocked")
    ?? plan.steps.find((step) => step.status === "pending");
  const Chevron = expanded ? ChevronUp : ChevronDown;

  return (
    <section
      aria-label={t("thread.composer.executionPlan.title")}
      className="min-w-0 rounded-2xl border border-border/70 bg-background/75"
    >
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={detailsId}
        onClick={() => setExpanded((value) => !value)}
        className="flex w-full min-w-0 items-center gap-2 rounded-2xl px-3 py-2 text-start focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ListTodo className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block text-xs text-muted-foreground">{t("thread.composer.executionPlan.title")}</span>
          <span className="block truncate text-sm font-medium" title={plan.objective}>{plan.objective}</span>
          {!expanded && current && (
            <span className="block truncate text-xs text-muted-foreground">
              {t(`thread.composer.executionPlan.${current.status}`)} · {current.title}
            </span>
          )}
        </span>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          {t("thread.composer.executionPlan.progress", { done: completed, total: plan.steps.length })}
        </span>
        <Chevron className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      </button>
      {expanded && plan.blocked_by && (
        <p className="break-words border-t border-border/60 px-3 py-2 text-xs text-amber-700 dark:text-amber-400">
          {t("thread.composer.executionPlan.blockedBy", { tool: plan.blocked_by })}
        </p>
      )}
      <ol id={detailsId} hidden={!expanded} className="max-h-[min(11rem,24dvh)] overflow-y-auto border-t border-border/60 px-2 py-1">
        {plan.steps.map((step, index) => {
          const { icon: Icon, color } = stepAppearance[step.status];
          return (
            <li
              key={`${index}:${step.title}`}
              className={cn(
                "flex min-w-0 items-start gap-2 rounded-lg px-2 py-1.5 text-sm",
                step.status === "in_progress" && "bg-blue-500/8",
              )}
            >
              <Icon className={cn("mt-0.5 size-4 shrink-0", color)} aria-hidden />
              <span className="min-w-0 flex-1 break-words">{step.title}</span>
              <span className={cn("shrink-0 text-xs leading-5", color)}>
                {t(`thread.composer.executionPlan.${step.status}`)}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
