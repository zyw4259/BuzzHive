import { describeMovement, type Movement } from "@/lib/board";

import styles from "./MovementMark.module.css";

interface MovementMarkProps {
  movement: Movement | null;
  /** compact 只画一个小记号；full 还写出变化了几位 */
  variant?: "compact" | "full";
}

/** 位次变化的记号：新上榜是蜜色圆点，上升是琥珀色的上三角，下降是灰色的下三角。 */
export function MovementMark({ movement, variant = "compact" }: MovementMarkProps) {
  // 没有可比的上一份，或位次没变：留一个空位保持对齐，不画任何记号
  if (movement === null || movement.kind === "same") {
    return <span className={styles.mark} data-variant={variant} />;
  }

  return (
    <span className={styles.mark} data-kind={movement.kind} data-variant={variant}>
      {movement.kind === "new" && <span className={styles.dot} aria-hidden="true" />}
      {movement.kind !== "new" && (
        <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true">
          <path d="M4 1.2 7.2 6.6H.8z" fill="currentColor" />
        </svg>
      )}
      {variant === "full" && (
        <span className={`${styles.text ?? ""} tnum`} aria-hidden="true">
          {movement.kind === "new" && "新"}
          {movement.kind !== "new" && movement.by}
        </span>
      )}
      <span className="visually-hidden">{describeMovement(movement)}</span>
    </span>
  );
}
