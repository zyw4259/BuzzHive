/** 榜单的抓取状况。热榜页的「采集状态」和数据源页用同一套判断。 */
import type { FeedStatus } from "@/api/client";

/**
 * 有一阵没更新：停用、熔断，或者超过两个周期都没有成功抓到。
 * 不一定是出了错，采集进程没在运行时也是这样。
 */
export function isLate(feed: FeedStatus, now: number): boolean {
  if (!feed.enabled || feed.breaker_state !== "closed" || feed.last_success_at === null) return true;
  return now - Date.parse(feed.last_success_at) > 2 * feed.interval_sec * 1000;
}

/**
 * 离上次成功抓取有多近，0 到 1：刚抓完是 1，到了「有一阵没更新」的边界（两个周期）是 0。
 * 热榜页的采集状态按它画电平条。
 */
export function freshnessOf(feed: FeedStatus, now: number): number {
  if (feed.last_success_at === null) return 0;
  const elapsed = now - Date.parse(feed.last_success_at);
  return Math.min(1, Math.max(0, 1 - elapsed / (2 * feed.interval_sec * 1000)));
}
