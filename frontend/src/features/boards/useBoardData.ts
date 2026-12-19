import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { feedsQuery, storiesQuery, STORY_BATCH, wallQuery } from "@/api/queries";
import type { Category } from "@/lib/board";
import type { StoryOrder } from "@/lib/stories";
import type { RangeKey } from "@/lib/time";

export const PAGE = 30;

/** 头部计数、主榜和右栏共用一次订阅。翻页时只保留当前批次的刷新定时器。 */
export function useBoardData(
  at: string | undefined,
  cat: Category | undefined,
  range: RangeKey | undefined,
  order: StoryOrder,
  singleFeed: boolean,
) {
  const key = `${cat ?? "all"}:${order}:${range ?? "snapshot"}`;
  const [paging, setPaging] = useState({ key, count: PAGE });
  const count = !singleFeed && paging.key === key ? paging.count : PAGE;
  const limit = Math.ceil(count / STORY_BATCH) * STORY_BATCH;
  const stories = useQuery(storiesQuery(at, cat, range, order, limit));
  const wall = useQuery(wallQuery(at));
  const feeds = useQuery(feedsQuery());
  const loadMore = () => { setPaging({ key, count: count + PAGE }); };
  return { stories, wall: wall.data, feeds: feeds.data, order, count, loadMore };
}
