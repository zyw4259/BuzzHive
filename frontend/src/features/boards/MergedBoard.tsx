import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";

import type { Board } from "@/api/client";
import { storiesQuery, STORY_BATCH, wallQuery } from "@/api/queries";
import { RANGES } from "@/lib/time";
import { indexFeeds, sortStories, type StoryOrder } from "@/lib/stories";
import { useFlip } from "@/lib/useFlip";
import { ReportButton } from "@/features/report/ReportButton";
import { Button } from "@/ui/Button";
import { Notice } from "@/ui/Notice";
import { Segmented } from "@/ui/Segmented";
import { Skeleton } from "@/ui/Skeleton";

import { useBoards } from "./context";
import { HeatHelp } from "./HeatHelp";
import styles from "./MergedBoard.module.css";
import { StoryRow } from "./StoryRow";

const route = getRouteApi("/boards/");

const ORDERS = [
  { value: "heat", label: "按热度" },
  { value: "new", label: "最新上榜" },
] as const satisfies readonly { value: StoryOrder; label: string }[];

/** 一次多显示几件事。 */
const PAGE = 30;

/** 主榜：各平台合在一起，同一件事只出现一次，按跨平台热度排序。 */
export function MergedBoard() {
  const { at, cat, moment, range } = useBoards();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const order: StoryOrder = search.sort === "new" ? "new" : "heat";

  const listKey = `${cat ?? "all"}:${order}:${range ?? "snapshot"}`;
  const [paging, setPaging] = useState({ key: listKey, count: PAGE });
  const count = paging.key === listKey ? paging.count : PAGE;
  const limit = Math.ceil(count / STORY_BATCH) * STORY_BATCH;
  const stories = useQuery(storiesQuery(at, cat, range, order, limit));
  const wall = useQuery(wallQuery(at));

  useEffect(() => {
    document.title = "BuzzHive 热榜";
  }, []);

  const feeds = useMemo(
    () => indexFeeds(stories.data?.feeds ?? []),
    [stories.data],
  );
  const list = useMemo(
    () => range ? stories.data?.stories ?? [] : sortStories(stories.data?.stories ?? [], order),
    [stories.data, order, range],
  );
  const boards = useMemo(
    () =>
      new Map<string, Board>(
        (wall.data?.boards ?? []).map((board) => [board.feed.slug, board]),
      ),
    [wall.data],
  );

  const total = (cat ? stories.data?.counts[cat] : stories.data?.total) ?? list.length;
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());

  const visible = list.slice(0, count);
  const flip = useFlip<HTMLOListElement>(
    visible.map((story) => story.id).join(" "),
  );
  const sample = list.find((story) => story.sources > 1) ?? list[0];

  const toggle = (id: string) => {
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  };

  return (
    <>
      <div className={styles.head}>
        <Segmented
          variant="plain"
          label="排序"
          options={ORDERS}
          value={order}
          onChange={(next) => {
            void navigate({
              search: (current) => ({
                ...current,
                sort: next === "new" ? "new" : undefined,
              }),
              replace: true,
              resetScroll: false,
            });
          }}
        />
        <div className={styles.tools}>
          <ReportButton scope={{ cat }} moment={moment.queried} compact />
          <HeatHelp sample={sample} feeds={feeds} range={range} />
        </div>
      </div>

      {stories.isPending && <ListSkeleton />}

      {stories.isError && !stories.data && (
        <Notice
          tone="danger"
          title={stories.error.message}
          action={
            <Button
              icon="refresh"
              onClick={() => {
                void stories.refetch();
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

      {stories.data && list.length === 0 && range && (
        <Notice title={`近 ${RANGES[range].label} 没有收录到内容`} />
      )}
      {stories.data && list.length === 0 && !range && (
        <Notice
          title={
            moment.queried === null
              ? "还没有抓到任何内容"
              : "这个时刻还没有内容"
          }
        >
          {moment.queried === null ? (
            <>
              在 <code>backend</code> 目录下执行{" "}
              <code>uv run buzzhive worker</code>
              ，它会按各榜单的周期自动抓取。第一轮大约需要半分钟，这个页面会自己更新。
            </>
          ) : (
            "回看的时刻早于第一次抓取。把时间线往右拖一些。"
          )}
        </Notice>
      )}

      {list.length > 0 && (
        <ol
          ref={flip}
          className={styles.list}
          data-stale={stories.isPlaceholderData}
        >
          {visible.map((story, index) => (
            <li key={story.id} data-flip-key={story.id} className={styles.item}>
              <StoryRow
                story={story}
                position={index + 1}
                feeds={feeds}
                boards={boards}
                open={open.has(story.id)}
                onToggle={() => {
                  toggle(story.id);
                }}
              />
            </li>
          ))}
        </ol>
      )}

      {(count < total || stories.isPlaceholderData && list.length < count) && (
        <button
          type="button"
          className={styles.more}
          disabled={stories.isPlaceholderData}
          onClick={() => {
            setPaging({ key: listKey, count: count + PAGE });
          }}
        >
          {stories.isPlaceholderData ? "正在加载…" : `再看 ${String(Math.min(PAGE, total - count))} 条`}
          <span className="tnum">还有 {total - visible.length} 条</span>
        </button>
      )}
    </>
  );
}

function ListSkeleton() {
  return (
    <div className={styles.skeleton} role="status" aria-label="正在加载">
      {Array.from({ length: 8 }, (_, index) => (
        <div key={index} className={styles.ghost}>
          <Skeleton width="26px" height={20} />
          <div>
            <Skeleton width={`${72 - ((index * 29) % 34)}%`} height={18} />
            <Skeleton width={`${40 - ((index * 17) % 20)}%`} />
          </div>
          <Skeleton width="92px" height={30} />
        </div>
      ))}
    </div>
  );
}
