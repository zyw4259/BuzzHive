import type { CSSProperties } from "react";

import styles from "./Skeleton.module.css";

/** 内容还没到时占住位置的灰条。宽度用 CSS 长度或百分比。 */
export function Skeleton({ width = "100%", height = 12 }: { width?: string; height?: number }) {
  return (
    <span
      className={styles.skeleton}
      style={{ "--w": width, "--h": `${height}px` } as CSSProperties}
      aria-hidden="true"
    />
  );
}
