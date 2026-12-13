import { type CSSProperties, useId } from "react";

import styles from "./Segmented.module.css";

interface SegmentedProps<T extends string> {
  /** 读屏软件读出的名称，说明这组选项在选什么 */
  label: string;
  options: readonly { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  size?: "xs" | "sm" | "md";
  /** track：浅灰底槽里一块白色滑块；plain：没有底槽，选中的那项是一块浅灰的底 */
  variant?: "track" | "plain";
}

/**
 * 分段控件：几个互斥的选项排成一行，选中的那个下面有一块会滑动的底。
 *
 * 语义上就是一组单选按钮，所以方向键切换、读屏朗读都是浏览器自带的行为。
 * 各段等宽，滑块的位置只靠 CSS 变量计算，不需要测量元素。
 */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  size = "md",
  variant = "track",
}: SegmentedProps<T>) {
  const name = useId();
  const index = Math.max(
    0,
    options.findIndex((option) => option.value === value),
  );

  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={`${styles.segmented ?? ""} ${styles[size] ?? ""} ${styles[variant] ?? ""}`}
      style={{ "--count": options.length, "--index": index } as CSSProperties}
    >
      <span className={styles.thumb} aria-hidden="true" />
      {options.map((option) => (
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
          <span className={styles.text}>{option.label}</span>
        </label>
      ))}
    </div>
  );
}
