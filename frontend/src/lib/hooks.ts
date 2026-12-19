import { useCallback, useEffect, useRef, useState } from "react";

/**
 * 当前时间，每隔 stepMs 更新一次，并且对齐到整数个 stepMs（例如整分钟）。
 * 页面从后台切回来时立即更新，不会停在离开时的时间上。
 */
export function useNow(stepMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    let timer = 0;
    const schedule = () => {
      const untilNextStep = stepMs - (Date.now() % stepMs);
      timer = window.setTimeout(() => {
        setNow(Date.now());
        schedule();
      }, untilNextStep + 25);
    };
    const onVisible = () => {
      if (!document.hidden) setNow(Date.now());
    };
    schedule();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [stepMs]);

  return now;
}

/** 值稳定下来 delayMs 之后才跟着变。用于搜索框这类「等用户停手再查」的场合。 */
export function useDebounced<T>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSettled(value);
    }, delayMs);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, delayMs]);
  return settled;
}

/**
 * 值连续变化时，每 intervalMs 最多跟一次，并保证最后一个值不丢。
 * 用于拖动时间线：手上是连续的，查询按固定节奏跟上。
 */
export function useThrottled<T>(value: T, intervalMs: number): T {
  const [emitted, setEmitted] = useState(value);
  const lastEmit = useRef(0);

  useEffect(() => {
    const wait = Math.max(0, lastEmit.current + intervalMs - Date.now());
    const timer = window.setTimeout(() => {
      lastEmit.current = Date.now();
      setEmitted(value);
    }, wait);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, intervalMs]);

  return emitted;
}

/** 全局快捷键。matches 判断是不是要找的组合键。 */
export function useHotkey(matches: (event: KeyboardEvent) => boolean, handler: () => void): void {
  const latest = useRef({ matches, handler });
  useEffect(() => {
    latest.current = { matches, handler };
  });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (latest.current.matches(event)) {
        event.preventDefault();
        latest.current.handler();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, []);
}

/** 当前焦点是否在可以打字的地方。单键快捷键要避开这些场合。 */
export function isTyping(event: KeyboardEvent): boolean {
  const target = event.target;
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}

export const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);

/**
 * 时间线上选中的时刻，分三层，各有各的节奏：
 *   shown    手上拖到哪里就是哪里，立即变，驱动时间读数和指针；
 *   queried  按固定节奏跟上，驱动数据查询；
 *   网址      停手之后才写，这样浏览器的前进后退不会被拖动过程塞满。
 *
 * committed 是网址里的时刻（null 表示「现在」），commit 负责把时刻写进网址。
 */
export function useMoment(
  committed: number | null,
  commit: (time: number | null) => void,
): { shown: number | null; queried: number | null; set: (time: number | null) => void } {
  // base 记录「改动是相对于哪个网址值做的」。网址一旦变成别的值
  // （自己的提交落地了，或用户点了后退），草稿就自动失效。
  const [draft, setDraft] = useState({ value: committed, base: committed });
  const timer = useRef(0);

  // 来自后退、前进或外部链接的新时刻使上一段拖动失效，包括尚未提交的定时器。
  if (draft.base !== committed) setDraft({ value: committed, base: committed });

  const set = useCallback(
    (value: number | null) => {
      setDraft({ value, base: committed });
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        commit(value);
      }, 320);
    },
    [committed, commit],
  );

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
    },
    [committed],
  );

  const shown = draft.base === committed ? draft.value : committed;
  const queried = useThrottled(shown, 110);
  return { shown, queried, set };
}
