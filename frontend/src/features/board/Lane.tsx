import { Link } from "@tanstack/react-router";
import type { CSSProperties } from "react";

import type { Board, Entry, FeedStatus } from "@/api/client";
import { flagOf, freshness, heatRatio, movementOf, peakHeat } from "@/lib/board";
import {
  formatAgo,
  formatClock,
  formatCount,
  formatFull,
  formatMoment,
  safeHref,
} from "@/lib/format";
import { useFlip } from "@/lib/useFlip";
import type { FeedSearch } from "@/router";
import { Icon } from "@/ui/Icon";
import { Skeleton } from "@/ui/Skeleton";

import styles from "./Lane.module.css";
import { MovementMark } from "./MovementMark";

/** 总览页上每个榜单显示几条。快讯一条占两行，所以少显示几条，各列高度才接近。 */
const RANKED_ROWS = 10;
const STREAM_ROWS = 7;

interface LaneProps {
  board: Board;
  /** 正在看的时刻；null 表示「现在」 */
  moment: number | null;
  now: number;
  /** 这个榜单的抓取状况；用来在抓取受阻时提醒读者数据可能不新 */
  health?: FeedStatus | undefined;
  /** 进入榜单详情时要带上的网址参数（保持正在看的时刻） */
  search: FeedSearch;
}

/** 总览页上的一列：一个榜单的前几条。 */
export function Lane({ board, moment, now, health, search }: LaneProps) {
  const { feed } = board;
  const ranked = feed.kind === "ranking";
  const entries = board.entries.slice(0, ranked ? RANKED_ROWS : STREAM_ROWS);
  const peak = peakHeat(entries);
  const list = useFlip<HTMLOListElement>(entries.map((entry) => entry.item_id).join(" "));

  return (
    <section className={styles.lane} aria-label={feed.name}>
      <header className={styles.header}>
        <h3 className={styles.name}>
          <Link to="/feeds/$slug" params={{ slug: feed.slug }} search={search} viewTransition>
            {feed.name}
            <Icon name="forward" size={14} className={styles.chevron} />
          </Link>
        </h3>
        <Freshness board={board} moment={moment} now={now} health={health} />
      </header>

      {entries.length === 0 ? (
        <p className={styles.empty}>
          {moment === null ? "还没有抓到内容" : "这个时刻还没有内容"}
        </p>
      ) : (
        <ol ref={list} className={styles.list}>
          {entries.map((entry) => (
            <li key={entry.item_id} data-flip-key={entry.item_id}>
              {ranked ? (
                <RankedRow entry={entry} board={board} ratio={heatRatio(entry, peak)} />
              ) : (
                <FlashRow entry={entry} />
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Freshness({ board, moment, now, health }: Omit<LaneProps, "search">) {
  if (moment === null && health && health.breaker_state !== "closed") {
    return (
      <Link to="/sources" className={styles.blocked} viewTransition>
        <Icon name="alert" size={13} />
        抓取受阻
      </Link>
    );
  }
  const fresh = freshness(board);
  if (fresh === null) return null;
  return (
    <time
      className={`${styles.fresh ?? ""} tnum`}
      dateTime={new Date(fresh).toISOString()}
      title={`更新于 ${formatFull(fresh)}`}
    >
      {moment === null ? formatAgo(fresh, now) : formatMoment(fresh, moment)}
    </time>
  );
}

function RankedRow({ entry, board, ratio }: { entry: Entry; board: Board; ratio: number }) {
  const label = board.feed.heat_label;
  return (
    <a className={styles.row} href={safeHref(entry.url)} target="_blank" rel="noreferrer">
      <span className={styles.heat} style={{ "--ratio": ratio } as CSSProperties} aria-hidden="true" />
      <span className={`${styles.rank ?? ""} tnum`} data-top={(entry.rank ?? 99) <= 3}>
        {entry.rank}
      </span>
      <MovementMark movement={movementOf(entry, board)} />
      <span className={styles.title}>{entry.title}</span>
      {entry.heat !== null && (
        <span className={`${styles.value ?? ""} tnum`} title={label ? `${label} ${Math.round(entry.heat).toLocaleString("en-US")}` : undefined}>
          {formatCount(entry.heat)}
        </span>
      )}
    </a>
  );
}

function FlashRow({ entry }: { entry: Entry }) {
  const time = Date.parse(entry.published_at ?? entry.first_seen_at);
  const important = flagOf(entry) !== null;
  return (
    <a
      className={styles.row}
      data-kind="flash"
      data-important={important}
      href={safeHref(entry.url)}
      target="_blank"
      rel="noreferrer"
    >
      {important && (
        <span className={styles.heat} style={{ "--ratio": 1 } as CSSProperties} aria-hidden="true" />
      )}
      <time className={`${styles.clock ?? ""} tnum`} dateTime={new Date(time).toISOString()}>
        {formatClock(time)}
      </time>
      <span className={styles.title}>
        {important && <span className="visually-hidden">重要：</span>}
        {entry.title}
      </span>
    </a>
  );
}

/** 数据还没到时的占位：形状和真实的列一致，到货时页面不会跳动。 */
export function LaneSkeleton({ rows = RANKED_ROWS }: { rows?: number }) {
  return (
    <div className={styles.lane} aria-hidden="true">
      <div className={styles.header}>
        <Skeleton width="7em" height={16} />
      </div>
      <div className={styles.list}>
        {Array.from({ length: rows }, (_, index) => (
          <div key={index} className={styles.ghostRow}>
            <Skeleton width={`${88 - ((index * 37) % 46)}%`} />
          </div>
        ))}
      </div>
    </div>
  );
}
