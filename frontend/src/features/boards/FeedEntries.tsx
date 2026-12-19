import type { CSSProperties } from "react";

import type { Board, Entry, Story } from "@/api/client";
import { factsOf, heatRatio, labelOf, movementOf, peakHeat, textOf } from "@/lib/board";
import { formatCount, formatDay, formatMoment, formatSpanShort, safeHref } from "@/lib/format";
import { type FeedIndex, perSource, placeOf } from "@/lib/stories";
import { useFlip } from "@/lib/useFlip";
import { HeatGauge } from "@/ui/HeatGauge";
import { Notice } from "@/ui/Notice";
import { PlatformStack } from "@/ui/PlatformIcon";
import { Skeleton } from "@/ui/Skeleton";

import { badgeStyles, LabelBadge, MovePill, RankBadge, TimeBadge } from "./Badges";
import styles from "./FeedBoard.module.css";

interface EntriesProps {
  board: Board;
  /** 正在看的时刻（毫秒）；「在榜多久」相对它来算 */
  reference: number;
  stale: boolean;
  live: boolean;
  cross: ReadonlyMap<string, Story>;
  feeds: FeedIndex;
}

export function FeedEntries({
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

export function ListSkeleton() {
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
