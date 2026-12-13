/** 「解读报告」面板用到的推导：范围、档期、进度的读数。纯函数，便于测试。 */
import type {
  EditionBrief,
  EditionKind,
  EditionProgress,
  Period,
  ShelfSlot,
} from "@/api/client";

import { type Category, categoryLabel } from "./board";

export const KINDS = [
  { value: "daily", label: "日报" },
  { value: "weekly", label: "周报" },
] as const satisfies readonly { value: EditionKind; label: string }[];

export function kindLabel(kind: EditionKind): string {
  return kind === "daily" ? "日报" : "周报";
}

// ---------------------------------------------------------------- 范围

/** 正在看的是哪张榜：某个领域、某个平台，都没有就是全网。 */
export interface ScopeChoice {
  cat?: Category | undefined;
  src?: string | undefined;
}

/** 换成接口用的键：all、category:tech、source:weibo。选了平台时以平台为准。 */
export function scopeKey({ cat, src }: ScopeChoice): string {
  if (src !== undefined) return `source:${src}`;
  if (cat !== undefined) return `category:${cat}`;
  return "all";
}

/** 范围的名字：全网、技术、微博。 */
export function scopeName(choice: ScopeChoice, sourceName?: string): string {
  if (choice.src !== undefined) return sourceName ?? choice.src;
  return choice.cat ? categoryLabel(choice.cat) : "全网";
}

/** 报告的名字：全网日报、技术周报、微博日报。 */
export function reportTitle(scopeLabel: string, kind: EditionKind): string {
  return `${scopeLabel}${kindLabel(kind)}`;
}

// ---------------------------------------------------------------- 档期

/**
 * 某个时刻落在报架的哪一格（格子由远到近）。
 * 比最早的一格还早就取最早的一格，比最近的一格还晚就取最近的一格；报架是空的返回 -1。
 */
export function slotAt(
  slots: readonly Pick<ShelfSlot, "period">[],
  time: number,
): number {
  if (slots.length === 0) return -1;
  for (let index = slots.length - 1; index >= 0; index -= 1) {
    const slot = slots[index];
    if (slot && time >= Date.parse(slot.period.start)) return index;
  }
  return 0;
}

const WEEKDAYS = [
  "周日",
  "周一",
  "周二",
  "周三",
  "周四",
  "周五",
  "周六",
] as const;

/** 当地日期是星期几。按 UTC 解析再按 UTC 取，结果与浏览器所在的时区无关。 */
export function weekdayOf(isoDate: string): string {
  return WEEKDAYS[new Date(`${isoDate}T00:00:00Z`).getUTCDay()] ?? "";
}

const monthDay = (iso: string) =>
  `${Number(iso.slice(5, 7))}月${Number(iso.slice(8, 10))}日`;

/** 档期的写法：12月12日 周六；12月7日 – 12月13日。日期是接口给的当地日期，不经过时区换算。 */
export function periodName(
  period: Pick<Period, "kind" | "first_day" | "last_day">,
): string {
  if (period.kind === "daily")
    return `${monthDay(period.first_day)} ${weekdayOf(period.first_day)}`;
  return `${monthDay(period.first_day)} – ${monthDay(period.last_day)}`;
}

/** 期号：日报 12-12，周报 W50。 */
export function periodDigits(periodKey: string): string {
  // 两种键都是「四位年份加一个连字符」开头：2026-12-12、2026-W50
  return periodKey.slice(5);
}

/** 离现在多近：今天、昨天、本周、上周；更早的不写。back 是从最近的一格往回数了几格。 */
export function periodNearness(kind: EditionKind, back: number): string | null {
  const names = kind === "daily" ? ["今天", "昨天"] : ["本周", "上周"];
  return names[back] ?? null;
}

// ---------------------------------------------------------------- 面板显示哪一种内容

export type PanelView = "compose" | "empty" | "working" | "ready" | "failed";

/**
 * 选中的这一期该显示什么：
 *   working  正在生成（或排队）
 *   ready    已经有一份报告
 *   failed   上一次没有生成出来
 *   empty    这段时间没有采集到内容，写不出来
 *   compose  还没有生成过，可以生成
 */
export function viewOf(
  slot: Pick<ShelfSlot, "entries"> | undefined,
  edition: Pick<EditionBrief, "status" | "report"> | null | undefined,
): PanelView {
  if (edition?.status === "queued" || edition?.status === "running")
    return "working";
  if (edition?.status === "published" && edition.report) return "ready";
  if (slot !== undefined && slot.entries === 0) return "empty";
  if (edition?.status === "failed") return "failed";
  return "compose";
}

// ---------------------------------------------------------------- 生成进度

export const STEPS = [
  { key: "gather", label: "取材", stage: "gather" },
  { key: "cluster", label: "聚合", stage: "gather" },
  { key: "select", label: "选稿", stage: "select" },
  { key: "write", label: "撰写", stage: "write" },
  { key: "review", label: "校对", stage: "review" },
  { key: "typeset", label: "排版", stage: "typeset" },
] as const;

export type StepKey = (typeof STEPS)[number]["key"];
export type StepState = "pending" | "active" | "done";

const STAGE_ORDER = ["gather", "select", "write", "review", "typeset"];

/** 流水线每一步的状态：正在做的那个阶段是 active，它前面的是 done。 */
export function stepStates(
  progress: EditionProgress | null | undefined,
): Record<StepKey, StepState> {
  const current = STAGE_ORDER.indexOf(progress?.stage ?? "");
  const finished = progress?.status === "published";
  const states = {} as Record<StepKey, StepState>;
  for (const step of STEPS) {
    const own = STAGE_ORDER.indexOf(step.stage);
    // 取材与聚合同属一个阶段：取材的读数到了，就算取材做完、聚合在做
    const gathered =
      step.key === "gather" &&
      current === 0 &&
      progress?.steps.cluster !== undefined;
    const waiting =
      step.key === "cluster" &&
      current === 0 &&
      progress?.steps.cluster === undefined;
    states[step.key] =
      finished || own < current || gathered
        ? "done"
        : own === current && !waiting
          ? "active"
          : "pending";
  }
  return states;
}

/** 做到哪儿了，0 到 1：做完的步数，正在做的那一步算半步。按钮上的小圆环用它。 */
export function stepFraction(
  progress: EditionProgress | null | undefined,
): number {
  const states = Object.values(stepStates(progress));
  const done = states.filter((state) => state === "done").length;
  const active = states.some((state) => state === "active") ? 0.5 : 0;
  return Math.min(1, (done + active) / STEPS.length);
}

/** 按钮上的一个词：排队中、取材中、撰写中…… */
export function stageLabel(
  progress: EditionProgress | null | undefined,
): string {
  if (!progress || progress.status === "queued" || progress.stage === null)
    return "排队中";
  const states = stepStates(progress);
  const active = STEPS.find((step) => states[step.key] === "active");
  return active ? `${active.label}中` : "生成中";
}

const count = (value: unknown): string | null =>
  typeof value === "number" ? value.toLocaleString("en-US") : null;

/** 流水线每一步的读数：取材「16 个榜单 · 1,414 条」这样的一句。还没有读数时是 null。 */
export function stepReading(
  key: StepKey,
  progress: EditionProgress | null | undefined,
): string | null {
  const reading = progress?.steps[key];
  if (!reading) return null;
  switch (key) {
    case "gather": {
      const feeds = count(reading.feeds);
      const entries = count(reading.entries);
      return feeds && entries ? `${feeds} 个榜单 · ${entries} 条` : null;
    }
    case "cluster": {
      const stories = count(reading.stories);
      const multi = count(reading.multi_source);
      return stories
        ? `${stories} 件事${multi ? ` · ${multi} 件跨平台` : ""}`
        : null;
    }
    case "select": {
      const selected = count(reading.selected);
      return selected ? `入选 ${selected} 件` : null;
    }
    case "write": {
      if (reading.writer === "template") return "规则模板";
      const chars = count(reading.chars);
      return chars ? `已写 ${chars} 字` : null;
    }
    case "review": {
      const citations = count(reading.citations);
      if (citations) return `${citations} 处依据`;
      const errors = typeof reading.errors === "number" ? reading.errors : 0;
      const warnings =
        typeof reading.warnings === "number" ? reading.warnings : 0;
      return errors + warnings > 0 ? `${errors + warnings} 处要改` : "通过";
    }
    case "typeset": {
      const pages = count(reading.pages);
      return pages ? `${pages} 页` : null;
    }
  }
}

/** 一段时长写成 0:42、2:05。 */
export function formatElapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** 文件大小：412 KB、1.2 MB。 */
export function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 谁写的：模型名，或者「规则简版」。 */
export function writerName(
  edition: Pick<EditionBrief, "writer" | "model">,
): string {
  return edition.writer === "model" ? (edition.model ?? "模型") : "规则简版";
}
