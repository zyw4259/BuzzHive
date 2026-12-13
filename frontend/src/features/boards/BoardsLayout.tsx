import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Outlet, useParams } from "@tanstack/react-router";
import { useCallback, useMemo } from "react";

import { feedsQuery, storiesQuery, timelineQuery, wallQuery } from "@/api/queries";
import { formatDay, formatClock, formatSpanShort } from "@/lib/format";
import { useMoment, useNow } from "@/lib/hooks";
import { buildTimeline, DEFAULT_RANGE, fromParam, toParam } from "@/lib/time";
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
  const navigate = route.useNavigate();
  const { slug } = useParams({ strict: false });
  const now = useNow();
  const range = search.range ?? DEFAULT_RANGE;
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

  const stories = useQuery(storiesQuery(at, cat));
  const wall = useQuery(wallQuery(at));
  const feeds = useQuery(feedsQuery());
  // 地址里的榜单不存在时，时间线退回全站的，回看仍然可用
  const known = slug !== undefined && (feeds.data?.some((feed) => feed.slug === slug) ?? true);
  const timelineData = useQuery(timelineQuery(range, known ? slug : undefined));
  const timeline = useMemo(
    () => (timelineData.data ? buildTimeline(timelineData.data) : undefined),
    [timelineData.data],
  );

  const { shown, queried, set } = moment;
  const state = useMemo<BoardsState>(
    () => ({ moment: { shown, queried, set }, at, now, cat }),
    [shown, queried, set, at, now, cat],
  );
  const live = moment.shown === null;

  const summary = useMemo(() => {
    const data = stories.data;
    if (!data) return null;
    const platforms = new Set(data.feeds.map((feed) => feed.source_slug)).size;
    const multi = data.stories.filter((story) => story.sources > 1).length;
    return { platforms, count: data.stories.length, multi };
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
                  {summary.platforms} 个平台{live ? "此刻" : "那时"}在榜的{" "}
                  <b className="tnum">{summary.count}</b> 件事，其中{" "}
                  <b className={`${styles.amber ?? ""} tnum`}>{summary.multi}</b>{" "}
                  件同时出现在几个平台。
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
                  search: { at: search.at, range: search.range, cat: next === "all" ? undefined : next },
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
            range={range}
            onRange={(next) => {
              void navigate({
                search: (current) => ({ ...current, range: next === DEFAULT_RANGE ? undefined : next }),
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
