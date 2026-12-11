import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo } from "react";

import type { Board } from "@/api/client";
import { feedsQuery, timelineQuery, wallQuery } from "@/api/queries";
import { Lane, LaneSkeleton } from "@/features/board/Lane";
import { Clock } from "@/features/timeline/Clock";
import { StickyScrubber, TimeControls } from "@/features/timeline/TimeBar";
import { CATEGORIES, type Category } from "@/lib/board";
import { useMoment, useNow } from "@/lib/hooks";
import { buildTimeline, DEFAULT_RANGE, fromParam, type RangeKey, toParam } from "@/lib/time";
import { Button } from "@/ui/Button";
import { Notice } from "@/ui/Notice";
import { Segmented } from "@/ui/Segmented";

import styles from "./WallPage.module.css";

const route = getRouteApi("/");

const FILTERS = [{ value: "all", label: "全部" }, ...CATEGORIES] as const;
type Filter = (typeof FILTERS)[number]["value"];

/** 首页：所有榜单在某一时刻的样子。 */
export function WallPage() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const now = useNow();
  const range = search.range ?? DEFAULT_RANGE;
  const filter: Filter = search.cat ?? "all";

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

  const wall = useQuery(wallQuery(at));
  const timelineData = useQuery(timelineQuery(range));
  const feeds = useQuery(feedsQuery());
  const timeline = useMemo(
    () => (timelineData.data ? buildTimeline(timelineData.data) : undefined),
    [timelineData.data],
  );

  useEffect(() => {
    document.title = "BuzzHive 热榜";
  }, []);

  const setSearch = (patch: { cat?: Category | undefined; range?: RangeKey | undefined }) => {
    void navigate({
      search: (current) => ({ ...current, ...patch }),
      replace: true,
      resetScroll: false,
    });
  };

  const health = useMemo(
    () => new Map((feeds.data ?? []).map((feed) => [feed.slug, feed])),
    [feeds.data],
  );
  const groups = useMemo(() => groupByCategory(wall.data?.boards ?? [], filter), [wall.data, filter]);
  const nothingYet =
    wall.data !== undefined && wall.data.boards.every((board) => board.entries.length === 0);

  return (
    <>
      <h1 className="visually-hidden">各平台热榜</h1>

      <div className={`page ${styles.masthead ?? ""}`}>
        <Clock moment={moment.shown} now={now} />
        <TimeControls
          scrubbed={moment.shown !== null}
          onLive={() => {
            moment.set(null);
          }}
          range={range}
          onRange={(next) => {
            setSearch({ range: next === DEFAULT_RANGE ? undefined : next });
          }}
        />
      </div>

      <StickyScrubber
        timeline={timeline}
        loading={timelineData.isPending}
        value={moment.shown}
        onChange={moment.set}
        label="回看的时刻"
      />

      <div className="page">
        <div className={styles.filter}>
          <Segmented
            label="领域"
            options={FILTERS}
            value={filter}
            onChange={(next) => {
              setSearch({ cat: next === "all" ? undefined : next });
            }}
          />
        </div>

        {wall.isPending && <WallSkeleton />}

        {wall.isError && !wall.data && (
          <Notice
            tone="danger"
            title={wall.error.message}
            action={
              <Button
                icon="refresh"
                onClick={() => {
                  void wall.refetch();
                }}
              >
                再试一次
              </Button>
            }
          >
            页面需要 BuzzHive 的接口进程在运行。在 <code>backend</code> 目录下执行{" "}
            <code>uv run buzzhive api</code>，然后回到这里再试。
          </Notice>
        )}

        {nothingYet && moment.shown === null && (
          <Notice title="还没有抓到任何内容">
            在 <code>backend</code> 目录下执行 <code>uv run buzzhive worker</code>
            ，它会按各榜单的周期自动抓取。第一轮大约需要半分钟，这个页面会自己更新。
          </Notice>
        )}

        {wall.data && !(nothingYet && moment.shown === null) && (
          <div className={styles.groups} data-stale={wall.isPlaceholderData}>
            {groups.map((group) => (
              <section key={group.value} className={styles.group} aria-label={group.label}>
                {filter === "all" && <h2 className={styles.heading}>{group.label}</h2>}
                <div className={styles.lanes}>
                  {group.boards.map((board) => (
                    <Lane
                      key={board.feed.slug}
                      board={board}
                      moment={moment.queried}
                      now={now}
                      health={health.get(board.feed.slug)}
                      search={{ at: search.at, range: search.range }}
                    />
                  ))}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

function groupByCategory(boards: readonly Board[], filter: Filter) {
  return CATEGORIES.filter((category) => filter === "all" || filter === category.value)
    .map((category) => ({
      ...category,
      boards: boards.filter((board) => board.feed.category === category.value),
    }))
    .filter((group) => group.boards.length > 0);
}

function WallSkeleton() {
  return (
    <div className={styles.groups} role="status" aria-label="正在加载">
      <div className={styles.group}>
        <div className={styles.lanes}>
          {Array.from({ length: 8 }, (_, index) => (
            <LaneSkeleton key={index} />
          ))}
        </div>
      </div>
    </div>
  );
}
