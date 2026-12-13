import { describe, expect, it } from "vitest";

import type { TimelineData } from "@/api/client";

import {
  marks,
  buildTimeline,
  fractionToStop,
  fromParam,
  lastStop,
  stopToFraction,
  stopToTime,
  ticks,
  timeToStop,
  toParam,
} from "./time";

// 一小时的跨度，10 分钟一桶；「现在」是 09:07，所以最后一桶只过了 7 分钟
const DATA: TimelineData = {
  since: "2026-12-11T08:10:00Z",
  until: "2026-12-11T09:07:00Z",
  bucket_seconds: 600,
  buckets: [
    { at: "2026-12-11T08:10:00Z", feeds: 16, changes: 16, new_items: 480 },
    { at: "2026-12-11T08:40:00Z", feeds: 3, changes: 3, new_items: 0 },
    { at: "2026-12-11T09:00:00Z", feeds: 5, changes: 6, new_items: 12 },
  ],
};

const at = (clock: string) => Date.parse(`2026-12-11T${clock}:00Z`);

describe("buildTimeline", () => {
  const timeline = buildTimeline(DATA);

  it("把有变化的桶放到对应的位置，其余补零", () => {
    expect(timeline.buckets).toHaveLength(6); // 57 分钟向上取整到 6 个桶
    expect(timeline.buckets.map((bucket) => bucket.newItems)).toEqual([480, 0, 0, 0, 0, 12]);
    expect(timeline.buckets.map((bucket) => bucket.feeds)).toEqual([16, 0, 0, 3, 0, 5]);
    expect(timeline.peak).toBe(480);
  });

  it("没有任何变化时峰值为 1，避免除以零", () => {
    expect(buildTimeline({ ...DATA, buckets: [] }).peak).toBe(1);
  });
});

describe("分界线与时刻的换算", () => {
  const timeline = buildTimeline(DATA);

  it("最右端的分界线表示「现在」", () => {
    expect(lastStop(timeline)).toBe(6);
    expect(stopToTime(timeline, 6)).toBeNull();
    expect(timeToStop(timeline, null)).toBe(6);
  });

  it("其余分界线对应桶的边界时刻", () => {
    expect(stopToTime(timeline, 0)).toBe(at("08:10"));
    expect(stopToTime(timeline, 5)).toBe(at("09:00"));
    expect(timeToStop(timeline, at("08:30"))).toBe(2);
  });

  it("不在边界上的时刻取最近的分界线，超出范围的收到两端", () => {
    expect(timeToStop(timeline, at("08:34"))).toBe(2);
    expect(timeToStop(timeline, at("08:36"))).toBe(3);
    expect(timeToStop(timeline, at("03:00"))).toBe(0);
    expect(stopToTime(timeline, 99)).toBeNull();
    expect(stopToTime(timeline, -3)).toBe(at("08:10"));
  });

  it("位置与分界线互相换算", () => {
    expect(stopToFraction(timeline, 3)).toBe(0.5);
    expect(fractionToStop(timeline, 0.5)).toBe(3);
    expect(fractionToStop(timeline, 0.98)).toBe(6);
    expect(fractionToStop(timeline, -0.2)).toBe(0);
  });
});

describe("网址里的时刻", () => {
  it("写成精确到秒的 UTC 时间，并且读得回来", () => {
    const param = toParam(at("08:30"));
    expect(param).toBe("2026-12-11T08:30:00Z");
    expect(fromParam(param)).toBe(at("08:30"));
  });

  it("带时区偏移的写法也认", () => {
    expect(fromParam("2026-12-11T16:30:00+08:00")).toBe(at("08:30"));
  });

  it("不合法的值一律当作没给", () => {
    expect(fromParam(undefined)).toBeNull();
    expect(fromParam(42)).toBeNull();
    expect(fromParam("昨天")).toBeNull();
    expect(fromParam("2026-12-11")).toBeNull(); // 没有时间
    expect(fromParam("2026-12-11T08:30:00")).toBeNull(); // 没有时区
    expect(fromParam("2026-13-45T99:99:00Z")).toBeNull();
  });
});

describe("ticks", () => {
  it("短跨度每小时一个刻度，落在整点上", () => {
    const result = ticks(buildTimeline(DATA));
    expect(result.map((tick) => tick.label)).toEqual(["17:00"]); // 北京时间
    expect(result[0]?.fraction).toBeCloseTo(50 / 57);
  });

  it("一天的跨度每三小时一个刻度，零点写成日期", () => {
    const day = buildTimeline({
      since: "2026-12-10T16:00:00Z", // 北京时间 12 月 11 日 00:00
      until: "2026-12-11T15:30:00Z",
      bucket_seconds: 600,
      buckets: [],
    });
    expect(ticks(day).map((tick) => tick.label)).toEqual([
      "12月11日",
      "03:00",
      "06:00",
      "09:00",
      "12:00",
      "15:00",
      "18:00",
      "21:00",
    ]);
  });
});

describe("marks", () => {
  const day = buildTimeline({
    since: "2026-12-11T08:00:00Z", // 北京时间 16:00
    until: "2026-12-12T08:09:00Z", // 第二天 16:09
    bucket_seconds: 600,
    buckets: [],
  });
  const clock = (time: number) =>
    new Date(time).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });

  it("按本地时间对齐：三小时一个落在 0、3、6……点", () => {
    expect(marks(day, 180).map((mark) => clock(mark.time))).toEqual([
      "18:00",
      "21:00",
      "00:00",
      "03:00",
      "06:00",
      "09:00",
      "12:00",
      "15:00",
    ]);
  });

  it("起点正好落在整齐的时刻上时也算一个，位置按真实跨度算", () => {
    const result = marks(day, 360);
    expect(result.map((mark) => clock(mark.time))).toEqual(["18:00", "00:00", "06:00", "12:00"]);
    expect(marks(day, 30)[0]?.fraction).toBe(0);
    expect(result[1]?.fraction).toBeCloseTo((8 * 60) / (24 * 60 + 9));
  });
});

