import { skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, type EditionBrief, type EditionKind, type ShelfSlot } from "@/api/client";
import { editorialQuery, recentEditionsQuery, shelfQuery } from "@/api/queries";
import { useNow } from "@/lib/hooks";
import {
  periodNearness, reportTitle, type ScopeChoice, scopeKey, scopeName, slotAt, viewOf,
} from "@/lib/report";

import { useReportJobs } from "./jobs";
import { isActive } from "./progress";

export interface ReportSelection {
  scope: ScopeChoice;
  sourceName?: string | undefined;
  initialKind: EditionKind;
  /** 正在看的时刻；null 表示现在 */
  moment: number | null;
  open: boolean;
}

/** 面板上要用到的「一版」：报架上的摘要，或者刚生成完的那一版，取它们共有的几项。 */
export type Issue = Pick<
  EditionBrief,
  | "id"
  | "status"
  | "revision"
  | "final"
  | "headline"
  | "writer"
  | "model"
  | "report"
  | "finished_at"
>;

/** 档期选择、报架与后台任务的协调逻辑。 */
export function useReportPanel({ scope, sourceName, initialKind, moment, open }: ReportSelection) {
  const key = scopeKey(scope);
  const [kind, setKind] = useState<EditionKind>(initialKind);
  // 读者自己翻到的那一期；null 表示跟着正在看的时刻走
  const [picked, setPicked] = useState<string | null>(null);
  const now = useNow();
  const client = useQueryClient();
  const { jobs, track } = useReportJobs();

  const editorial = useQuery({ ...editorialQuery(), enabled: open });
  const shelf = useQuery({ ...shelfQuery(key), enabled: open });
  const recent = useQuery({ ...recentEditionsQuery(), enabled: open });

  const slots: readonly ShelfSlot[] =
    (kind === "daily" ? shelf.data?.daily : shelf.data?.weekly) ?? [];
  const chosen =
    picked === null
      ? -1
      : slots.findIndex((slot) => slot.period.key === picked);
  const index = chosen >= 0 ? chosen : slotAt(slots, moment ?? now);
  const slot = slots[index];
  const periodKey = slot?.period.key;

  const tracked = jobs.find(
    (other) =>
      other.scope === key && other.kind === kind && other.period === periodKey,
  );
  // 当前报架可能出现了其他页面新生成的版本，不能一直用旧任务覆盖它。
  const latest = slot?.edition;
  const job = tracked?.result && latest && latest.revision > tracked.result.revision
    ? undefined : tracked;
  const orphan = !job && latest && isActive(latest.status) ? latest.id : undefined;
  const recovery = useQuery({
    queryKey: ["edition", orphan],
    queryFn: orphan ? ({ signal }) => api.edition(orphan, signal) : skipToken,
    enabled: open && !!orphan,
  });
  const recovered = recovery.data;
  useEffect(() => {
    if (recovered && isActive(recovered.status)) track(recovered);
  }, [recovered, track]);

  const result = job?.result ?? recovered;
  const issue: Issue | null = result
    ? { ...result, headline: result.content?.headline ?? null }
    : (latest ?? null);
  const view = job && !job.result ? "working" : viewOf(slot, issue);

  const request = useMutation({
    mutationFn: (period: string) =>
      api.requestEdition({ kind, period, scope: key }),
    onSuccess: (edition) => {
      track(edition);
      void client.invalidateQueries({ queryKey: ["shelf", key] });
    },
  });

  function chooseKind(next: EditionKind) {
    request.reset();
    setKind(next);
    setPicked(null);
  }

  const label = editorial.data?.scopes.find((item) => item.key === key);
  const name = label?.label ?? scopeName(scope, sourceName);
  const title = reportTitle(name, kind);
  const unit = kind === "daily" ? "天" : "周";
  const nearness = slot ? periodNearness(kind, slots.length - 1 - index) : null;

  const step = (delta: number) => {
    const next = slots[index + delta];
    if (!next) return;
    request.reset();
    setPicked(next.period.key);
  };
  const generate = () => {
    if (periodKey !== undefined) request.mutate(periodKey);
  };

  const others = (recent.data ?? [])
    .filter((item) => item.report && item.id !== issue?.id)
    .slice(0, 4);

  return {
    editorial, shelf, label, name, title, kind, chooseKind, index, slots, slot, unit, nearness,
    step, view, issue, job, request, recovery, generate, others,
  };
}
