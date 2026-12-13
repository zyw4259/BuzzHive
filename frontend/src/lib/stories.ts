/** 主榜与右栏要显示的东西，从接口数据推导。纯函数，便于测试。 */
import type { Board, Entry, FeedRef, Story, StoryMember } from "@/api/client";

import { formatClock, formatDay } from "./format";
import { platformOf } from "./platforms";

export type FeedIndex = ReadonlyMap<string, FeedRef>;

export function indexFeeds(feeds: readonly FeedRef[]): FeedIndex {
  return new Map(feeds.map((feed) => [feed.slug, feed]));
}

/** 这个平台有不止一个榜单（GitHub 有日榜和周榜），位置里要写出是哪一个。 */
function sharesSource(feed: FeedRef, feeds: FeedIndex): boolean {
  let count = 0;
  for (const other of feeds.values()) if (other.source_slug === feed.source_slug) count += 1;
  return count > 1;
}

type Placed = Pick<StoryMember, "rank" | "published_at" | "first_seen_at">;

/**
 * 一条在它的榜单上的位置：「微博第 1」「HN 第 1」「GitHub 日榜第 3」「华尔街见闻 10:57」。
 * 西文名字和「第」之间空一格，中文名字直接接上。
 */
export function placeOf(item: Placed, feed: FeedRef, feeds: FeedIndex, rolling = false): string {
  const name = platformOf(feed.source_slug, feed.source_name).short;
  if (feed.kind !== "ranking" || item.rank === null) {
    const time = Date.parse(item.published_at ?? item.first_seen_at);
    return `${name} ${rolling ? `${formatDay(time)} ` : ""}${formatClock(time)}`;
  }
  const label = sharesSource(feed, feeds) ? `${name} ${feed.name.split(" ").at(-1) ?? ""}` : name;
  return `${label}${/[A-Za-z0-9.]$/.test(label) ? " " : ""}${rolling ? "最高" : ""}第 ${item.rank}`;
}

export interface Placement {
  member: StoryMember;
  feed: FeedRef;
}

/** 每个平台只留得分最高的一条（同一平台的几个榜单只算一次），按得分从高到低。 */
export function perSource(story: Story, feeds: FeedIndex): Placement[] {
  const seen = new Set<string>();
  const result: Placement[] = [];
  for (const member of story.members) {
    const feed = feeds.get(member.feed_slug);
    if (!feed || seen.has(feed.source_slug)) continue;
    seen.add(feed.source_slug);
    result.push({ member, feed });
  }
  return result;
}

export type StoryOrder = "heat" | "new";

/** 按热度是接口给的顺序；按最新是最近才出现在榜单上的在前，同时出现的按热度。 */
export function sortStories(stories: readonly Story[], order: StoryOrder): readonly Story[] {
  if (order === "heat") return stories;
  return [...stories].sort(
    (a, b) => Date.parse(b.first_seen_at) - Date.parse(a.first_seen_at) || b.score - a.score,
  );
}

export interface Riser {
  board: Board;
  entry: Entry;
  /** 上升了几位；「new」表示这次新进了前十 */
  jump: number | "new";
}

/**
 * 「正在上升」：和各榜单上一份快照相比，新进前十的和上升至少两位的。
 * 跳得多的在前；新上榜的按「从榜外跳到这个位置」算，第 1 名记作升了 20 位。
 */
export function risers(boards: readonly Board[], limit = 5): Riser[] {
  const found: Riser[] = [];
  for (const board of boards) {
    if (board.feed.kind !== "ranking" || board.previous_captured_at === null) continue;
    for (const entry of board.entries) {
      if (entry.rank === null) continue;
      if (entry.previous_rank === null) {
        if (entry.rank <= 10) found.push({ board, entry, jump: "new" });
      } else if (entry.previous_rank - entry.rank >= 2) {
        found.push({ board, entry, jump: entry.previous_rank - entry.rank });
      }
    }
  }
  const height = (riser: Riser) =>
    riser.jump === "new" ? 21 - (riser.entry.rank ?? 21) : riser.jump;
  return found
    .sort((a, b) => height(b) - height(a) || (a.entry.rank ?? 0) - (b.entry.rank ?? 0))
    .slice(0, limit);
}

export interface Flash {
  board: Board;
  entry: Entry;
  time: number;
}

/** 最新的几条快讯，各快讯站合在一起按时间倒序。榜单型的位次都没有变化可比时用它代替「正在上升」。 */
export function latestFlashes(boards: readonly Board[], limit = 5): Flash[] {
  return boards
    .filter((board) => board.feed.kind !== "ranking")
    .flatMap((board) =>
      board.entries.map((entry) => ({
        board,
        entry,
        time: Date.parse(entry.published_at ?? entry.first_seen_at),
      })),
    )
    .sort((a, b) => b.time - a.time)
    .slice(0, limit);
}
