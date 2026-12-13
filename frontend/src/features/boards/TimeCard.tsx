import { formatClock, formatDay, formatFull, formatSpanShort, formatWeekday } from "@/lib/format";
import { RANGE_KEYS, RANGES, type RangeKey, type Timeline } from "@/lib/time";
import { Scrubber } from "@/features/timeline/Scrubber";
import { Segmented } from "@/ui/Segmented";
import { Skeleton } from "@/ui/Skeleton";

import { DotClock } from "./DotClock";
import styles from "./TimeCard.module.css";

const RANGE_OPTIONS = [
  { value: "live", label: "实时" } as const,
  ...RANGE_KEYS.map((key) => ({ value: key, label: RANGES[key].label })),
];

interface TimeCardProps {
  /** 正在看的时刻；null 表示「现在」 */
  moment: number | null;
  now: number;
  onChange: (time: number | null) => void;
  /** 还没取到时为 undefined */
  timeline: Timeline | undefined;
  /** 是否还在取。取失败了就留一块空白，不再显示加载中的样子 */
  loading: boolean;
  range: RangeKey | undefined;
  onRange: (range: RangeKey | undefined) => void;
}

/**
 * 时光机，整页最像仪器的地方：一块凹进去的读数窗，数字由蜂窝格点亮；下面是时间线和刻度尺。
 * 实时状态下指示灯在闪，钟在走；在时间线上拖到哪里，整页就回到那个时刻，读数变成琥珀色。
 * 柱子是各时段新上榜了多少条，看得出什么时候热闹。
 */
export function TimeCard({ moment, now, onChange, timeline, loading, range, onRange }: TimeCardProps) {
  const live = moment === null;
  const time = moment ?? now;

  return (
    <aside className={`card ${styles.card ?? ""}`} aria-label="时光机" data-live={live}>
      <div className={styles.top}>
        <p className={styles.state}>
          <span className={styles.lamp} aria-hidden="true" />
          {live ? "热榜" : "回看"}
        </p>
        {live ? (
          <Segmented size="xs" label="热榜时间范围" options={RANGE_OPTIONS} value={range ?? "live"}
            onChange={(value) => { onRange(value === "live" ? undefined : value); }} />
        ) : (
          <button
            type="button"
            className={styles.live}
            onClick={() => {
              onChange(null);
            }}
          >
            回到现在
          </button>
        )}
      </div>

      <div className={styles.display}>
        <time className="visually-hidden" dateTime={new Date(time).toISOString()}>
          {formatFull(time)}
        </time>
        <div className={styles.digits}>
          <DotClock text={formatClock(time)} past={!live} />
        </div>
        <p className={styles.when} aria-hidden="true">
          <b>{formatDay(time)}</b>
          <span>{live ? formatWeekday(time) : `${formatSpanShort(now - time)}前`}</span>
        </p>
      </div>

      {timeline ? (
        <Scrubber timeline={timeline} value={moment} onChange={onChange} label="回看的时刻" compact />
      ) : (
        <div className={styles.placeholder}>{loading && <Skeleton height={40} />}</div>
      )}
    </aside>
  );
}
