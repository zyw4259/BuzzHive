import { describe, expect, it } from "vitest";

import type { Board, Entry } from "@/api/client";

import { factsOf, heatRatio, labelOf, movementOf, peakHeat, textOf } from "./board";

function entry(patch: Partial<Entry> = {}): Entry {
  return {
    item_id: "00000000-0000-0000-0000-000000000001",
    rank: 3,
    previous_rank: 3,
    title: "标题",
    url: "https://example.com/1",
    heat: null,
    excerpt: null,
    author: null,
    published_at: null,
    first_seen_at: "2026-12-11T08:00:00Z",
    best_rank: 3,
    extra: {},
    ...patch,
  };
}

function board(patch: Partial<Board> = {}): Board {
  return {
    feed: {
      slug: "weibo-hot",
      name: "微博热搜",
      kind: "ranking",
      item_type: "hot_topic",
      category: "general",
      source_slug: "weibo",
      source_name: "微博",
      source_homepage: "https://weibo.com",
      heat_label: "热度",
    },
    captured_at: "2026-12-11T09:00:00Z",
    previous_captured_at: "2026-12-11T08:50:00Z",
    next_captured_at: null,
    entries: [],
    ...patch,
  };
}

describe("movementOf", () => {
  it("和上一份快照比位次", () => {
    expect(movementOf(entry({ rank: 2, previous_rank: 5 }), board())).toEqual({ kind: "up", by: 3 });
    expect(movementOf(entry({ rank: 9, previous_rank: 4 }), board())).toEqual({ kind: "down", by: 5 });
    expect(movementOf(entry({ rank: 3, previous_rank: 3 }), board())).toEqual({ kind: "same" });
  });

  it("上一份里没有它，就是新上榜", () => {
    expect(movementOf(entry({ previous_rank: null }), board())).toEqual({ kind: "new" });
  });

  it("没有上一份快照可比时不下结论", () => {
    const first = board({ previous_captured_at: null });
    expect(movementOf(entry({ previous_rank: null }), first)).toBeNull();
  });

  it("没有位次的条目（快讯）不谈变化", () => {
    expect(movementOf(entry({ rank: null, previous_rank: null }), board())).toBeNull();
  });
});

describe("热度条", () => {
  it("长度是相对榜单里最高热度的比例", () => {
    const entries = [entry({ heat: 400 }), entry({ heat: 100 }), entry({ heat: null })];
    const peak = peakHeat(entries);
    expect(peak).toBe(400);
    expect(entries.map((item) => heatRatio(item, peak))).toEqual([1, 0.25, 0]);
  });

  it("整个榜单都没有热度时全是零", () => {
    expect(peakHeat([entry(), entry()])).toBe(0);
    expect(heatRatio(entry({ heat: 5 }), 0)).toBe(0);
  });
});

describe("textOf", () => {
  it("标题只是正文的开头时，只显示完整的正文", () => {
    const result = textOf(
      entry({ title: "纳指涨1.01%，道指涨0.44%…", excerpt: "纳指涨1.01%，道指涨0.44%，标普500指数涨0.57%。" }),
    );
    expect(result).toEqual({ title: "纳指涨1.01%，道指涨0.44%，标普500指数涨0.57%。", excerpt: null });
  });

  it("正文以【标题】开头时，去掉重复的这一段", () => {
    const result = textOf(entry({ title: "盖茨批评干预", excerpt: "【盖茨批评干预】微软联合创始人表示……" }));
    expect(result).toEqual({ title: "盖茨批评干预", excerpt: "微软联合创始人表示……" });
  });

  it("标题和摘要不相干时原样显示", () => {
    expect(textOf(entry({ title: "一个问题", excerpt: "问题的补充说明" }))).toEqual({
      title: "一个问题",
      excerpt: "问题的补充说明",
    });
  });

  it("没有摘要，或摘要与标题完全相同", () => {
    expect(textOf(entry({ excerpt: null })).excerpt).toBeNull();
    expect(textOf(entry({ excerpt: "标题" })).excerpt).toBeNull();
  });
});

describe("factsOf", () => {
  it("挑出认识的字段，数量带上单位", () => {
    const facts = factsOf(
      entry({ extra: { language: "Python", stars: 23_000, forks: 2175, period: "daily", unknown: 1 } }),
      "今日星标",
    );
    expect(facts.map((fact) => fact.text)).toEqual(["Python", "2.3万 星标", "2,175 复刻"]);
    expect(facts[0]?.dot).toBe("#3572a5"); // 语言带上 GitHub 用的颜色
  });

  it("已经作为热度显示的数量不再重复", () => {
    const facts = factsOf(entry({ extra: { replies: 42, node: "分享发现" } }), "回复");
    expect(facts.map((fact) => fact.text)).toEqual(["分享发现"]);
  });

  it("标签最多三个，讨论链接放在最后", () => {
    const facts = factsOf(
      entry({ extra: { tags: ["a", "b", "c", "d"], discussion_url: "https://news.ycombinator.com/item?id=1" } }),
      null,
    );
    expect(facts.map((fact) => fact.text)).toEqual(["a", "b", "c", "讨论"]);
    expect(facts.at(-1)?.href).toBe("https://news.ycombinator.com/item?id=1");
  });
});

describe("labelOf", () => {
  it("取平台自己打的标记，并分出轻重", () => {
    expect(labelOf({ label: "沸" })).toEqual({ text: "沸", tone: "boil" });
    expect(labelOf({ label: "热" })).toEqual({ text: "热", tone: "hot" });
    expect(labelOf({ important: true })).toEqual({ text: "重要", tone: "boil" });
    expect(labelOf({ reason: "百万播放" })).toEqual({ text: "百万播放", tone: "hot" });
  });

  it("头条的英文代号换成中文，认不出的代号不显示", () => {
    expect(labelOf({ label: "refuteRumors" })).toEqual({ text: "辟谣", tone: "info" });
    expect(labelOf({ label: "new" })).toEqual({ text: "新", tone: "info" });
    expect(labelOf({ label: "boom" })).toBeNull();
  });

  it("没有标记", () => {
    expect(labelOf({ label: "  " })).toBeNull();
    expect(labelOf({ reason: "" })).toBeNull();
    expect(labelOf({})).toBeNull();
  });
});
