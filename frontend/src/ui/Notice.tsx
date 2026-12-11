import type { ReactNode } from "react";

import styles from "./Notice.module.css";

interface NoticeProps {
  title: string;
  /** 说明发生了什么，以及接下来可以怎么做 */
  children?: ReactNode;
  action?: ReactNode;
  tone?: "plain" | "danger";
}

/** 整块区域没有内容可显示时的说明：没数据、出错、没找到。 */
export function Notice({ title, children, action, tone = "plain" }: NoticeProps) {
  return (
    <div className={styles.notice} data-tone={tone} role={tone === "danger" ? "alert" : undefined}>
      <p className={styles.title}>{title}</p>
      {children && <div className={styles.body}>{children}</div>}
      {action && <div className={styles.action}>{action}</div>}
    </div>
  );
}
