/**
 * 各个查询的缓存策略集中在这里。
 *
 * 两条规则：
 *   - 「现在」的数据每分钟自动刷新一次；
 *   - 过去某一时刻的数据永远不会再变，取到一次就一直用。
 *     所以在时间线上来回拖动时，看过的时刻是瞬间显示的。
 */
import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { RANGES, type RangeKey } from "@/lib/time";
import type { StoryOrder } from "@/lib/stories";

import { api } from "./client";

const MINUTE = 60_000;
const FOREVER = Number.POSITIVE_INFINITY;

export const wallQuery = (at: string | undefined, limit = 10) =>
  queryOptions({
    queryKey: ["wall", at ?? "live", limit] as const,
    queryFn: ({ signal }) => api.wall({ at, limit }, signal),
    staleTime: at ? FOREVER : MINUTE / 2,
    refetchInterval: at ? false : MINUTE,
    placeholderData: keepPreviousData,
  });

/** 每次取三屏。滚动榜由服务端先对全部候选排序，再取前 N 件。 */
export const STORY_BATCH = 90;

export function storiesQuery(
  at: string | undefined,
  category: string | undefined,
  range?: RangeKey,
  order: StoryOrder = "heat",
  limit = STORY_BATCH,
) {
  const rolling = at ? undefined : range;
  const sort = rolling ? order : "heat";
  return queryOptions({
    queryKey: ["stories", at ?? "live", category ?? "all", rolling, sort, rolling ? limit : null] as const,
    queryFn: ({ signal }) =>
      api.stories(rolling ? { hours: RANGES[rolling].hours, category, order, limit } : { at, category }, signal),
    staleTime: at ? FOREVER : MINUTE / 2,
    refetchInterval: at ? false : MINUTE,
    placeholderData: (previous, query) =>
      previous?.category === (category ?? null) && query?.queryKey[3] === rolling && query?.queryKey[4] === sort
        ? previous : undefined,
  });
}

export function boardQuery(feed: string, at: string | undefined, range?: RangeKey, limit = 50) {
  const rolling = at ? undefined : range;
  return queryOptions({
    queryKey: ["board", feed, at ?? "live", rolling, limit] as const,
    queryFn: ({ signal }) =>
      api.board(feed, rolling ? { hours: RANGES[rolling].hours, limit } : { at, limit }, signal),
    staleTime: at ? FOREVER : MINUTE / 2,
    refetchInterval: at ? false : MINUTE,
    // 换了榜单就不该再显示上一个榜单的内容；同一个榜单换时刻时才保留旧数据
    placeholderData: (previous, query) =>
      previous?.feed.slug === feed && query?.queryKey[3] === rolling ? previous : undefined,
  });
}

export const timelineQuery = (range: RangeKey, feed?: string) =>
  queryOptions({
    queryKey: ["timeline", range, feed ?? "all"] as const,
    queryFn: ({ signal }) =>
      api.timeline(
        { hours: RANGES[range].hours, bucket_minutes: RANGES[range].bucketMinutes, feed },
        signal,
      ),
    staleTime: MINUTE / 2,
    refetchInterval: MINUTE,
  });

export const feedsQuery = () =>
  queryOptions({
    queryKey: ["feeds"] as const,
    queryFn: ({ signal }) => api.feeds(signal),
    staleTime: MINUTE / 4,
    refetchInterval: MINUTE / 2,
  });

export const runsQuery = (feed: string) =>
  queryOptions({
    queryKey: ["runs", feed] as const,
    queryFn: ({ signal }) => api.runs(feed, signal),
    staleTime: MINUTE / 2,
    refetchInterval: MINUTE,
  });

export const searchQuery = (text: string) =>
  queryOptions({
    queryKey: ["search", text] as const,
    queryFn: ({ signal }) => api.search(text, signal),
    enabled: text.length > 0,
    staleTime: MINUTE,
    placeholderData: keepPreviousData,
  });

// ---------------------------------------------------------------- 解读报告
//
// 这几个查询只在读者打开「解读」面板之后才发出（调用处带 enabled），平时不占任何请求。

/** 解读功能的现状：用的哪个模型、有哪些范围、今天是哪一期。 */
export const editorialQuery = () =>
  queryOptions({
    queryKey: ["editorial"] as const,
    queryFn: ({ signal }) => api.editorial(signal),
    staleTime: 5 * MINUTE,
  });

/** 报架：某个范围最近的各期，哪些有数据、哪些已有报告。 */
export const shelfQuery = (scope: string) =>
  queryOptions({
    queryKey: ["shelf", scope] as const,
    queryFn: ({ signal }) => api.shelf(scope, signal),
    staleTime: MINUTE / 2,
  });

/** 最近生成的几份报告。 */
export const recentEditionsQuery = () =>
  queryOptions({
    queryKey: ["editions", "recent"] as const,
    queryFn: ({ signal }) => api.recentEditions(signal),
    staleTime: MINUTE / 2,
  });
