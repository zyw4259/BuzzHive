import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type CSSProperties, useCallback, useEffect, useMemo } from "react";

import { ApiError, type Board, type Entry } from "@/api/client";
import { boardQuery, feedsQuery, timelineQuery } from "@/api/queries";
import { MovementMark } from "@/features/board/MovementMark";
import { StickyScrubber, TimeControls } from "@/features/timeline/TimeBar";
import { factsOf, flagOf, heatRatio, movementOf, peakHeat, textOf } from "@/lib/board";
import {
  formatClock,
  formatCount,
  formatDay,
  formatEvery,
  formatMoment,
  formatSpan,
  formatSpanShort,
  safeHref,
} from "@/lib/format";
import { useMoment, useNow } from "@/lib/hooks";
import { buildTimeline, DEFAULT_RANGE, fromParam, toParam } from "@/lib/time";
import { useFlip } from "@/lib/useFlip";
import type { FeedSearch } from "@/router";
import { Button } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { Notice } from "@/ui/Notice";
import { Skeleton } from "@/ui/Skeleton";

import styles from "./FeedPage.module.css";

const route = getRouteApi("/feeds/$slug");

/** 快照时间精确到微秒，网址里的时刻只到秒：向上取整，保证落在那份快照之后。 */
const afterSnapshot = (captured: string) => Math.ceil(Date.parse(captured) / 1000) * 1000;

/** 单个榜单的完整内容，可以逐份快照往回翻。 */
export function FeedPage() {
  const { slug } = route.useParams();
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const now = useNow();
  const range = search.range ?? DEFAULT_RANGE;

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

  const board = useQuery(boardQuery(slug, at));
  const timelineData = useQuery(timelineQuery(range, slug));
  const feeds = useQuery(feedsQuery());
  const timeline = useMemo(
    () => (timelineData.data ? buildTimeline(timelineData.data) : undefined),
    [timelineData.data],
  );
  const health = feeds.data?.find((feed) => feed.slug === slug);
  const feed = board.data?.feed;

  useEffect(() => {
    if (feed) document.title = `${feed.name} - BuzzHive`;
  }, [feed]);

  if (board.error instanceof ApiError && board.error.status === 404) {
    return (
      <div className="page">
        <Notice title="没有这个榜单" action={<BackLink search={search} />}>
          地址里的榜单名 <code>{slug}</code> 不在数据源目录里。它可能已经下线，或者地址写错了。
        </Notice>
      </div>
    );
  }

  const live = moment.shown === null;
  const ranked = feed?.kind === "ranking";

  return (
    <>
      <div className={`page ${styles.head ?? ""}`}>
        <BackLink search={search} />

        <div className={styles.titleRow}>
          <div className={styles.titleBlock}>
            <h1 className={styles.title}>{feed ? feed.name : <Skeleton width="6em" height={36} />}</h1>
            {feed && (
              <p className={styles.lede}>
                来自{" "}
                <a href={safeHref(feed.source_homepage)} target="_blank" rel="noreferrer">
                  {feed.source_name}
                  <Icon name="external" size={12} />
                </a>
                {health && `，${formatEvery(health.interval_sec)}抓取一次`}
                {health && health.breaker_state !== "closed" && (
                  <Link to="/sources" className={styles.blocked}>
                    <Icon name="alert" size={13} />
                    目前抓取受阻
                  </Link>
                )}
              </p>
            )}
          </div>

          <p className={styles.moment}>
            {live && <span className={styles.pulse} aria-hidden="true" />}
            <span className={styles.state}>{live ? "现在" : "回看"}</span>
            <time className="tnum" dateTime={new Date(moment.shown ?? now).toISOString()}>
              {formatMoment(moment.shown ?? now, now)}
            </time>
            {!live && moment.shown !== null && (
              <span className={styles.ago}>{formatSpan(now - moment.shown)}前</span>
            )}
          </p>
        </div>

        <div className={styles.controlRow}>
          <TimeControls
            scrubbed={!live}
            onLive={() => {
              moment.set(null);
            }}
            range={range}
            onRange={(next) => {
              void navigate({
                search: (current) => ({ ...current, range: next === DEFAULT_RANGE ? undefined : next }),
                replace: true,
                resetScroll: false,
              });
            }}
          >
            {ranked && board.data && (
              <div className={styles.steps}>
                <Button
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
              </div>
            )}
          </TimeControls>
        </div>
      </div>

      <StickyScrubber
        timeline={timeline}
        loading={timelineData.isPending}
        value={moment.shown}
        onChange={moment.set}
        label="回看的时刻"
      />

      <div className="page">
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

        {board.data && (
          <BoardList
            board={board.data}
            reference={moment.queried ?? now}
            stale={board.isPlaceholderData}
            live={moment.queried === null}
          />
        )}
      </div>
    </>
  );
}

function BackLink({ search }: { search: FeedSearch }) {
  return (
    <Link to="/" search={{ at: search.at }} className={styles.back} viewTransition>
      <Icon name="back" size={14} />
      热榜
    </Link>
  );
}

interface BoardListProps {
  board: Board;
  /** 正在看的时刻（毫秒）；「在榜多久」相对它来算 */
  reference: number;
  stale: boolean;
  live: boolean;
}

function BoardList({ board, reference, stale, live }: BoardListProps) {
  const peak = peakHeat(board.entries);
  const list = useFlip<HTMLOListElement>(board.entries.map((entry) => entry.item_id).join(" "));
  const ranked = board.feed.kind === "ranking";

  if (board.entries.length === 0) {
    return (
      <Notice title={live ? "还没有抓到内容" : "这个时刻还没有内容"}>
        {live
          ? "这个榜单还没有成功抓取过。可以到「数据源」页面看看它的状况，或者手动抓取一次。"
          : "回看的时刻早于这个榜单的第一次抓取。把时间线往右拖一些。"}
      </Notice>
    );
  }

  return (
    <>
      {ranked && board.captured_at && (
        <p className={styles.caption}>
          {formatMoment(Date.parse(board.captured_at), reference)} 的榜单，共 {board.entries.length} 条
          {board.previous_captured_at === null && "。这是最早的一份，没有更早的可以比较位次"}
        </p>
      )}
      <ol ref={list} className={styles.list} data-stale={stale}>
        {board.entries.map((entry, index) => (
          <li key={entry.item_id} data-flip-key={entry.item_id}>
            <EntryRow
              entry={entry}
              board={board}
              ratio={heatRatio(entry, peak)}
              reference={reference}
              newDay={startsNewDay(entry, board.entries[index - 1], reference)}
            />
          </li>
        ))}
      </ol>
    </>
  );
}

const timeOf = (entry: Entry) => Date.parse(entry.published_at ?? entry.first_seen_at);
const dayOf = (time: number) => new Date(time).toDateString();

/** 快讯按时间倒序排。日期只在每一天的第一条上写一次，而不是每条都写。 */
function startsNewDay(entry: Entry, previous: Entry | undefined, reference: number): boolean {
  const day = dayOf(timeOf(entry));
  return day !== (previous ? dayOf(timeOf(previous)) : dayOf(reference));
}

interface EntryRowProps {
  entry: Entry;
  board: Board;
  ratio: number;
  reference: number;
  /** 这一条和上一条不在同一天（只对快讯有意义） */
  newDay: boolean;
}

function EntryRow({ entry, board, ratio, reference, newDay }: EntryRowProps) {
  const { feed } = board;
  const ranked = feed.kind === "ranking";
  const flag = flagOf(entry);
  const facts = factsOf(entry, feed.heat_label);
  const { title, excerpt } = textOf(entry);
  const published = timeOf(entry);
  const onBoardFor = reference - Date.parse(entry.first_seen_at);

  return (
    <article className={styles.entry} data-kind={ranked ? "ranked" : "flash"}>
      <div className={styles.lead}>
        {ranked ? (
          <>
            <span className={`${styles.rank ?? ""} tnum`} data-top={(entry.rank ?? 99) <= 3}>
              {entry.rank}
            </span>
            <MovementMark movement={movementOf(entry, board)} variant="full" />
          </>
        ) : (
          <time className={`${styles.clock ?? ""} tnum`} dateTime={new Date(published).toISOString()}>
            {formatClock(published)}
            {newDay && <span className={styles.day}>{formatDay(published)}</span>}
          </time>
        )}
      </div>

      <div className={styles.body}>
        <h2 className={styles.entryTitle}>
          <a href={safeHref(entry.url)} target="_blank" rel="noreferrer">
            {title}
          </a>
          {flag && <span className={styles.flag}>{flag}</span>}
        </h2>
        {excerpt && <p className={styles.excerpt}>{excerpt}</p>}
        <p className={styles.facts}>
          {entry.author && <span>{entry.author}</span>}
          {facts.map((fact) =>
            fact.href ? (
              <a key={fact.key} href={safeHref(fact.href)} target="_blank" rel="noreferrer">
                {fact.text}
              </a>
            ) : (
              <span key={fact.key}>{fact.text}</span>
            ),
          )}
          {ranked && onBoardFor >= 60_000 && <span>在榜 {formatSpanShort(onBoardFor)}</span>}
          {ranked && entry.best_rank !== null && entry.rank !== null && entry.best_rank < entry.rank && (
            <span>最高第 {entry.best_rank}</span>
          )}
        </p>
      </div>

      {entry.heat !== null && (
        <div className={styles.heat}>
          <span className={`${styles.value ?? ""} tnum`}>{formatCount(entry.heat)}</span>
          {feed.heat_label && <span className={styles.unit}>{feed.heat_label}</span>}
          <span className={styles.meter} aria-hidden="true">
            <i style={{ "--ratio": ratio } as CSSProperties} />
          </span>
        </div>
      )}
    </article>
  );
}

function ListSkeleton() {
  return (
    <div className={styles.list} role="status" aria-label="正在加载">
      {Array.from({ length: 8 }, (_, index) => (
        <div key={index} className={styles.ghost}>
          <Skeleton width="1.5em" height={18} />
          <div>
            <Skeleton width={`${72 - ((index * 29) % 34)}%`} height={18} />
            <Skeleton width={`${90 - ((index * 17) % 30)}%`} />
          </div>
        </div>
      ))}
    </div>
  );
}
