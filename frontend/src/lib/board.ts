/** 从接口返回的榜单数据里推导出界面要显示的东西。纯函数，便于测试。 */
import type { Board, Entry } from "@/api/client";

import { formatCount } from "./format";

/** 相对上一份快照，这一条的位次是怎么变的。 */
export type Movement =
  | { kind: "new" }
  | { kind: "up"; by: number }
  | { kind: "down"; by: number }
  | { kind: "same" };

/** 没有上一份快照可比时返回 null：这时不能说谁是「新上榜」的。 */
export function movementOf(entry: Entry, board: Board): Movement | null {
  if (board.previous_captured_at === null || entry.rank === null) return null;
  if (entry.previous_rank === null) return { kind: "new" };
  const change = entry.previous_rank - entry.rank;
  if (change > 0) return { kind: "up", by: change };
  if (change < 0) return { kind: "down", by: -change };
  return { kind: "same" };
}

export function describeMovement(movement: Movement): string {
  switch (movement.kind) {
    case "new":
      return "新上榜";
    case "up":
      return `上升 ${movement.by} 位`;
    case "down":
      return `下降 ${movement.by} 位`;
    case "same":
      return "位次不变";
  }
}

/** 这份榜单里最高的热度。没有任何热度数值时返回 0。 */
export function peakHeat(entries: readonly Entry[]): number {
  return entries.reduce((peak, entry) => Math.max(peak, entry.heat ?? 0), 0);
}

/** 热度条的长度，0 到 1。 */
export function heatRatio(entry: Entry, peak: number): number {
  if (entry.heat === null || peak <= 0) return 0;
  return Math.min(Math.max(entry.heat / peak, 0), 1);
}

/** 平台自己给条目打的标记（微博的「沸」「爆」、快讯的「重要」）。 */
export function flagOf(entry: Entry): string | null {
  const { label, important } = entry.extra;
  if (typeof label === "string" && label.trim() !== "") return label.trim();
  if (important === true) return "重要";
  return null;
}

export interface Fact {
  key: string;
  text: string;
  href?: string;
}

const COUNTED: readonly [key: string, unit: string][] = [
  ["stars", "星标"],
  ["forks", "复刻"],
  ["answers", "回答"],
  ["followers", "关注"],
  ["views", "阅读"],
  ["likes", "赞"],
  ["favorites", "收藏"],
  ["comments", "评论"],
  ["replies", "回复"],
];

const NAMED = ["language", "node", "category", "reason"] as const;

/**
 * 条目下面那一行补充信息。各平台给的字段不一样，这里把认识的挑出来，
 * 按「分类 → 数量 → 标签」的顺序排好；已经当作热度显示过的数量不再重复。
 */
export function factsOf(entry: Entry, heatLabel: string | null): Fact[] {
  const extra = entry.extra;
  const facts: Fact[] = [];

  for (const key of NAMED) {
    const value = extra[key];
    if (typeof value === "string" && value.trim() !== "") facts.push({ key, text: value.trim() });
  }

  for (const [key, unit] of COUNTED) {
    const value = extra[key];
    if (typeof value !== "number" || value <= 0) continue;
    if (unit === heatLabel) continue;
    facts.push({ key, text: `${formatCount(value)} ${unit}` });
  }

  if (Array.isArray(extra.tags)) {
    const tags = extra.tags.filter((tag): tag is string => typeof tag === "string").slice(0, 3);
    tags.forEach((tag, index) => facts.push({ key: `tag-${index}`, text: tag }));
  }

  if (typeof extra.discussion_url === "string") {
    facts.push({ key: "discussion", text: "讨论", href: extra.discussion_url });
  }
  return facts;
}

/**
 * 条目要显示的标题和摘要。
 *
 * 快讯往往没有独立的标题，平台给的「标题」只是正文的开头，或者正文以【标题】开头。
 * 直接照搬会把同一段话显示两遍，这里把重复的部分去掉。
 */
export function textOf(entry: Entry): { title: string; excerpt: string | null } {
  const title = entry.title.trim();
  const excerpt = entry.excerpt?.trim() ?? "";
  if (excerpt === "" || excerpt === title) return { title, excerpt: null };

  const opening = title.replace(/(…|\.{3})$/, "");
  if (excerpt.startsWith(opening)) return { title: excerpt, excerpt: null };

  const bracketed = `【${title}】`;
  if (excerpt.startsWith(bracketed)) {
    return { title, excerpt: excerpt.slice(bracketed.length).trim() || null };
  }
  return { title, excerpt };
}

/** 榜单上最新内容的时刻：榜单型是快照时间，流型是最新一条的发布时间。 */
export function freshness(board: Board): number | null {
  if (board.captured_at) return Date.parse(board.captured_at);
  const newest = board.entries[0];
  if (!newest) return null;
  return Date.parse(newest.published_at ?? newest.first_seen_at);
}

export const CATEGORIES = [
  { value: "general", label: "综合" },
  { value: "tech", label: "技术" },
  { value: "finance", label: "金融" },
] as const;

export type Category = (typeof CATEGORIES)[number]["value"];

export function categoryLabel(value: string): string {
  return CATEGORIES.find((category) => category.value === value)?.label ?? value;
}
