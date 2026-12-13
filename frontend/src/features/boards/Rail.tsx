import { Link } from "@tanstack/react-router";
import { type CSSProperties, type ReactNode, useId, useMemo, useState } from "react";

import type { Board, FeedStatus } from "@/api/client";
import { freshness, textOf } from "@/lib/board";
import { formatAgo, formatClock, formatMoment, safeHref } from "@/lib/format";
import { freshnessOf, isLate } from "@/lib/health";
import { indexFeeds, latestFlashes, placeOf, risers } from "@/lib/stories";
import { Icon } from "@/ui/Icon";
import { PlatformIcon } from "@/ui/PlatformIcon";

import styles from "./Rail.module.css";

interface RailProps {
  rolling: boolean;
  /** 已按领域筛过之前的全部榜单（每个取前几条）；还没取到时为 undefined */
  boards: readonly Board[] | undefined;
  feeds: readonly FeedStatus[] | undefined;
  cat: string | undefined;
  current: string | undefined;
  /** 正在看的时刻；null 表示现在 */
  moment: number | null;
  now: number;
}

/** 右栏：正在上升（或刚刚发布）、各平台第一、采集状态。 */
export function Rail({ boards, feeds, cat, current, moment, now, rolling }: RailProps) {
  const shown = useMemo(
    () => (boards ?? []).filter((board) => cat === undefined || board.feed.category === cat),
    [boards, cat],
  );
  const statuses = useMemo(
    () => (feeds ?? []).filter((feed) => !feed.section && (cat === undefined || feed.category === cat)),
    [feeds, cat],
  );

  return (
    <aside className={styles.rail} aria-label="概览">
      <Movers boards={shown} ready={boards !== undefined} rolling={rolling} />
      <Tops
        boards={shown}
        rolling={rolling}
        currentSource={feeds?.find((feed) => feed.slug === current)?.source_slug}
        moment={moment}
        now={now}
      />
      <Status feeds={statuses} now={now} />
    </aside>
  );
}

/** 一块面板的标题行。lamp 是一盏指示灯：亮表示一切正常，灭表示有情况。 */
function CardHead({ title, note, lamp, children }: {
  title: string;
  note?: string;
  lamp?: boolean;
  children?: ReactNode;
}) {
  return (
    <header className={styles.head}>
      {lamp !== undefined && <span className={styles.lamp} data-on={lamp} aria-hidden="true" />}
      <h2 className={styles.title}>{title}</h2>
      {note && <p className={styles.note}>{note}</p>}
      {children}
    </header>
  );
}

/** 正在上升；全是快讯、没有位次可比时，换成刚刚发布的几条快讯。 */
function Movers({ boards, ready, rolling }: { boards: readonly Board[]; ready: boolean; rolling: boolean }) {
  const feeds = useMemo(() => indexFeeds(boards.map((board) => board.feed)), [boards]);
  const rising = useMemo(() => risers(boards), [boards]);
  const flashes = useMemo(() => latestFlashes(boards), [boards]);

  if (rising.length > 0) {
    return (
      <section className={`card ${styles.card ?? ""}`}>
        <CardHead title="正在上升" note={rolling ? "实时 · 较上次抓取" : "和上一次抓取相比"} />
        <ol className={styles.movers}>
          {rising.map(({ board, entry, jump }) => (
            <li key={`${board.feed.slug}-${entry.item_id}`}>
              <a href={safeHref(entry.url)} target="_blank" rel="noreferrer">
                <span className={`${styles.jump ?? ""} tnum`}>{jump === "new" ? "新上榜" : `▲ ${String(jump)}`}</span>
                <span className={styles.text}>{textOf(entry).title}</span>
                <span className={styles.where}>
                  <PlatformIcon source={board.feed.source_slug} name={board.feed.source_name} size={16} />
                  {placeOf(entry, board.feed, feeds)}
                </span>
              </a>
            </li>
          ))}
        </ol>
      </section>
    );
  }

  return (
    <section className={`card ${styles.card ?? ""}`}>
      <CardHead title="刚刚发布" note={rolling ? "实时快讯" : "快讯按时间排"} />
      {flashes.length > 0 ? (
        <ol className={styles.movers}>
          {flashes.map(({ board, entry, time }) => (
            <li key={`${board.feed.slug}-${entry.item_id}`}>
              <a href={safeHref(entry.url)} target="_blank" rel="noreferrer">
                <span className={`${styles.jump ?? ""} ${styles.clock ?? ""} tnum`}>{formatClock(time)}</span>
                <span className={styles.text}>{textOf(entry).title}</span>
                <span className={styles.where}>
                  <PlatformIcon source={board.feed.source_slug} name={board.feed.source_name} size={16} />
                  {board.feed.source_name}
                </span>
              </a>
            </li>
          ))}
        </ol>
      ) : (
        <p className={styles.empty}>{ready ? "这个时刻还没有可比较的榜单。" : "正在加载…"}</p>
      )}
    </section>
  );
}

const FOLD = 5;

/** 各平台第一：每个平台一行，点一下看它自己的榜。先列 5 个，其余折起来。 */
function Tops({ boards, currentSource, moment, now, rolling }: {
  rolling: boolean;
  boards: readonly Board[];
  currentSource: string | undefined;
  moment: number | null;
  now: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const foldId = useId();
  // 每个平台取它的第一个榜单（GitHub 取日榜）
  const tops = useMemo(() => {
    const seen = new Set<string>();
    return boards.filter((board) => {
      if (seen.has(board.feed.source_slug)) return false;
      seen.add(board.feed.source_slug);
      return true;
    });
  }, [boards]);

  const row = (board: Board) => {
    const top = board.entries[0];
    const fresh = freshness(board);
    const when =
      fresh === null
        ? ""
        : board.feed.kind !== "ranking"
          ? formatClock(fresh)
          : moment === null
            ? formatAgo(fresh, now)
            : formatMoment(fresh, moment);
    return (
      <li key={board.feed.slug}>
        <Link
          to="/feeds/$slug"
          params={{ slug: board.feed.slug }}
          search={(previous) => ({ at: previous.at, range: previous.range, cat: previous.cat })}
          className={styles.top}
          aria-current={currentSource === board.feed.source_slug ? "page" : undefined}
        >
          <PlatformIcon source={board.feed.source_slug} name={board.feed.source_name} size={28} />
          <span className={styles.name}>{board.feed.source_name}</span>
          <span className={`${styles.when ?? ""} tnum`}>{when}</span>
          <span className={styles.lead}>{top ? textOf(top).title : "还没有内容"}</span>
        </Link>
      </li>
    );
  };

  const head = tops.slice(0, FOLD);
  const rest = tops.slice(FOLD);

  return (
    <section className={`card ${styles.card ?? ""}`}>
      <CardHead title="各平台第一" note={rolling ? "实时榜" : "点一个，看它自己的榜"} />
      <ul className={styles.tops}>{head.map(row)}</ul>
      {rest.length > 0 && (
        <>
          <div className={styles.fold} id={foldId} data-open={expanded} inert={!expanded}>
            <ul className={styles.tops}>{rest.map(row)}</ul>
          </div>
          <button
            type="button"
            className={styles.toggle}
            aria-expanded={expanded}
            aria-controls={foldId}
            onClick={() => {
              setExpanded((open) => !open);
            }}
          >
            {expanded ? "收起" : `展开其余 ${rest.length} 个`}
            <Icon name="down" size={12} />
          </button>
        </>
      )}
    </section>
  );
}

/** 采集状态：每个榜单一根电平条，离上次抓取越近越满；有一阵没更新的是灰色的短条。 */
function Status({ feeds, now }: { feeds: readonly FeedStatus[]; now: number }) {
  const late = feeds.filter((feed) => isLate(feed, now));
  const paused = feeds.filter((feed) => feed.breaker_state !== "closed").length;
  const latest = Math.max(0, ...feeds.map((feed) => (feed.last_success_at ? Date.parse(feed.last_success_at) : 0)));

  let line;
  if (late.length === 0) {
    line = (
      <>
        <b className="tnum">{feeds.length}</b> 个榜单都在按时更新
      </>
    );
  } else if (late.length === feeds.length) {
    line = (
      <>
        <b className="tnum">{feeds.length}</b> 个榜单都有一阵没更新
      </>
    );
  } else {
    line = (
      <>
        <b className="tnum">{feeds.length - late.length}</b> 个按时，<b className="tnum">{late.length}</b>{" "}
        个有一阵没更新
      </>
    );
  }

  return (
    <section className={`card ${styles.card ?? ""}`}>
      <CardHead title="采集状态" lamp={feeds.length > 0 && late.length === 0}>
        <Link to="/sources" className={styles.more}>
          数据源
          <Icon name="forward" size={12} />
        </Link>
      </CardHead>
      {feeds.length === 0 ? (
        <p className={styles.empty}>正在加载…</p>
      ) : (
        <div className={styles.status}>
          <p className={styles.line}>{line}</p>
          <ul
            className={styles.levels}
            style={{ "--count": feeds.length } as CSSProperties}
            aria-hidden="true"
          >
            {feeds.map((feed) => {
              const stale = isLate(feed, now);
              return (
                <li
                  key={feed.slug}
                  data-late={stale}
                  title={`${feed.name}：${stale ? "有一阵没更新" : "按时更新"}`}
                >
                  <i
                    className={styles.bar}
                    style={{ "--f": stale ? 0.14 : Math.max(0.16, freshnessOf(feed, now)) } as CSSProperties}
                  />
                  <PlatformIcon source={feed.source_slug} name={feed.source_name} size={14} muted={stale} />
                </li>
              );
            })}
          </ul>
          <p className={styles.sub}>
            条越满，离上次抓取越近。
            {latest > 0 ? `最近一次抓取在 ${formatAgo(latest, now)}` : "还没有成功抓取过"}
            {paused > 0 ? `；${paused} 个榜单连续失败，暂停抓取。` : "。"}
            {late.length * 2 > feeds.length && latest > 0 && " 多数榜单停在了上一次抓取，采集进程可能没有在运行。"}
          </p>
        </div>
      )}
    </section>
  );
}
