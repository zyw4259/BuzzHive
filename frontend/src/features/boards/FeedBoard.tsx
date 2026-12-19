import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useMemo } from "react";

import { ApiError, type Board, type FeedStatus, type Story } from "@/api/client";
import { boardQuery, storiesQuery } from "@/api/queries";
import { ReportButton } from "@/features/report/ReportButton";
import { formatAgo, formatEvery, formatMoment, safeHref } from "@/lib/format";
import { indexFeeds } from "@/lib/stories";
import { RANGES } from "@/lib/time";
import { Button } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { Notice } from "@/ui/Notice";
import { PlatformIcon } from "@/ui/PlatformIcon";
import { Skeleton } from "@/ui/Skeleton";

import { useBoards } from "./context";
import styles from "./FeedBoard.module.css";
import { FeedEntries, ListSkeleton } from "./FeedEntries";
import { FeedPicker } from "./FeedPicker";
import { FeedStats } from "./FeedStats";

const route = getRouteApi("/boards/feeds/$slug");

/** 快照时间精确到微秒，网址里的时刻只到秒：向上取整，保证落在那份快照之后。 */
const afterSnapshot = (captured: string) =>
  Math.ceil(Date.parse(captured) / 1000) * 1000;

/** 某个平台自己的榜单：完整内容，可以逐份快照往回翻。 */
export function FeedBoard() {
  const { slug } = route.useParams();
  const navigate = route.useNavigate();
  const { at, moment, now, range, cat, feeds, stories: shared } = useBoards();

  const board = useQuery(boardQuery(slug, at, range));
  // 跨平台的标记要看全部领域：一条快讯也可能同时上了微博
  const all = useQuery({ ...storiesQuery(at, undefined), enabled: !range && cat !== undefined });
  const stories = cat === undefined ? shared : all;

  const feed = board.data?.feed;
  const status = feeds?.find((item) => item.slug === slug);
  const source = status ?? feed;
  const siblings = useMemo(
    () =>
      (feeds ?? []).filter(
        (item) => item.source_slug === source?.source_slug,
      ),
    [feeds, source?.source_slug],
  );
  const cross = useMemo(
    () => crossIndex(range ? [] : stories.data?.stories ?? []),
    [stories.data, range],
  );
  const index = useMemo(
    () => indexFeeds(stories.data?.feeds ?? []),
    [stories.data],
  );

  useEffect(() => {
    if (feed) document.title = `${feed.name} - BuzzHive`;
  }, [feed]);

  if (board.error instanceof ApiError && board.error.status === 404) {
    return (
      <div className={styles.notice}>
        <Notice
          title="没有这个榜单"
          action={
            <Link
              to="/"
              search={(previous) => ({
                at: previous.at,
                range: previous.range,
                cat: previous.cat,
              })}
              className={styles.visit}
            >
              回到主榜
            </Link>
          }
        >
          地址里的榜单名 <code>{slug}</code>{" "}
          不在数据源目录里。它可能已经下线，或者地址写错了。
        </Notice>
      </div>
    );
  }

  const ranked = feed?.kind === "ranking";
  const title = status?.section && !range
    ? `${status.source_name} 日榜前 10`
    : source?.name;
  function switchFeed(next: string) {
    void navigate({
      to: "/feeds/$slug",
      params: { slug: next },
      search: (previous) => ({
        at: previous.at,
        range: previous.range,
        cat: previous.cat,
      }),
      resetScroll: false,
    });
  }

  return (
    <>
      <header className={styles.head}>
        {source ? (
          <PlatformIcon
            source={source.source_slug}
            name={source.source_name}
            size={46}
          />
        ) : (
          <Skeleton width="46px" height={46} />
        )}
        <div className={styles.heading}>
          <h2 className={styles.name}>
            {title ?? <Skeleton width="8em" height={24} />}
          </h2>
          <p className={`${styles.detail ?? ""} tnum`}>
            {describeFetch(board.data, status, now)}
          </p>
        </div>
        <div className={styles.actions}>
          {source && (
            <FeedPicker
              source={source.source_name}
              feeds={siblings}
              value={slug}
              onChange={switchFeed}
            />
          )}
          {source && (
            <ReportButton
              scope={{ src: source.source_slug }}
              sourceName={source.source_name}
              initialKind={slug === "github-trending-weekly" ? "weekly" : "daily"}
              moment={moment.queried}
            />
          )}
          {ranked && board.data && !range && (
            <span className={styles.steps}>
              <Button
                size="sm"
                variant="ghost"
                icon="back"
                disabled={board.data.previous_captured_at === null}
                onClick={() => {
                  const previous = board.data.previous_captured_at;
                  if (previous) moment.set(afterSnapshot(previous));
                }}
              >
                上一份
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={board.data.next_captured_at === null}
                onClick={() => {
                  const next = board.data.next_captured_at;
                  if (next) moment.set(afterSnapshot(next));
                }}
              >
                下一份
                <Icon name="forward" />
              </Button>
            </span>
          )}
          {feed && (
            <a
              className={styles.visit}
              href={safeHref(feed.source_homepage)}
              target="_blank"
              rel="noreferrer"
            >
              前往{/^[A-Za-z]/.test(feed.source_name) ? " " : ""}
              {feed.source_name}
              <Icon name="external" size={14} />
            </a>
          )}
        </div>
      </header>

      {board.data && (
        <FeedStats board={board.data} status={status} cross={cross} now={now} range={range} />
      )}
      <div className={styles.divide} />

      {board.isPending && <ListSkeleton />}

      {board.isError && !board.data && (
        <Notice
          tone="danger"
          title={board.error.message}
          action={
            <Button
              icon="refresh"
              onClick={() => {
                void board.refetch();
              }}
            >
              再试一次
            </Button>
          }
        />
      )}

      {board.data && range && board.data.entries.length === 0 ? (
        <Notice title={`近 ${RANGES[range].label} 没有收录到内容`} />
      ) : board.data && (
        <FeedEntries
          board={board.data}
          reference={moment.queried ?? now}
          stale={board.isPlaceholderData}
          live={moment.queried === null}
          cross={cross}
          feeds={index}
        />
      )}
    </>
  );
}

/** 条目 ID → 它所在的跨平台事件（只收录出现在不止一个平台上的事件）。 */
function crossIndex(stories: readonly Story[]): ReadonlyMap<string, Story> {
  const found = new Map<string, Story>();
  for (const story of stories) {
    if (story.sources < 2) continue;
    for (const member of story.members) found.set(member.item_id, story);
  }
  return found;
}

function describeFetch(
  board: Board | undefined,
  status: FeedStatus | undefined,
  now: number,
): string {
  if (!status) return " ";
  const fetched = status.last_success_at
    ? `最近一次抓取在 ${formatAgo(Date.parse(status.last_success_at), now)}`
    : "还没有成功抓取过";
  const every = `，${formatEvery(status.interval_sec)}一次`;
  const newest = board?.feed.kind !== "ranking" && board?.entries[0]?.hours == null ? board?.entries[0] : undefined;
  const latest = newest
    ? `；最新一条发于 ${formatMoment(Date.parse(newest.published_at ?? newest.first_seen_at), now)}`
    : "";
  return `${fetched}${every}${latest}`;
}
