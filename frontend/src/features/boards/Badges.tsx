import type { Label, Movement } from "@/lib/board";
import { describeMovement } from "@/lib/board";
import { formatClock } from "@/lib/format";

import styles from "./Badges.module.css";

/** 名次：等宽的两位数，像仪器上的读数；前三名是墨色，其余是浅灰。 */
export function RankBadge({ rank, top }: { rank: number; top: boolean }) {
  return (
    <span className={`${styles.rank ?? ""} tnum`} data-top={top}>
      {String(rank).padStart(2, "0")}
    </span>
  );
}

/** 快讯没有名次，用发布时间占名次的位置。 */
export function TimeBadge({ time }: { time: number }) {
  return (
    <time className={`${styles.rank ?? ""} ${styles.time ?? ""} tnum`} dateTime={new Date(time).toISOString()}>
      {formatClock(time)}
    </time>
  );
}

/** 平台自己打的标记，跟在标题后面。 */
export function LabelBadge({ label }: { label: Label }) {
  return (
    <span className={styles.label} data-tone={label.tone}>
      {label.text}
    </span>
  );
}

/** 相对上一份快照的位次变化。没有可比的，或位次没变，就什么都不画。 */
export function MovePill({ movement }: { movement: Movement | null }) {
  if (movement === null || movement.kind === "same") return null;
  return (
    <span className={`${styles.pill ?? ""} tnum`} data-kind={movement.kind} title={describeMovement(movement)}>
      {movement.kind === "new" && "新上榜"}
      {movement.kind === "up" && `▲ ${String(movement.by)}`}
      {movement.kind === "down" && `▼ ${String(movement.by)}`}
    </span>
  );
}

export { styles as badgeStyles };
