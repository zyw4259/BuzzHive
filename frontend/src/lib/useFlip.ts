import { type RefObject, useLayoutEffect, useRef } from "react";

const MOVE = { duration: 460, easing: "cubic-bezier(0.22, 1, 0.36, 1)" };
const ENTER = { duration: 320, easing: "ease-out" };

/** 元素此刻因动画而偏离布局位置多少像素。 */
function offsetInFlight(element: HTMLElement): number {
  const transform = getComputedStyle(element).transform;
  return transform && transform !== "none" ? new DOMMatrixReadOnly(transform).m42 : 0;
}

/**
 * 列表重新排序时，让每一行从旧位置滑到新位置，而不是瞬间跳过去。
 *
 * 做法是 FLIP：记下每一行上一次的位置（First），等 React 把新顺序写进 DOM（Last），
 * 算出两者的差，先用 transform 把行放回旧位置（Invert），再让它过渡回零（Play）。
 * 只动 transform，不触发重新布局。
 *
 * 用法：把返回的 ref 交给列表容器，给每个直接子元素加 data-flip-key。
 * signature 变化时才会检查位置，一般传「按顺序拼起来的 key」。
 */
export function useFlip<T extends HTMLElement>(signature: string): RefObject<T | null> {
  const container = useRef<T>(null);
  const known = useRef(new Map<string, number>());

  useLayoutEffect(() => {
    const root = container.current;
    if (!root) return;

    const rows: { element: HTMLElement; key: string; top: number }[] = [];
    for (const child of root.children) {
      if (child instanceof HTMLElement && child.dataset.flipKey) {
        rows.push({ element: child, key: child.dataset.flipKey, top: child.offsetTop });
      }
    }

    const previous = known.current;
    known.current = new Map(rows.map((row) => [row.key, row.top]));

    const still =
      previous.size === 0 || // 第一次出现内容：直接显示，不做动画
      typeof root.animate !== "function" ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still) return;

    // 先读完所有位置再开始写，避免读写交替造成的反复布局
    const moves = rows.map((row) => {
      const before = previous.get(row.key);
      // 上一段动画还没播完时，行的实际位置是「旧布局位置 + 当前偏移」
      return before === undefined ? null : before + offsetInFlight(row.element) - row.top;
    });

    rows.forEach((row, index) => {
      const delta = moves[index];
      if (delta === null || delta === undefined) {
        row.element.animate([{ opacity: 0 }, { opacity: 1 }], ENTER);
        return;
      }
      if (Math.abs(delta) < 0.5) return;
      for (const running of row.element.getAnimations()) {
        if (running.id === "flip") running.cancel();
      }
      const animation = row.element.animate(
        [{ transform: `translateY(${delta}px)` }, { transform: "translateY(0)" }],
        MOVE,
      );
      animation.id = "flip";
    });
  }, [signature]);

  return container;
}
