import type { ReactNode } from "react";

import styles from "./Kbd.module.css";

/** 键帽：提示某个操作对应的按键。 */
export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className={styles.kbd}>{children}</kbd>;
}
