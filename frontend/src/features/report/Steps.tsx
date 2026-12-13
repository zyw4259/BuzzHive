import type { EditionProgress } from "@/api/client";
import { STEPS, stepReading, stepStates } from "@/lib/report";
import { Icon } from "@/ui/Icon";

import styles from "./Steps.module.css";

/**
 * 流水线的六步：取材、聚合、选稿、撰写、校对、排版，竖着排成一列。
 * 做完的一步是墨色的勾，正在做的那一步亮着蜜色的灯，右边是它的读数。
 */
export function Steps({ progress }: { progress: EditionProgress | null }) {
  const states = stepStates(progress);
  return (
    <ol className={styles.steps} aria-label="生成进度">
      {STEPS.map((step) => {
        const state = states[step.key];
        return (
          <li
            key={step.key}
            className={styles.step}
            data-state={state}
            aria-current={state === "active" ? "step" : undefined}
          >
            <span className={styles.mark} aria-hidden="true">
              {state === "done" ? <Icon name="check" size={11} /> : <i />}
            </span>
            <span className={styles.name}>{step.label}</span>
            <span className={`${styles.reading ?? ""} tnum`}>
              {stepReading(step.key, progress) ??
                (state === "active" ? "进行中" : "")}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
