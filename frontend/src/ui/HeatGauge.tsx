import type { CSSProperties } from "react";

import styles from "./HeatGauge.module.css";

interface HeatGaugeProps {
  /** 读数，写在刻度尺上面 */
  value: string | number;
  /** 0 到 1：蜜色填到刻度尺的哪里 */
  ratio: number;
  /** 悬停时显示的说明 */
  title?: string;
  /** 读屏软件读出的话；默认是「热度」加读数 */
  label?: string;
}

/** 热度表：上面是读数，下面一把带刻度的小尺，蜜色填到读数的位置，末端一根指针。 */
export function HeatGauge({ value, ratio, title, label }: HeatGaugeProps) {
  const clamped = Math.min(Math.max(ratio, 0), 1);
  return (
    <span className={styles.gauge} title={title} role="img" aria-label={label ?? `热度 ${String(value)}`}>
      <b className="tnum" aria-hidden="true">
        {value}
      </b>
      <span className={styles.scale} aria-hidden="true">
        <i className={styles.ticks} />
        <i className={styles.track} />
        <i className={styles.fill} style={{ "--v": clamped } as CSSProperties} />
      </span>
    </span>
  );
}
