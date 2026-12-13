import { type CSSProperties, useId } from "react";

import type { Category } from "@/lib/board";

import styles from "./CategoryTabs.module.css";

export type CategoryChoice = Category | "all";

const OPTIONS: readonly { value: CategoryChoice; label: string }[] = [
  { value: "all", label: "全网" },
  { value: "general", label: "综合" },
  { value: "tech", label: "技术" },
  { value: "finance", label: "金融" },
];

export const TITLES: Record<CategoryChoice, string> = {
  all: "全网热榜",
  general: "综合热榜",
  tech: "技术热榜",
  finance: "金融热榜",
};

interface CategoryTabsProps {
  value: CategoryChoice;
  /** 各领域此刻有多少件事；还没取到时不显示 */
  counts: Partial<Record<string, number>> | undefined;
  onChange: (value: CategoryChoice) => void;
}

/**
 * 领域切换：一条白色的选择条，选中的那一档是墨色，上面亮一盏指示灯。
 * 每段写着这个领域此刻有多少件事。方向键切换、读屏朗读都是单选组自带的行为。
 */
export function CategoryTabs({ value, counts, onChange }: CategoryTabsProps) {
  const name = useId();
  const index = Math.max(
    0,
    OPTIONS.findIndex((option) => option.value === value),
  );

  return (
    <div
      role="radiogroup"
      aria-label="领域"
      className={styles.tabs}
      style={{ "--count": OPTIONS.length, "--index": index } as CSSProperties}
    >
      <span className={styles.thumb} aria-hidden="true" />
      {OPTIONS.map((option) => {
        const count = counts?.[option.value];
        return (
          <label key={option.value} className={styles.option}>
            <input
              type="radio"
              className="visually-hidden"
              name={name}
              value={option.value}
              checked={option.value === value}
              onChange={() => {
                onChange(option.value);
              }}
            />
            <span className={styles.face}>
              <span className={styles.lamp} aria-hidden="true" />
              {option.label}
              <span className={`${styles.count ?? ""} tnum`} data-ready={count !== undefined}>
                {count ?? 0}
              </span>
            </span>
          </label>
        );
      })}
    </div>
  );
}
