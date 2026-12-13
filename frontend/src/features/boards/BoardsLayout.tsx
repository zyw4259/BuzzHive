import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Outlet, useNavigate, useParams } from "@tanstack/react-router";
import { useCallback, useMemo } from "react";

import { feedsQuery, storiesQuery, timelineQuery, wallQuery } from "@/api/queries";
import { formatDay, formatClock, formatSpanShort } from "@/lib/format";
import { useMoment, useNow } from "@/lib/hooks";
import { buildTimeline, DEFAULT_TIMELINE_RANGE, fromParam, RANGES, toParam } from "@/lib/time";
import { Icon } from "@/ui/Icon";

import styles from "./BoardsLayout.module.css";
import { CategoryTabs, TITLES } from "./CategoryTabs";
import { BoardsContext, type BoardsState } from "./context";
import { Rail } from "./Rail";
import { SourceChips } from "./SourceChips";
import { TimeCard } from "./TimeCard";

const route = getRouteApi("/boards");

/**
 * 热榜的外层：页头（领域与时间卡片）、来源一排、中间一张卡片、右栏。
 * 中间的卡片里是主榜或某个平台的榜单，由子路由决定；其余部分切换视图时不动。
 */
export function BoardsLayout() {
  const search = route.useSearch();
  const { slug } = useParams({ strict: false });
  // 时间控件只改查询参数，不能把当前平台页导航回外层路由的根路径。
  const navigate = useNavigate({ from: slug === undefined ? "/" : "/feeds/$slug" });
  const now = useNow();
  const timelineRange = search.range ?? DEFAULT_TIMELINE_RANGE;
  const cat = search.cat;

  const commit = useCallback(
    (time: number | null) => {
      void navigate({
        search: (current) => ({ ...current, at: time === null ? undefined : toParam(time) }),
        replace: true,
        resetScroll: false,
      });
    },
    [navigate],
  );
  const moment = useMoment(fromParam(search.at), commit);
  const at = moment.queried === null ? undefined : toParam(moment.queried);

  const range = at ? undefined : search.range;
  const stories = useQuery(storiesQuery(at, cat, range, search.sort));
  const wall = useQuery(wallQuery(at));
  const feeds = useQuery(feedsQuery());
  // 地址里的榜单不存在时，时间线退回全站的，回看仍然可用
  const known = slug !== undefined && (feeds.data?.some((feed) => feed.slug === slug) ?? true);
  const timelineData = useQuery(timelineQuery(timelineRange, known ? slug : undefined));
  const timeline = useMemo(
    () => (timelineData.data ? buildTimeline(timelineData.data) : undefined),
    [timelineData.data],
  );

  const { shown, queried, set } = moment;
  const state = useMemo<BoardsState>(
    () => ({ moment: { shown, queried, set }, at, now, cat, range }),
    [shown, queried, set, at, now, cat, range],
  );
  const live = moment.shown === null;

  const summary = useMemo(() => {
    const data = stories.data;
    if (!data) return null;
    const platforms = new Set(data.feeds.map((feed) => feed.source_slug)).size;
    const count = data.category === null ? data.total : data.counts[data.category] ?? 0;
    return { platforms, count, multi: data.multi_source };
  }, [stories.data]);

  return (
    <BoardsContext value={state}>
      <div className="page">
        <section className={styles.hero}>
          <div className={styles.heading}>
            <h1 className={styles.title}>{TITLES[cat ?? "all"]}</h1>
            <p className={styles.sub}>
              {summary ? (
                <>
                  {summary.platforms} 个平台{range ? `近 ${RANGES[range].label}收录的` : live ? "此刻在榜的" : "那时在榜的"}{" "}
                  <b className="tnum">{summary.count}</b> 件事，其中{" "}
                  <b className={`${styles.amber ?? ""} tnum`}>{summary.multi}</b>{" "}
                  件{range ? "在多个平台出现过" : "同时出现在几个平台"}。
                </>
              ) : (
                " "
              )}
            </p>
            <CategoryTabs
              value={cat ?? "all"}
              counts={stories.data ? { all: stories.data.total, ...stories.data.counts } : undefined}
              onChange={(next) => {
                void navigate({
                  to: "/",
                  search: { ...search, cat: next === "all" ? undefined : next },
                  resetScroll: false,
                });
              }}
            />
          </div>
          <TimeCard
            moment={moment.shown}
            now={now}
            onChange={moment.set}
            timeline={timeline}
            loading={timelineData.isPending}
            range={search.range}
            onRange={(next) => {
              void navigate({
                search: (current) => ({ ...current, range: next }),
                replace: true,
                resetScroll: false,
              });
            }}
          />
        </section>

        <SourceChips feeds={feeds.data} cat={cat} current={slug} />

        <div className={styles.grid}>
          <section className={`card ${styles.board ?? ""}`}>
            {!live && moment.shown !== null && (
              <div className={styles.travel} role="status">
                <Icon name="history" />
                <p>
                  正在看{" "}
                  <b className="tnum">
                    {formatDay(moment.shown)} {formatClock(moment.shown)}
                  </b>{" "}
                  的榜单
                  <span className={styles.ago}>，{formatSpanShort(now - moment.shown)}前</span>
                </p>
                <button
                  type="button"
                  onClick={() => {
                    moment.set(null);
                  }}
                >
                  回到现在
                </button>
              </div>
            )}
            <Outlet />
          </section>
          <Rail
            rolling={range !== undefined}
            boards={wall.data?.boards}
            feeds={feeds.data}
            cat={cat}
            current={slug}
            moment={moment.queried}
            now={now}
          />
        </div>
      </div>
    </BoardsContext>
  );
}
