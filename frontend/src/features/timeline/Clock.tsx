import { formatClock, formatDate, formatSpan } from "@/lib/format";

import styles from "./Clock.module.css";

interface ClockProps {
  /** 正在看的时刻；null 表示「现在」 */
  moment: number | null;
  now: number;
}

/** 页面的主角：正在看的是哪个时刻。实时状态下它就是一只走动的钟。 */
export function Clock({ moment, now }: ClockProps) {
  const live = moment === null;
  const time = moment ?? now;

  return (
    <div className={styles.clock}>
      <time className={`${styles.time ?? ""} tnum`} dateTime={new Date(time).toISOString()}>
        {formatClock(time)}
      </time>
      <div className={styles.when}>
        <p className={styles.state}>
          {live && <span className={styles.pulse} aria-hidden="true" />}
          {live ? "现在" : "回看"}
        </p>
        <p className={styles.date}>
          <span>{formatDate(time)}</span>
          {!live && <span className={styles.ago}>{formatSpan(now - time)}前</span>}
        </p>
      </div>
    </div>
  );
}
