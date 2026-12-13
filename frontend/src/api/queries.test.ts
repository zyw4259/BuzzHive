import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "./client";
import { boardQuery, storiesQuery } from "./queries";

afterEach(() => { vi.restoreAllMocks(); });

it("实时、6 小时、24 小时、7 天分别查榜，回看快照时不传窗口", async () => {
  const client = new QueryClient();
  const stories = vi.spyOn(api, "stories").mockResolvedValue({
    at: "2026-12-13T00:00:00Z", category: "tech", multi_source: 0, total: 0,
    counts: {}, feeds: [], stories: [],
  });
  const at = "2026-12-12T04:00:00Z";
  for (const range of [undefined, "6h", "24h", "7d"] as const) {
    await client.query(storiesQuery(undefined, "tech", range));
  }
  await client.query(storiesQuery(at, "tech", "7d"));
  await client.query(storiesQuery(at, "tech", "24h"));
  expect(stories.mock.calls.map(([params]) => params.hours)).toEqual([undefined, 6, 24, 168, undefined]);
  expect(stories.mock.calls.at(-1)?.[0]).toEqual({ at, category: "tech" });
  await client.query(storiesQuery(undefined, "tech", "7d", "new", 180));
  expect(stories.mock.calls.at(-1)?.[0]).toEqual({hours: 168, category: "tech", order: "new", limit: 180});
  client.clear();
});

it("平台榜的缓存随滚动范围变化，回看仍按时刻缓存", () => {
  const key = (range: "7d" | "24h", at?: string) => boardQuery("weibo-hot", at, range).queryKey;
  expect(key("7d")).not.toEqual(key("24h"));
  expect(key("7d", "t")).toEqual(key("24h", "t"));
});
