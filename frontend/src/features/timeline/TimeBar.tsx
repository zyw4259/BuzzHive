import { type ReactNode, useEffect, useRef, useState } from "react";

import { RANGE_KEYS, RANGES, type RangeKey, type Timeline } from "@/lib/time";
import { Button } from "@/ui/Button";
import { Segmented } from "@/ui/Segmented";
import { Skeleton } from "@/ui/Skeleton";

import { Scrubber } from "./Scrubber";
import styles from "./TimeBar.module.css";

const RANGE_OPTIONS = RANGE_KEYS.map((key) => ({ value: key, label: RANGES[key].label }));

interface TimeControlsProps {
  /** 是否正在回看（不是「现在」） */
  scrubbed: boolean;
  onLive: () => void;
  range: RangeKey;
  onRange: (range: RangeKey) => void;
  /** 放在最前面的其他控件 */
  children?: ReactNode;
}

/** 时间线旁边的一排控件：回到现在、时间跨度。 */
export function TimeControls({ scrubbed, onLive, range, onRange, children }: TimeControlsProps) {
  return (
    <div className={styles.controls}>
      {children}
      {scrubbed && (
        <Button variant="solid" icon="now" onClick={onLive} className={styles.live}>
          回到现在
        </Button>
      )}
      <Segmented label="时间线的跨度" options={RANGE_OPTIONS} value={range} onChange={onRange} />
    </div>
  );
}

interface StickyScrubberProps {
  /** 还没取到时为 undefined */
  timeline: Timeline | undefined;
  /** 是否还在取。取失败了就留一块空白，不再显示加载中的样子 */
  loading: boolean;
  value: number | null;
  onChange: (time: number | null) => void;
  label: string;
}

/**
 * 时间线所在的横条。页面向下滚动后它会吸在窗口顶部，
 * 这样看到下面的榜单时仍然可以拖动时间。
 */
export function StickyScrubber({ timeline, loading, value, onChange, label }: StickyScrubberProps) {
  const sentinel = useRef<HTMLDivElement>(null);
  const [stuck, setStuck] = useState(false);

  useEffect(() => {
    const marker = sentinel.current;
    if (!marker || typeof IntersectionObserver === "undefined") return;
    // 哨兵紧贴在横条上方：它滚出窗口顶部，就说明横条已经吸顶
    const observer = new IntersectionObserver(([entry]) => {
      if (entry) setStuck(!entry.isIntersecting && entry.boundingClientRect.top < 0);
    });
    observer.observe(marker);
    return () => {
      observer.disconnect();
    };
  }, []);

  return (
    <>
      <div ref={sentinel} aria-hidden="true" />
      <div className={styles.sticky} data-stuck={stuck}>
        <div className="page">
          {timeline ? (
            <Scrubber
              timeline={timeline}
              value={value}
              onChange={onChange}
              label={label}
              pinned={stuck}
            />
          ) : (
            <div className={styles.placeholder}>{loading && <Skeleton height={48} />}</div>
          )}
        </div>
      </div>
    </>
  );
}
