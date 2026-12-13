/**
 * 时间线的换算：时刻 ↔ 位置 ↔ 网址参数。
 *
 * 时间线被等分成若干「桶」。可选的时刻是桶与桶之间的分界线：
 * 第 k 条分界线表示「前 k 个桶里的变化都已发生」的那个时刻。
 * 最右端超过了当前时间，表示「现在」（不固定时刻，随时间前进）。
 */
import type { TimelineData } from "@/api/client";

export type RangeKey = "6h" | "24h" | "7d";

export const RANGES: Record<RangeKey, { label: string; hours: number; bucketMinutes: number }> = {
  "6h": { label: "6 小时", hours: 6, bucketMinutes: 5 },
  "24h": { label: "24 小时", hours: 24, bucketMinutes: 10 },
  "7d": { label: "7 天", hours: 168, bucketMinutes: 60 },
};

export const RANGE_KEYS = Object.keys(RANGES) as RangeKey[];
/** 不带 range 时显示实时榜，此时只有时间线默认回看 24 小时。 */
export const DEFAULT_TIMELINE_RANGE: RangeKey = "24h";

export interface Bucket {
  /** 这段时间里新上榜的条目数 */
  newItems: number;
  /** 这段时间里内容有变化的榜单数；0 表示这段时间没有任何更新 */
  feeds: number;
}

export interface Timeline {
  since: number;
  until: number;
  bucketMs: number;
  buckets: Bucket[];
  /** 各桶 newItems 的最大值，至少为 1 */
  peak: number;
}

export function buildTimeline(data: TimelineData): Timeline {
  const since = Date.parse(data.since);
  const until = Date.parse(data.until);
  const bucketMs = data.bucket_seconds * 1000;
  const count = Math.max(1, Math.ceil((until - since) / bucketMs));

  const buckets: Bucket[] = Array.from({ length: count }, () => ({ newItems: 0, feeds: 0 }));
  let peak = 1;
  for (const row of data.buckets) {
    const bucket = buckets[Math.floor((Date.parse(row.at) - since) / bucketMs)];
    if (!bucket) continue;
    bucket.newItems = row.new_items;
    bucket.feeds = row.feeds;
    peak = Math.max(peak, row.new_items);
  }
  return { since, until, bucketMs, buckets, peak };
}

/** 分界线的总数减一，即最右端（「现在」）的序号。 */
export function lastStop(timeline: Timeline): number {
  return timeline.buckets.length;
}

/** 第 k 条分界线对应的时刻；最右端返回 null，表示「现在」。 */
export function stopToTime(timeline: Timeline, stop: number): number | null {
  const clamped = Math.min(Math.max(Math.round(stop), 0), lastStop(timeline));
  const time = timeline.since + clamped * timeline.bucketMs;
  return time >= timeline.until ? null : time;
}

/** 某个时刻落在哪条分界线上（取最近的）；null（现在）在最右端。 */
export function timeToStop(timeline: Timeline, time: number | null): number {
  if (time === null) return lastStop(timeline);
  const stop = Math.round((time - timeline.since) / timeline.bucketMs);
  return Math.min(Math.max(stop, 0), lastStop(timeline));
}

/** 分界线在时间线上的水平位置，0 到 1。 */
export function stopToFraction(timeline: Timeline, stop: number): number {
  return Math.min(Math.max(stop / lastStop(timeline), 0), 1);
}

export function fractionToStop(timeline: Timeline, fraction: number): number {
  return Math.min(Math.max(Math.round(fraction * lastStop(timeline)), 0), lastStop(timeline));
}

/** 写进网址的时刻：UTC、精确到秒。 */
export function toParam(time: number): string {
  return new Date(time).toISOString().replace(/\.\d{3}Z$/, "Z");
}

/** 读网址里的时刻。不是合法时间就当没给。 */
export function fromParam(value: unknown): number | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T[\d:.]+(Z|[+-]\d{2}:\d{2})$/.test(value)) {
    return null;
  }
  const time = Date.parse(value);
  return Number.isNaN(time) ? null : time;
}

export interface Tick {
  fraction: number;
  label: string;
}

export interface Mark {
  fraction: number;
  time: number;
}

/**
 * 时间线上落在整齐时刻的位置：每 stepMinutes 分钟一个，按本地时间对齐。
 * 30 分钟落在整点和半点，180 分钟落在 0、3、6……点，1440 分钟落在零点。
 */
export function marks(timeline: Timeline, stepMinutes: number): Mark[] {
  const span = timeline.until - timeline.since;
  if (span <= 0 || stepMinutes <= 0) return [];
  const midnight = new Date(timeline.since);
  midnight.setHours(0, 0, 0, 0);
  const result: Mark[] = [];
  let k = Math.ceil((timeline.since - midnight.getTime()) / (stepMinutes * 60_000) - 1e-9);
  for (;;) {
    const cursor = new Date(midnight);
    cursor.setMinutes(k * stepMinutes);
    const time = cursor.getTime();
    if (time > timeline.until) break;
    if (time >= timeline.since) result.push({ fraction: (time - timeline.since) / span, time });
    k += 1;
  }
  return result;
}

/** 时间线下方的刻度：落在整点（或零点）上，数量随跨度调整。 */
export function ticks(timeline: Timeline): Tick[] {
  const span = timeline.until - timeline.since;
  const HOUR = 3_600_000;
  const stepHours = span <= 8 * HOUR ? 1 : span <= 36 * HOUR ? 3 : 24;
  const result: Tick[] = [];

  const cursor = new Date(timeline.since);
  cursor.setMinutes(0, 0, 0);
  cursor.setHours(Math.ceil(cursor.getHours() / stepHours) * stepHours);
  while (cursor.getTime() < timeline.since) cursor.setHours(cursor.getHours() + stepHours);

  for (; cursor.getTime() <= timeline.until; cursor.setHours(cursor.getHours() + stepHours)) {
    const fraction = (cursor.getTime() - timeline.since) / span;
    const midnight = cursor.getHours() === 0;
    const label =
      stepHours === 24 || midnight
        ? `${cursor.getMonth() + 1}月${cursor.getDate()}日`
        : `${String(cursor.getHours()).padStart(2, "0")}:00`;
    result.push({ fraction, label });
  }
  return result;
}
