import { describe, expect, it } from "vitest";

import type { EditionProgress, ShelfSlot } from "@/api/client";

import {
  formatElapsed,
  formatSize,
  periodDigits,
  periodName,
  periodNearness,
  reportTitle,
  scopeKey,
  scopeName,
  slotAt,
  stageLabel,
  stepFraction,
  stepReading,
  stepStates,
  viewOf,
  weekdayOf,
  writerName,
} from "./report";

function progress(stage: string | null, steps: EditionProgress["steps"] = {}, status = "running"): EditionProgress {
  return { status, stage, seq: 1, steps, preview: null, note: null, elapsed_ms: 0, error: null };
}

/** 北京时间一天一格：start 是当天零点（UTC 前一天 16:00）。 */
function daily(day: string): Pick<ShelfSlot, "period"> {
  const start = Date.parse(`${day}T00:00:00+08:00`);
  return {
    period: {
      kind: "daily",
      key: day,
      label: day,
      first_day: day,
      last_day: day,
      start: new Date(start).toISOString(),
      end: new Date(start + 86_400_000).toISOString(),
    },
  };
}

describe("范围", () => {
  it("换成接口用的键，选了平台时以平台为准", () => {
    expect(scopeKey({})).toBe("all");
    expect(scopeKey({ cat: "tech" })).toBe("category:tech");
    expect(scopeKey({ src: "weibo" })).toBe("source:weibo");
    expect(scopeKey({ cat: "tech", src: "github" })).toBe("source:github");
  });

  it("范围和报告的名字", () => {
    expect(scopeName({})).toBe("全网");
    expect(scopeName({ cat: "finance" })).toBe("金融");
    expect(scopeName({ src: "weibo" }, "微博")).toBe("微博");
    expect(scopeName({ src: "weibo" })).toBe("weibo");
    expect(reportTitle("全网", "daily")).toBe("全网日报");
    expect(reportTitle("微博", "weekly")).toBe("微博周报");
  });
});

describe("档期", () => {
  const slots = [daily("2026-12-10"), daily("2026-12-11"), daily("2026-12-12")];
  const at = (text: string) => Date.parse(text);

  it("正在看哪个时刻，就落在它所在的那一格", () => {
    expect(slotAt(slots, at("2026-12-11T09:30:00+08:00"))).toBe(1);
    expect(slotAt(slots, at("2026-12-12T00:00:00+08:00"))).toBe(2); // 零点属于新的一天
    expect(slotAt(slots, at("2026-12-11T23:59:59+08:00"))).toBe(1);
  });

  it("比报架还早取最早的一格，比报架还晚取最近的一格", () => {
    expect(slotAt(slots, at("2026-12-01T12:00:00+08:00"))).toBe(0);
    expect(slotAt(slots, at("2026-12-20T12:00:00+08:00"))).toBe(2);
    expect(slotAt([], at("2026-12-12T12:00:00+08:00"))).toBe(-1);
  });

  it("档期的写法不经过浏览器的时区", () => {
    expect(periodName({ kind: "daily", first_day: "2026-12-12", last_day: "2026-12-12" })).toBe("12月12日 周六");
    expect(periodName({ kind: "weekly", first_day: "2026-12-07", last_day: "2026-12-13" })).toBe("12月7日 – 12月13日");
    expect(weekdayOf("2026-12-13")).toBe("周日");
    expect(periodDigits("2026-12-12")).toBe("12-12");
    expect(periodDigits("2026-W50")).toBe("W50");
  });

  it("离现在最近的两格有名字", () => {
    expect(periodNearness("daily", 0)).toBe("今天");
    expect(periodNearness("daily", 1)).toBe("昨天");
    expect(periodNearness("daily", 2)).toBeNull();
    expect(periodNearness("weekly", 0)).toBe("本周");
    expect(periodNearness("weekly", 1)).toBe("上周");
  });
});

describe("面板显示哪一种内容", () => {
  const report = { pages: 4, size: 400_000, url: "", download_url: "", cover_url: "" };

  it("还没生成过：有数据就可以生成，没有数据就说写不出来", () => {
    expect(viewOf({ entries: 120 }, null)).toBe("compose");
    expect(viewOf({ entries: 0 }, null)).toBe("empty");
    expect(viewOf(undefined, null)).toBe("compose");
  });

  it("跟着最新一版的状态走", () => {
    expect(viewOf({ entries: 120 }, { status: "queued", report: null })).toBe("working");
    expect(viewOf({ entries: 120 }, { status: "running", report: null })).toBe("working");
    expect(viewOf({ entries: 120 }, { status: "published", report })).toBe("ready");
    expect(viewOf({ entries: 120 }, { status: "failed", report: null })).toBe("failed");
  });

  it("发表了却没有报告的旧版本，当作还没生成过", () => {
    expect(viewOf({ entries: 120 }, { status: "published", report: null })).toBe("compose");
  });
});

describe("生成进度", () => {
  it("正在做的那个阶段是 active，它前面的是 done", () => {
    expect(stepStates(progress("write"))).toEqual({
      gather: "done",
      cluster: "done",
      select: "done",
      write: "active",
      review: "pending",
      typeset: "pending",
    });
  });

  it("取材与聚合同属一个阶段：取材的读数到了才算聚合在做", () => {
    expect(stepStates(progress("gather"))).toMatchObject({ gather: "active", cluster: "pending" });
    expect(stepStates(progress("gather", { gather: { feeds: 3 }, cluster: { stories: 9 } }))).toMatchObject({
      gather: "done",
      cluster: "active",
      select: "pending",
    });
  });

  it("排版是最后一步；发表之后全部做完", () => {
    expect(stepStates(progress("typeset"))).toMatchObject({ review: "done", typeset: "active" });
    expect(Object.values(stepStates(progress("typeset", {}, "published")))).toEqual(Array(6).fill("done"));
  });

  it("排队中一步都还没开始", () => {
    expect(Object.values(stepStates(progress(null, {}, "queued")))).toEqual(Array(6).fill("pending"));
    expect(stepFraction(null)).toBe(0);
    expect(stageLabel(null)).toBe("排队中");
    expect(stageLabel(progress(null, {}, "queued"))).toBe("排队中");
  });

  it("按钮上的圆环：做完的步数，正在做的算半步", () => {
    expect(stepFraction(progress("gather"))).toBeCloseTo(0.5 / 6);
    expect(stepFraction(progress("write"))).toBeCloseTo(3.5 / 6);
    expect(stepFraction(progress("typeset"))).toBeCloseTo(5.5 / 6);
    expect(stepFraction(progress("typeset", {}, "published"))).toBe(1);
  });

  it("按钮上的一个词", () => {
    expect(stageLabel(progress("gather"))).toBe("取材中");
    expect(stageLabel(progress("select"))).toBe("选稿中");
    expect(stageLabel(progress("write"))).toBe("撰写中");
    expect(stageLabel(progress("review"))).toBe("校对中");
    expect(stageLabel(progress("typeset"))).toBe("排版中");
  });

  it("各步的读数", () => {
    const steps = {
      gather: { feeds: 16, snapshots: 300, entries: 1414 },
      cluster: { stories: 1278, multi_source: 78 },
      select: { selected: 40 },
      write: { model: "some-model", chars: 1204, round: 0 },
      review: { round: 0, errors: 0, warnings: 0, citations: 31 },
      typeset: { pages: 4, bytes: 412_000 },
    };
    const done = progress("typeset", steps);
    expect(stepReading("gather", done)).toBe("16 个榜单 · 1,414 条");
    expect(stepReading("cluster", done)).toBe("1,278 件事 · 78 件跨平台");
    expect(stepReading("select", done)).toBe("入选 40 件");
    expect(stepReading("write", done)).toBe("已写 1,204 字");
    expect(stepReading("review", done)).toBe("31 处依据");
    expect(stepReading("typeset", done)).toBe("4 页");
  });

  it("还没有读数、规则模板、校对没过", () => {
    expect(stepReading("typeset", progress("write"))).toBeNull();
    expect(stepReading("write", progress("review", { write: { writer: "template", calls: 0 } }))).toBe("规则模板");
    expect(stepReading("review", progress("review", { review: { round: 0, errors: 2, warnings: 1 } }))).toBe(
      "3 处要改",
    );
    expect(stepReading("review", progress("review", { review: { round: 1, errors: 0, warnings: 0 } }))).toBe("通过");
  });
});

describe("读数的写法", () => {
  it("时长", () => {
    expect(formatElapsed(0)).toBe("0:00");
    expect(formatElapsed(42_900)).toBe("0:42");
    expect(formatElapsed(125_000)).toBe("2:05");
    expect(formatElapsed(-5)).toBe("0:00");
  });

  it("文件大小", () => {
    expect(formatSize(300)).toBe("1 KB");
    expect(formatSize(412_345)).toBe("403 KB");
    expect(formatSize(1_258_291)).toBe("1.2 MB");
  });

  it("谁写的", () => {
    expect(writerName({ writer: "model", model: "some-model" })).toBe("some-model");
    expect(writerName({ writer: "model", model: null })).toBe("模型");
    expect(writerName({ writer: "template", model: null })).toBe("规则简版");
  });
});
