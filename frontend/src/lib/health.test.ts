import { describe, expect, it } from "vitest";

import type { FeedStatus } from "@/api/client";

import { freshnessOf, isLate } from "./health";

const NOW = Date.parse("2026-12-12T03:15:00Z");

function feed(patch: Partial<FeedStatus> = {}): FeedStatus {
  return {
    slug: "weibo-hot",
    name: "微博热搜",
    source_slug: "weibo",
    source_name: "微博",
    category: "general",
    section: null,
    kind: "ranking",
    enabled: true,
    interval_sec: 600,
    breaker_state: "closed",
    consecutive_failures: 0,
    next_run_at: "2026-12-12T03:20:00Z",
    last_attempt_at: "2026-12-12T03:10:00Z",
    last_success_at: "2026-12-12T03:10:00Z",
    last_error: null,
    ...patch,
  };
}

describe("isLate", () => {
  it("两个周期之内抓到过就算按时", () => {
    expect(isLate(feed(), NOW)).toBe(false);
    expect(isLate(feed({ last_success_at: "2026-12-12T02:56:00Z" }), NOW)).toBe(false); // 19 分钟前
  });

  it("超过两个周期没抓到，或停用、熔断、从没抓到过", () => {
    expect(isLate(feed({ last_success_at: "2026-12-12T02:54:00Z" }), NOW)).toBe(true); // 21 分钟前
    expect(isLate(feed({ enabled: false }), NOW)).toBe(true);
    expect(isLate(feed({ breaker_state: "open" }), NOW)).toBe(true);
    expect(isLate(feed({ last_success_at: null }), NOW)).toBe(true);
  });
});

describe("freshnessOf", () => {
  it("刚抓完是 1，过了一个周期是一半，到两个周期是 0", () => {
    expect(freshnessOf(feed({ last_success_at: "2026-12-12T03:15:00Z" }), NOW)).toBe(1);
    expect(freshnessOf(feed({ last_success_at: "2026-12-12T03:05:00Z" }), NOW)).toBeCloseTo(0.5);
    expect(freshnessOf(feed({ last_success_at: "2026-12-12T02:55:00Z" }), NOW)).toBe(0);
    expect(freshnessOf(feed({ last_success_at: "2026-12-12T01:00:00Z" }), NOW)).toBe(0);
  });

  it("从没抓到过是 0", () => {
    expect(freshnessOf(feed({ last_success_at: null }), NOW)).toBe(0);
  });
});
