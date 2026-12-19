import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useMoment, useThrottled } from "./hooks";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useMoment", () => {
  function setup(initial: number | null) {
    const commit = vi.fn();
    const hook = renderHook(({ committed }) => useMoment(committed, commit), {
      initialProps: { committed: initial },
    });
    return { commit, hook };
  }

  it("拖动时立刻显示新时刻，查询稍后跟上，网址最后才写", () => {
    const { commit, hook } = setup(null);

    act(() => {
      hook.result.current.set(1000);
    });
    expect(hook.result.current.shown).toBe(1000);
    expect(commit).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(120);
    });
    expect(hook.result.current.queried).toBe(1000);
    expect(commit).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(commit).toHaveBeenCalledExactlyOnceWith(1000);
  });

  it("连续拖动只把最后停下的时刻写进网址", () => {
    const { commit, hook } = setup(null);

    for (const time of [1000, 2000, 3000]) {
      act(() => {
        hook.result.current.set(time);
        vi.advanceTimersByTime(50);
      });
    }
    act(() => {
      vi.advanceTimersByTime(400);
    });

    expect(commit).toHaveBeenCalledExactlyOnceWith(3000);
    expect(hook.result.current.shown).toBe(3000);
  });

  it("网址被别处改了（比如点了后退），以网址为准", () => {
    const { hook, commit } = setup(null);

    act(() => {
      hook.result.current.set(1000);
    });
    expect(hook.result.current.shown).toBe(1000);

    hook.rerender({ committed: 5000 });
    expect(hook.result.current.shown).toBe(5000);
    act(() => { vi.advanceTimersByTime(500); });
    expect(commit).not.toHaveBeenCalled();
    hook.rerender({ committed: null });
    expect(hook.result.current.shown).toBeNull();
  });

  it("自己写进网址的值落地后，显示不会跳动", () => {
    const { hook } = setup(null);

    act(() => {
      hook.result.current.set(1000);
      vi.advanceTimersByTime(400);
    });
    hook.rerender({ committed: 1000 });

    expect(hook.result.current.shown).toBe(1000);
  });
});

describe("useThrottled", () => {
  it("变化很快时按固定节奏跟，并保证最后一个值不丢", () => {
    const hook = renderHook(({ value }) => useThrottled(value, 100), { initialProps: { value: 0 } });

    hook.rerender({ value: 1 });
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(hook.result.current).toBe(1); // 第一次变化立即跟上

    hook.rerender({ value: 2 });
    hook.rerender({ value: 3 });
    act(() => {
      vi.advanceTimersByTime(50);
    });
    expect(hook.result.current).toBe(1); // 间隔还没到

    act(() => {
      vi.advanceTimersByTime(60);
    });
    expect(hook.result.current).toBe(3);
  });
});
