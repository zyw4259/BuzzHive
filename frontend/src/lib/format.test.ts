import { describe, expect, it } from "vitest";

import {
  formatAgo,
  formatClock,
  formatCount,
  formatDate,
  formatEvery,
  formatMoment,
  formatSpan,
  formatUntil,
  safeHref,
} from "./format";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

// 北京时间 2026-12-11 23:42（星期五）
const T = Date.parse("2026-12-11T15:42:00Z");

describe("formatCount", () => {
  it.each([
    [0, "0"],
    [927, "927"],
    [9435, "9,435"],
    [12_345, "1.2万"],
    [30_000, "3万"],
    [338_000, "33.8万"],
    [1_169_724, "117万"],
    [13_040_000, "1304万"],
    [250_000_000, "2.5亿"],
  ])("%d → %s", (value, text) => {
    expect(formatCount(value)).toBe(text);
  });
});

describe("时刻", () => {
  it("按本地时区显示时间和日期", () => {
    expect(formatClock(T)).toBe("23:42");
    expect(formatDate(T)).toBe("12月11日 星期五");
  });

  it("同一天只写时间，跨天带上日期", () => {
    expect(formatMoment(T, T + 10 * MINUTE)).toBe("23:42");
    expect(formatMoment(T, T + HOUR)).toBe("12月11日 23:42");
  });
});

describe("时长", () => {
  it.each([
    [30_000, "不到 1 分钟"],
    [26 * MINUTE, "26 分钟"],
    [2 * HOUR, "2 小时"],
    [9 * HOUR + 20 * MINUTE, "9 小时 20 分钟"],
    [3 * DAY + 5 * HOUR, "3 天 5 小时"],
  ])("formatSpan(%d) → %s", (ms, text) => {
    expect(formatSpan(ms)).toBe(text);
  });

  it("过去的时刻只取最大的单位", () => {
    expect(formatAgo(T - 20_000, T)).toBe("刚刚");
    expect(formatAgo(T - 3 * MINUTE, T)).toBe("3 分钟前");
    expect(formatAgo(T - 5 * HOUR - 40 * MINUTE, T)).toBe("5 小时前");
    expect(formatAgo(T - 2 * DAY, T)).toBe("2 天前");
  });

  it("将来的时刻", () => {
    expect(formatUntil(T - 1000, T)).toBe("马上");
    expect(formatUntil(T + 40_000, T)).toBe("40 秒后");
    expect(formatUntil(T + 7 * MINUTE, T)).toBe("7 分钟后");
  });

  it("抓取周期", () => {
    expect(formatEvery(300)).toBe("每 5 分钟");
    expect(formatEvery(3600)).toBe("每 1 小时");
    expect(formatEvery(5400)).toBe("每 1.5 小时");
  });
});

describe("safeHref", () => {
  it("放行 http 和 https", () => {
    expect(safeHref("https://example.com/a?b=1")).toBe("https://example.com/a?b=1");
    expect(safeHref("http://example.com")).toBe("http://example.com");
  });

  it("其余一律不放行", () => {
    expect(safeHref("javascript:alert(1)")).toBeUndefined();
    expect(safeHref("data:text/html,<script>1</script>")).toBeUndefined();
    expect(safeHref("不是网址")).toBeUndefined();
  });
});
