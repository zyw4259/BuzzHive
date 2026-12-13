import { describe, expect, it } from "vitest";

import type { Board, Entry, FeedRef, Story, StoryMember } from "@/api/client";

import { indexFeeds, latestFlashes, perSource, placeOf, risers, sortStories } from "./stories";

function feed(slug: string, source: string, patch: Partial<FeedRef> = {}): FeedRef {
  return {
    slug,
    name: slug,
    kind: "ranking",
    item_type: "hot_topic",
    category: "general",
    source_slug: source,
    source_name: source,
    source_homepage: `https://${source}.test`,
    heat_label: null,
    ...patch,
  };
}

const WEIBO = feed("weibo-hot", "weibo", { source_name: "微博" });
const HN = feed("hackernews-top", "hackernews", { source_name: "Hacker News", category: "tech" });
const DAILY = feed("github-trending-daily", "github", { name: "GitHub Trending 日榜", category: "tech" });
const WEEKLY = feed("github-trending-weekly", "github", { name: "GitHub Trending 周榜", category: "tech" });
const WSCN = feed("wallstreetcn-live", "wallstreetcn", { kind: "stream", category: "finance", source_name: "华尔街见闻" });
const FEEDS = indexFeeds([WEIBO, HN, DAILY, WEEKLY, WSCN]);

function member(feedSlug: string, patch: Partial<StoryMember> = {}): StoryMember {
  return {
    feed_slug: feedSlug,
    item_id: `${feedSlug}-1`,
    rank: 1,
    previous_rank: null,
    title: "标题",
    url: "https://example.test/1",
    heat: null,
    published_at: null,
    first_seen_at: "2026-12-12T03:00:00Z",
    extra: {},
    score: 1 / 11,
    ...patch,
  };
}

function story(id: string, members: StoryMember[], patch: Partial<Story> = {}): Story {
  return { id, heat: 33, score: 1 / 11, sources: 1, first_seen_at: "2026-12-12T03:00:00Z", members, ...patch };
}

describe("placeOf", () => {
  it("写出平台和名次：中文名直接接「第」，西文名空一格", () => {
    expect(placeOf(member("weibo-hot", { rank: 4 }), WEIBO, FEEDS)).toBe("微博第 4");
    expect(placeOf(member("hackernews-top"), HN, FEEDS)).toBe("HN 第 1");
  });

  it("一个平台有几个榜单时写出是哪一个", () => {
    expect(placeOf(member("github-trending-weekly", { rank: 3 }), WEEKLY, FEEDS)).toBe("GitHub 周榜第 3");
  });

  it("快讯没有名次，写发布时间", () => {
    const flash = member("wallstreetcn-live", { rank: null, published_at: "2026-12-12T02:57:00Z" });
    expect(placeOf(flash, WSCN, FEEDS)).toBe("华尔街见闻 10:57"); // 测试固定在北京时间
  });
});

describe("perSource", () => {
  it("同一平台的几个榜单只留得分最高的一条", () => {
    const repo = story("repo", [
      member("github-trending-daily", { score: 1 / 11 }),
      member("github-trending-weekly", { rank: 3, score: 1 / 13 }),
      member("hackernews-top", { rank: 2, score: 1 / 12 }),
    ]);
    expect(perSource(repo, FEEDS).map((place) => place.feed.slug)).toEqual([
      "github-trending-daily",
      "hackernews-top",
    ]);
  });
});

describe("sortStories", () => {
  const older = story("old", [member("weibo-hot")], { score: 0.2, first_seen_at: "2026-12-12T01:00:00Z" });
  const newer = story("new", [member("weibo-hot")], { score: 0.1, first_seen_at: "2026-12-12T03:00:00Z" });

  it("按热度就是接口给的顺序", () => {
    expect(sortStories([older, newer], "heat").map((s) => s.id)).toEqual(["old", "new"]);
  });

  it("最新上榜的在前", () => {
    expect(sortStories([older, newer], "new").map((s) => s.id)).toEqual(["new", "old"]);
  });
});

function entry(rank: number | null, previous: number | null, patch: Partial<Entry> = {}): Entry {
  return {
    item_id: `item-${String(rank)}-${String(previous)}`,
    rank,
    previous_rank: previous,
    title: `第 ${String(rank)} 条`,
    url: "https://example.test/",
    heat: null,
    excerpt: null,
    author: null,
    published_at: null,
    first_seen_at: "2026-12-12T03:00:00Z",
    best_rank: rank,
    extra: {},
    ...patch,
  };
}

function board(info: FeedRef, entries: Entry[], previous: string | null = "2026-12-12T02:50:00Z"): Board {
  return { feed: info, captured_at: "2026-12-12T03:00:00Z", previous_captured_at: previous, next_captured_at: null, entries };
}

describe("risers", () => {
  it("新进前十的和上升至少两位的，跳得多的在前", () => {
    const found = risers([
      board(WEIBO, [entry(1, 1), entry(2, 9), entry(4, null), entry(12, null), entry(5, 6)]),
    ]);
    expect(found.map((riser) => [riser.entry.rank, riser.jump])).toEqual([
      [4, "new"], // 从榜外到第 4，算升了 17 位
      [2, 7],
    ]);
  });

  it("没有上一份快照可比时不算", () => {
    expect(risers([board(WEIBO, [entry(1, null)], null)])).toEqual([]);
  });
});

describe("latestFlashes", () => {
  it("只取快讯，按时间倒序", () => {
    const flashes = latestFlashes([
      board(WEIBO, [entry(1, 1)]),
      board(WSCN, [
        entry(null, null, { item_id: "a", published_at: "2026-12-12T02:00:00Z" }),
        entry(null, null, { item_id: "b", published_at: "2026-12-12T02:30:00Z" }),
      ]),
    ]);
    expect(flashes.map((flash) => flash.entry.item_id)).toEqual(["b", "a"]);
  });
});
