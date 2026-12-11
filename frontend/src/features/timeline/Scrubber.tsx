import {
  type CSSProperties,
  type KeyboardEvent,
  memo,
  type PointerEvent,
  useMemo,
  useRef,
  useState,
} from "react";

import { formatClock, formatFull, formatMoment } from "@/lib/format";
import {
  fractionToStop,
  lastStop,
  stopToFraction,
  stopToTime,
  ticks,
  type Timeline,
  timeToStop,
} from "@/lib/time";

import styles from "./Scrubber.module.css";

interface ScrubberProps {
  timeline: Timeline;
  /** 选中的时刻；null 表示「现在」 */
  value: number | null;
  onChange: (time: number | null) => void;
  /** 读屏软件读出的名称 */
  label: string;
  /** 让指针旁的时间标签一直显示（页面滚动后大号时间看不到时用） */
  pinned?: boolean;
}

/** 时间标签放在指针的哪一侧：总是朝着更宽敞的那一半，这样无论屏幕多窄都不会伸出去。 */
const sideOf = (fraction: number) => (fraction > 0.5 ? "left" : "right");

/**
 * 时间线：一排柱子表示各个时段新上榜了多少条，一根指针表示正在看哪个时刻。
 *
 * 鼠标：点哪里跳到哪里，按住可以拖。悬停时显示那个位置对应的时间。
 * 键盘：← → 一格，Shift 加方向键六格，PageUp / PageDown 十二分之一，Home 最早，End 回到现在。
 * 触屏：横向拖动调时间，纵向照常滚动页面。
 */
export function Scrubber({ timeline, value, onChange, label, pinned = false }: ScrubberProps) {
  const track = useRef<HTMLDivElement>(null);
  const ghost = useRef<HTMLDivElement>(null);
  const ghostLabel = useRef<HTMLSpanElement>(null);
  const [dragging, setDragging] = useState(false);

  const last = lastStop(timeline);
  const stop = timeToStop(timeline, value);
  const fraction = stopToFraction(timeline, stop);
  const axis = useMemo(() => ticks(timeline), [timeline]);

  const stopAt = (clientX: number): number => {
    const box = track.current?.getBoundingClientRect();
    if (!box || box.width === 0) return stop;
    return fractionToStop(timeline, (clientX - box.left) / box.width);
  };

  const moveTo = (next: number) => {
    const clamped = Math.min(Math.max(next, 0), last);
    if (clamped !== stop) onChange(stopToTime(timeline, clamped));
  };

  // ------------------------------------------------------------ 指针

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    setDragging(true);
    hidePreview();
    moveTo(stopAt(event.clientX));
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (dragging) {
      moveTo(stopAt(event.clientX));
    } else if (event.pointerType === "mouse") {
      showPreview(stopAt(event.clientX));
    }
  };

  const endDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  // 悬停预览不经过 React 状态：鼠标每动一下都触发，直接改样式更省。
  const showPreview = (at: number) => {
    if (!ghost.current || !ghostLabel.current) return;
    const time = stopToTime(timeline, at);
    const position = stopToFraction(timeline, at);
    ghost.current.style.setProperty("--x", String(position));
    ghost.current.dataset.side = sideOf(position);
    ghost.current.dataset.visible = String(at !== stop);
    ghostLabel.current.textContent = time === null ? "现在" : formatMoment(time, timeline.until);
  };

  const hidePreview = () => {
    if (ghost.current) ghost.current.dataset.visible = "false";
  };

  // ------------------------------------------------------------ 键盘

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const small = event.shiftKey ? 6 : 1;
    const large = Math.max(1, Math.round(last / 12));
    const next: Record<string, number> = {
      ArrowLeft: stop - small,
      ArrowDown: stop - small,
      ArrowRight: stop + small,
      ArrowUp: stop + small,
      PageDown: stop - large,
      PageUp: stop + large,
      Home: 0,
      End: last,
    };
    const target = next[event.key];
    if (target === undefined) return;
    event.preventDefault();
    moveTo(target);
  };

  return (
    <div className={styles.scrubber}>
      <div
        ref={track}
        className={styles.track}
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={stop}
        aria-valuetext={value === null ? "现在" : formatFull(value)}
        data-dragging={dragging}
        data-pinned={pinned}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onPointerLeave={hidePreview}
        onKeyDown={onKeyDown}
        style={{ "--x": fraction } as CSSProperties}
      >
        <Bars timeline={timeline} />
        <div
          ref={ghost}
          className={styles.ghost}
          data-visible="false"
          data-side="left"
          aria-hidden="true"
        >
          <span ref={ghostLabel} className={styles.tag} />
        </div>
        <div className={styles.playhead} data-side={sideOf(fraction)}>
          <span className={styles.knob} />
          <span className={`${styles.tag ?? ""} tnum`}>
            {value === null ? "现在" : formatMoment(value, timeline.until)}
          </span>
        </div>
      </div>

      <div className={`${styles.axis ?? ""} tnum`} aria-hidden="true">
        {axis
          .filter((tick) => tick.fraction < 0.93)
          .map((tick) => (
            <span
              key={tick.label + String(tick.fraction)}
              className={styles.tick}
              data-edge={tick.fraction < 0.03 ? "start" : undefined}
              style={{ "--x": tick.fraction } as CSSProperties}
            >
              {tick.label}
            </span>
          ))}
        <span className={styles.tick} data-edge="end" style={{ "--x": 1 } as CSSProperties}>
          {formatClock(timeline.until)}
        </span>
      </div>
    </div>
  );
}

/**
 * 柱子画两层，形状完全一样：下层是浅色（指针右边，还没「发生」的部分），
 * 上层是深色并被裁到指针位置。拖动时只需要改一个 CSS 变量，柱子本身不重画。
 */
const Bars = memo(function Bars({ timeline }: { timeline: Timeline }) {
  const columns = useMemo(() => {
    const scale = Math.log1p(timeline.peak);
    return timeline.buckets.map((bucket, index) => {
      // 对数刻度：第一次抓取会一口气新增几百条，线性刻度下其余时段会被压成一条线
      const height =
        bucket.newItems > 0
          ? 0.16 + 0.84 * (Math.log1p(bucket.newItems) / scale)
          : bucket.feeds > 0
            ? 0.07
            : 0;
      return <i key={index} style={{ "--h": height } as CSSProperties} />;
    });
  }, [timeline]);

  return (
    <div className={styles.bars} aria-hidden="true">
      <div className={styles.layer}>{columns}</div>
      <div className={styles.layer} data-past="true">
        {columns}
      </div>
    </div>
  );
});
