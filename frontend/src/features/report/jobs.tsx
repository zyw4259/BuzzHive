import { useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  api,
  type Edition,
  editionEventsUrl,
  type EditionKind,
  type EditionProgress,
} from "@/api/client";
import { reportTitle } from "@/lib/report";
import { useToast } from "@/ui/Toast";

/** 一份正在生成（或刚生成完）的报告。 */
export interface ReportJob {
  id: string;
  scope: string;
  kind: EditionKind;
  period: string;
  /** 全网日报、微博周报 */
  title: string;
  status: "queued" | "running" | "published" | "failed";
  progress: EditionProgress | null;
  /** 开始生成的时刻（按本机的钟），用来走秒 */
  startedAt: number;
  /** 结束之后的那一版：标题、报告的地址、失败的原因都在上面 */
  result: Edition | null;
  /** 结果有没有被看到。没看到的，按钮上亮着灯 */
  seen: boolean;
}

interface ReportJobs {
  jobs: readonly ReportJob[];
  /** 开始盯着这一版：订阅它的进度，结束时提醒 */
  track: (edition: Edition) => void;
  /** 这个范围的面板开着（或关上了）。开着的时候结果当场看得到，不再另外提醒 */
  watch: (scope: string, open: boolean) => void;
}

const ReportJobsContext = createContext<ReportJobs | null>(null);

const isActive = (status: string) =>
  status === "queued" || status === "running";
/** 进度靠 SSE 推；多久没收到就自己去取一次（浏览器不支持、或连接被中间的代理拦住时靠它往前走） */
const POLL_MS = 3000;
const QUIET_MS = 6000;

/**
 * 生成是后台任务，可能要一两分钟。读者点了「生成」就可以关掉面板、换一张榜接着看：
 * 这里在整个页面的外层记着哪些报告正在生成，订阅它们的进度，写好了用一条轻提示叫人。
 */
export function ReportJobsProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<readonly ReportJob[]>([]);
  const client = useQueryClient();
  const notify = useToast();
  const watching = useRef(new Set<string>());
  const subscriptions = useRef(new Map<string, () => void>());
  const settled = useRef(new Set<string>());

  const patch = useCallback(
    (id: string, change: (job: ReportJob) => ReportJob) => {
      setJobs((current) =>
        current.map((job) => (job.id === id ? change(job) : job)),
      );
    },
    [],
  );

  const settle = useCallback(
    (id: string, edition: Edition) => {
      if (settled.current.has(id)) return;
      settled.current.add(id);
      subscriptions.current.get(id)?.();
      subscriptions.current.delete(id);

      const open = watching.current.has(edition.scope_key);
      const status = edition.status === "published" ? "published" : "failed";
      patch(id, (job) => ({ ...job, status, result: edition, seen: open }));
      void client.invalidateQueries({ queryKey: ["shelf"] });
      void client.invalidateQueries({ queryKey: ["editions"] });
      if (open) return;
      const title = reportTitle(edition.scope_label, edition.period.kind);
      if (status === "published" && edition.report) {
        notify(`${title}写好了`, "plain", {
          label: "打开报告",
          href: edition.report.url,
        });
      } else {
        notify(`${title}没有生成出来`, "danger");
      }
    },
    [client, notify, patch],
  );

  const subscribe = useCallback(
    (id: string) => {
      let heard = Date.now();
      const source =
        typeof EventSource === "undefined"
          ? null
          : new EventSource(editionEventsUrl(id));

      const refresh = () => {
        api
          .edition(id)
          .then((edition) => {
            if (!isActive(edition.status)) settle(id, edition);
            else if (edition.progress) {
              const progress = edition.progress;
              patch(id, (job) => ({
                ...job,
                status: progress.status === "queued" ? "queued" : "running",
                progress,
              }));
            }
          })
          .catch(() => undefined); // 这一次没取到，下一轮再取
      };
      const onProgress = (event: MessageEvent<string>) => {
        heard = Date.now();
        try {
          const progress = JSON.parse(event.data) as EditionProgress;
          if (isActive(progress.status)) {
            patch(id, (job) => ({
              ...job,
              status: progress.status === "queued" ? "queued" : "running",
              progress,
            }));
          }
        } catch {
          // 不是完整的一条，等下一条
        }
      };
      source?.addEventListener("progress", onProgress);
      source?.addEventListener("done", refresh);
      const timer = window.setInterval(() => {
        if (source === null || Date.now() - heard > QUIET_MS) refresh();
      }, POLL_MS);

      return () => {
        window.clearInterval(timer);
        source?.close();
      };
    },
    [patch, settle],
  );

  const track = useCallback(
    (edition: Edition) => {
      if (!isActive(edition.status) || subscriptions.current.has(edition.id))
        return;
      const job: ReportJob = {
        id: edition.id,
        scope: edition.scope_key,
        kind: edition.period.kind,
        period: edition.period.key,
        title: reportTitle(edition.scope_label, edition.period.kind),
        status: edition.status === "queued" ? "queued" : "running",
        progress: edition.progress,
        startedAt: Date.now() - (edition.progress?.elapsed_ms ?? 0),
        result: null,
        seen: false,
      };
      // 同一期重新生成时，旧的那条记录让位
      setJobs((current) => [
        ...current.filter(
          (other) =>
            !(
              other.scope === job.scope &&
              other.kind === job.kind &&
              other.period === job.period
            ),
        ),
        job,
      ]);
      subscriptions.current.set(edition.id, subscribe(edition.id));
    },
    [subscribe],
  );

  const watch = useCallback((scope: string, open: boolean) => {
    if (open) {
      watching.current.add(scope);
      setJobs((current) =>
        current.some(
          (job) => job.scope === scope && !job.seen && !isActive(job.status),
        )
          ? current.map((job) =>
              job.scope === scope && !isActive(job.status)
                ? { ...job, seen: true }
                : job,
            )
          : current,
      );
    } else {
      watching.current.delete(scope);
    }
  }, []);

  // 页面关掉时把连接都断开
  useEffect(() => {
    const active = subscriptions.current;
    return () => {
      for (const stop of active.values()) stop();
      active.clear();
    };
  }, []);

  const value = useMemo(() => ({ jobs, track, watch }), [jobs, track, watch]);
  return (
    <ReportJobsContext.Provider value={value}>
      {children}
    </ReportJobsContext.Provider>
  );
}

export function useReportJobs(): ReportJobs {
  const value = useContext(ReportJobsContext);
  if (!value) throw new Error("useReportJobs 要在 ReportJobsProvider 里面用");
  return value;
}
