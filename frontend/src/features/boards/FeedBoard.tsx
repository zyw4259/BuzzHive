import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type CSSProperties, useEffect, useMemo } from "react";

import {
  ApiError,
  type Board,
  type Entry,
  type FeedStatus,
  type Story,
} from "@/api/client";
import { boardQuery, feedsQuery, storiesQuery } from "@/api/queries";
import {
  factsOf,
  heatRatio,
  labelOf,
  movementOf,
  peakHeat,
  textOf,
} from "@/lib/board";
import {
  formatAgo,
  formatCount,
  formatDay,
  formatEvery,
  formatMoment,
  formatSpanShort,
  safeHref,
} from "@/lib/format";
import { isLate } from "@/lib/health";
import { RANGES, type RangeKey } from "@/lib/time";
import { type FeedIndex, indexFeeds, perSource, placeOf } from "@/lib/stories";
import { useFlip } from "@/lib/useFlip";
import { ReportButton } from "@/features/report/ReportButton";
import { Button } from "@/ui/Button";
import { HeatGauge } from "@/ui/HeatGauge";
import { Icon } from "@/ui/Icon";
import { Notice } from "@/ui/Notice";
import { PlatformIcon, PlatformStack } from "@/ui/PlatformIcon";
import { Skeleton } from "@/ui/Skeleton";

import {
  badgeStyles,
  LabelBadge,
  MovePill,
  RankBadge,
  TimeBadge,
} from "./Badges";
import { useBoards } from "./context";
import styles from "./FeedBoard.module.css";
import { FeedPicker } from "./FeedPicker";

const route = getRouteApi("/boards/feeds/$slug");

/** 快照时间精确到微秒，网址里的时刻只到秒：向上取整，保证落在那份快照之后。 */
const afterSnapshot = (captured: string) =>
  Math.ceil(Date.parse(captured) / 1000) * 1000;

/** 平台自己的热度数值叫什么；有的说法单独看不明白，换个说法。 */
const HEAT_WORDS: Record<string, string> = { 分: "得分", 播放: "播放量" };

/** 某个平台自己的榜单：完整内容，可以逐份快照往回翻。 */
export function FeedBoard() {
  const { slug } = route.useParams();
  const navigate = route.useNavigate();
  const { at, moment, now, range } = useBoards();

  const board = useQuery(boardQuery(slug, at, range));
  const feeds = useQuery(feedsQuery());
  // 跨平台的标记要看全部领域：一条快讯也可能同时上了微博
  const stories = useQuery({ ...storiesQuery(at, undefined), enabled: !range });

  const feed = board.data?.feed;
  const status = feeds.data?.find((item) => item.slug === slug);
  const source = status ?? feed;
  const siblings = useMemo(
    () =>
      (feeds.data ?? []).filter(
        (item) => item.source_slug === source?.source_slug,
      ),
    [feeds.data, source?.source_slug],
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
        <Stats board={board.data} status={status} cross={cross} now={now} range={range} />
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
        <Entries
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

function Stats({
  board,
  status,
  cross,
  now,
  range,
}: {
  board: Board;
  status: FeedStatus | undefined;
  cross: ReadonlyMap<string, Story>;
  now: number;
  range: RangeKey | undefined;
}) {
  const ranked = board.feed.kind === "ranking";
  const fresh =
    ranked && board.previous_captured_at !== null
      ? board.entries.filter((entry) => entry.previous_rank === null).length
      : null;
  const shared = board.entries.filter((entry) =>
    cross.has(entry.item_id),
  ).length;
  const label = board.feed.heat_label;
  const late = status ? isLate(status, now) : false;

  return (
    <div className={styles.stats}>
      <span className={styles.stat}>
        {range && `近 ${RANGES[range].label}`}
        <b className="tnum">{board.entries.length}</b>
        {range ? "条热门内容" : ranked ? "条在榜" : "条最新快讯"}
      </span>
      {ranked && board.captured_at && (
        <span className={styles.stat}>
          快照
          <b className="tnum">
            {formatMoment(Date.parse(board.captured_at), now)}
          </b>
        </span>
      )}
      {fresh !== null && (
        <span className={styles.stat}>
          <b className="tnum">{fresh}</b>条新上榜
        </span>
      )}
      {shared > 0 && (
        <span className={styles.stat}>
          <b className="tnum">{shared}</b>条也在别的平台
        </span>
      )}
      {ranked && label && (
        <span className={styles.stat}>
          右边的数字是<b>{range && "峰值"}{HEAT_WORDS[label] ?? label}</b>
        </span>
      )}
      {status && (
        <span className={styles.stat} data-health={late ? "late" : "ok"}>
          {status.breaker_state !== "closed"
            ? "抓取受阻"
            : late
              ? "有一阵没更新"
              : "按时更新"}
        </span>
      )}
    </div>
  );
}

interface EntriesProps {
  board: Board;
  /** 正在看的时刻（毫秒）；「在榜多久」相对它来算 */
  reference: number;
  stale: boolean;
  live: boolean;
  cross: ReadonlyMap<string, Story>;
  feeds: FeedIndex;
}

function Entries({
  board,
  reference,
  stale,
  live,
  cross,
  feeds,
}: EntriesProps) {
  const peak = peakHeat(board.entries);
  const list = useFlip<HTMLOListElement>(
    board.entries.map((entry) => entry.item_id).join(" "),
  );

  if (board.entries.length === 0) {
    if (board.captured_at !== null) {
      return (
        <div className={styles.notice}>
          <Notice
            title={live ? "该板块暂无公开热帖" : "这个时刻该板块没有公开热帖"}
          />
        </div>
      );
    }
    return (
      <div className={styles.notice}>
        <Notice title={live ? "还没有抓到内容" : "这个时刻还没有内容"}>
          {live
            ? "这个榜单还没有成功抓取过。可以到「数据源」页面看看它的状况，或者手动抓取一次。"
            : "回看的时刻早于这个榜单的第一次抓取。把时间线往右拖一些。"}
        </Notice>
      </div>
    );
  }

  return (
    <ol ref={list} className={styles.list} data-stale={stale}>
      {board.entries.map((entry, index) => (
        <li
          key={entry.item_id}
          data-flip-key={entry.item_id}
          className={styles.item}
        >
          <EntryRow
            entry={entry}
            board={board}
            ratio={heatRatio(entry, peak)}
            reference={reference}
            newDay={startsNewDay(entry, board.entries[index - 1], reference)}
            story={cross.get(entry.item_id)}
            feeds={feeds}
          />
        </li>
      ))}
    </ol>
  );
}

const timeOf = (entry: Entry) =>
  Date.parse(entry.published_at ?? entry.first_seen_at);
const dayOf = (time: number) => new Date(time).toDateString();

/** 快讯按时间倒序排。日期只在每一天的第一条上写一次，而不是每条都写。 */
function startsNewDay(
  entry: Entry,
  previous: Entry | undefined,
  reference: number,
): boolean {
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
  /** 这一条所在的跨平台事件；只在一个平台上时为 undefined */
  story: Story | undefined;
  feeds: FeedIndex;
}

function EntryRow({
  entry,
  board,
  ratio,
  reference,
  newDay,
  story,
  feeds,
}: EntryRowProps) {
  const { feed } = board;
  const ranked = feed.kind === "ranking";
  const label = labelOf(entry.extra);
  const facts = factsOf(entry, feed.heat_label).slice(0, 4);
  const { title, excerpt } = textOf(entry);
  const rolling = entry.hours != null;
  const onBoardFor = entry.hours == null ? reference - Date.parse(entry.first_seen_at) : entry.hours * 3_600_000;
  const elsewhere = story
    ? perSource(story, feeds).filter(
        (place) => place.feed.source_slug !== feed.source_slug,
      )
    : [];

  return (
    <article className={styles.entry} data-surface>
      <div className={styles.lead}>
        {ranked || rolling ? (
          <RankBadge rank={entry.rank ?? 0} top={(entry.rank ?? 99) <= 3} />
        ) : (
          <>
            <TimeBadge time={timeOf(entry)} />
            {newDay && (
              <span className={styles.day}>{formatDay(timeOf(entry))}</span>
            )}
          </>
        )}
      </div>

      <div className={styles.body}>
        <h3 className={styles.title}>
          <a href={safeHref(entry.url)} target="_blank" rel="noreferrer">
            {title}
          </a>
          {label && <LabelBadge label={label} />}
        </h3>
        {excerpt && <p className={styles.excerpt}>{excerpt}</p>}
        <p className={styles.meta}>
          {ranked && !rolling && <MovePill movement={movementOf(entry, board)} />}
          {rolling && !ranked && <span>{formatMoment(timeOf(entry), reference)}</span>}
          {entry.author && (
            <span className={styles.author}>{entry.author}</span>
          )}
          {facts.map((fact) =>
            fact.href ? (
              <a
                key={fact.key}
                className={badgeStyles.pill}
                href={safeHref(fact.href)}
                target="_blank"
                rel="noreferrer"
              >
                {fact.text}
              </a>
            ) : (
              <span key={fact.key} className={`${badgeStyles.pill ?? ""} tnum`}>
                {fact.dot && (
                  <i
                    className={badgeStyles.dot}
                    style={{ "--c": fact.dot } as CSSProperties}
                  />
                )}
                {fact.text}
              </span>
            ),
          )}
          {ranked && onBoardFor >= 60_000 && (
            <span className={styles.plain}>
              在榜 {formatSpanShort(onBoardFor)}
            </span>
          )}
          {ranked &&
            entry.best_rank !== null &&
            entry.rank !== null &&
            (rolling || entry.best_rank < entry.rank) && (
              <span className={styles.plain}>最高第 {entry.best_rank}</span>
            )}
          {elsewhere.length > 0 && (
            <span className={styles.elsewhere}>
              <PlatformStack
                platforms={elsewhere.map((place) => ({
                  source: place.feed.source_slug,
                  name: place.feed.source_name,
                }))}
              />
              也在
              {elsewhere
                .map((place) => placeOf(place.member, place.feed, feeds))
                .join("，")}
            </span>
          )}
        </p>
      </div>

      {entry.heat !== null ? (
        <HeatGauge
          value={formatCount(entry.heat)}
          ratio={ratio}
          title={
            feed.heat_label
              ? `${feed.heat_label} ${Math.round(entry.heat).toLocaleString("en-US")}`
              : undefined
          }
          label={`${feed.heat_label ?? "热度"} ${formatCount(entry.heat)}`}
        />
      ) : (
        <span />
      )}
    </article>
  );
}

function ListSkeleton() {
  return (
    <div className={styles.skeleton} role="status" aria-label="正在加载">
      {Array.from({ length: 8 }, (_, index) => (
        <div key={index} className={styles.ghost}>
          <Skeleton width="30px" height={30} />
          <div>
            <Skeleton width={`${72 - ((index * 29) % 34)}%`} height={18} />
            <Skeleton width={`${90 - ((index * 17) % 30)}%`} />
          </div>
        </div>
      ))}
    </div>
  );
}
