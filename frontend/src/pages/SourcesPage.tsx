import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Fragment, useEffect } from "react";

import { api, type FeedStatus, type FetchRun } from "@/api/client";
import { feedsQuery, runsQuery } from "@/api/queries";
import { CATEGORIES } from "@/lib/board";
import { formatAgo, formatClock, formatEvery, formatFull, formatUntil } from "@/lib/format";
import { isLate } from "@/lib/health";
import { useNow } from "@/lib/hooks";
import { Button } from "@/ui/Button";
import { Notice } from "@/ui/Notice";
import { PlatformIcon } from "@/ui/PlatformIcon";
import { Skeleton } from "@/ui/Skeleton";
import { useToast } from "@/ui/Toast";

import styles from "./SourcesPage.module.css";

type Condition = "ok" | "stale" | "flaky" | "probing" | "tripped" | "off";

function conditionOf(feed: FeedStatus, now: number): Condition {
  if (!feed.enabled) return "off";
  if (feed.breaker_state === "open") return "tripped";
  if (feed.breaker_state === "half_open") return "probing";
  if (feed.consecutive_failures > 0) return "flaky";
  return isLate(feed, now) ? "stale" : "ok";
}

const CONDITION_TEXT: Record<Condition, string> = {
  ok: "正常",
  stale: "没在更新",
  flaky: "有失败",
  probing: "试探中",
  tripped: "已暂停",
  off: "已停用",
};

const OUTCOME_TEXT: Record<string, string> = {
  changed: "有更新",
  unchanged: "无变化",
  failed: "失败",
  drift: "页面结构变了",
};

/** 数据源页：每个榜单抓得怎么样，出了问题是什么问题，并且可以手动抓一次。 */
export function SourcesPage() {
  const feeds = useQuery(feedsQuery());
  const now = useNow(5000);

  useEffect(() => {
    document.title = "数据源 - BuzzHive";
  }, []);

  return (
    <div className={`page ${styles.page ?? ""}`}>
      <h1 className={styles.title}>数据源</h1>

      {feeds.isPending && (
        <div className={styles.loading} role="status" aria-label="正在加载">
          {Array.from({ length: 6 }, (_, index) => (
            <Skeleton key={index} height={20} width={`${92 - index * 7}%`} />
          ))}
        </div>
      )}

      {feeds.isError && !feeds.data && (
        <Notice
          tone="danger"
          title={feeds.error.message}
          action={
            <Button
              icon="refresh"
              onClick={() => {
                void feeds.refetch();
              }}
            >
              再试一次
            </Button>
          }
        />
      )}

      {feeds.data && (
        <>
          <p className={styles.summary}>{summarize(feeds.data, now)}</p>

          <div className={`card ${styles.scroller ?? ""}`}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">榜单</th>
                  <th scope="col">状况</th>
                  <th scope="col">上次成功</th>
                  <th scope="col">下次抓取</th>
                  <th scope="col">周期</th>
                  <th scope="col">最近的抓取</th>
                  <th scope="col">
                    <span className="visually-hidden">操作</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {CATEGORIES.map((category) => {
                  const rows = feeds.data.filter((feed) => feed.category === category.value);
                  if (rows.length === 0) return null;
                  return (
                    <Fragment key={category.value}>
                      <tr className={styles.groupRow}>
                        <th scope="colgroup" colSpan={7}>
                          {category.label}
                        </th>
                      </tr>
                      {rows.map((feed) => (
                        <FeedRow key={feed.slug} feed={feed} now={now} />
                      ))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          <p className={styles.legend} aria-hidden="true">
            <span data-outcome="changed">有更新</span>
            <span data-outcome="unchanged">无变化</span>
            <span data-outcome="failed">失败</span>
            <span className={styles.note}>每格是一次抓取，越靠右越新。</span>
          </p>
          <p className={styles.explain}>
            内容长时间不变的榜单会自动放慢抓取。连续失败 5
            次的榜单会暂停一段时间再试，其他榜单不受影响。
          </p>
        </>
      )}
    </div>
  );
}

function summarize(feeds: readonly FeedStatus[], now: number): string {
  const troubled = feeds.filter((feed) => {
    const condition = conditionOf(feed, now);
    return condition === "tripped" || condition === "probing" || condition === "flaky";
  });
  const stale = feeds.filter((feed) => conditionOf(feed, now) === "stale");
  const latest = Math.max(
    0,
    ...feeds.map((feed) => (feed.last_success_at ? Date.parse(feed.last_success_at) : 0)),
  );
  const recency = latest > 0 ? `最近一次成功抓取：${formatAgo(latest, now)}。` : "还没有成功抓取过。";
  if (troubled.length === 0 && stale.length === 0) return `${feeds.length} 个榜单全部正常。${recency}`;
  if (troubled.length === 0) {
    const hint = stale.length * 2 > feeds.length ? "采集进程可能没有在运行，" : "";
    return `${feeds.length} 个榜单都没有出错，但有 ${stale.length} 个超过两个抓取周期没有更新：${hint}在 backend 目录下执行 uv run buzzhive worker 即可恢复。${recency}`;
  }
  return `${feeds.length} 个榜单里有 ${troubled.length} 个抓取不顺利：${troubled
    .map((feed) => feed.name)
    .join("、")}。${recency}`;
}

function FeedRow({ feed, now }: { feed: FeedStatus; now: number }) {
  const condition = conditionOf(feed, now);
  const notify = useToast();
  const client = useQueryClient();

  const run = useMutation({
    mutationFn: () => api.runNow(feed.slug),
    onSuccess: (report) => {
      if (report.outcome === "changed") {
        notify(`${feed.name}：抓到 ${report.entry_count} 条，内容有更新`);
      } else if (report.outcome === "unchanged") {
        notify(`${feed.name}：内容和上次一样`);
      } else {
        notify(`${feed.name}：抓取失败。${report.error ?? ""}`, "danger");
      }
    },
    onError: (error) => {
      notify(`${feed.name}：${error.message}`, "danger");
    },
    onSettled: () => {
      // 这次抓取可能改变了榜单、时间线和状况，相关的数据都重新取
      for (const key of ["feeds", "runs", "wall", "stories", "board", "timeline"]) {
        void client.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  return (
    <tr className={styles.row}>
      <th scope="row" className={styles.name}>
        <Link to="/feeds/$slug" params={{ slug: feed.slug }} className={styles.link} viewTransition>
          <PlatformIcon source={feed.source_slug} name={feed.source_name} size={24} />
          {feed.name}
        </Link>
        {condition !== "ok" && feed.last_error && (
          <span className={styles.error} title={feed.last_error}>
            {feed.last_error}
          </span>
        )}
      </th>
      <td>
        <span className={styles.condition} data-condition={condition}>
          {CONDITION_TEXT[condition]}
          {condition === "flaky" && ` ${feed.consecutive_failures} 次`}
        </span>
      </td>
      <td className="tnum">
        {feed.last_success_at ? (
          <time dateTime={feed.last_success_at} title={formatFull(Date.parse(feed.last_success_at))}>
            {formatAgo(Date.parse(feed.last_success_at), now)}
          </time>
        ) : (
          <span className={styles.none}>还没有</span>
        )}
      </td>
      <td className="tnum">
        {feed.enabled ? (
          <time dateTime={feed.next_run_at} title={formatFull(Date.parse(feed.next_run_at))}>
            {formatUntil(Date.parse(feed.next_run_at), now)}
          </time>
        ) : (
          <span className={styles.none}>不抓取</span>
        )}
      </td>
      <td className="tnum">{formatEvery(feed.interval_sec)}</td>
      <td>
        <RunStrip slug={feed.slug} />
      </td>
      <td className={styles.action}>
        <Button
          size="sm"
          variant="ghost"
          icon="refresh"
          busy={run.isPending}
          onClick={() => {
            run.mutate();
          }}
          aria-label={`立即抓取${feed.name}`}
        >
          立即抓取
        </Button>
      </td>
    </tr>
  );
}

const STRIP_LENGTH = 24;

/** 最近若干次抓取的结果，一次一格，从左到右由旧到新。 */
function RunStrip({ slug }: { slug: string }) {
  const runs = useQuery(runsQuery(slug));
  if (!runs.data) return <span className={styles.strip} aria-hidden="true" />;

  const recent = [...runs.data].reverse(); // 接口返回的是从新到旧
  const failures = recent.filter((run) => run.outcome === "failed" || run.outcome === "drift").length;

  return (
    <span
      className={styles.strip}
      role="img"
      aria-label={`最近 ${recent.length} 次抓取，其中 ${failures} 次失败`}
    >
      {Array.from({ length: STRIP_LENGTH - recent.length }, (_, index) => (
        <i key={`pad-${index}`} data-outcome="none" />
      ))}
      {recent.map((run) => (
        <i key={run.started_at} data-outcome={run.outcome} title={describeRun(run)} />
      ))}
    </span>
  );
}

function describeRun(run: FetchRun): string {
  const outcome = OUTCOME_TEXT[run.outcome] ?? run.outcome;
  const when = formatClock(Date.parse(run.started_at));
  const detail = run.error ? `：${run.error}` : `，${run.entry_count} 条`;
  return `${when} ${outcome}${detail}，用时 ${run.duration_ms} 毫秒`;
}
