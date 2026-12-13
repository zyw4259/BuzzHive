import type { CSSProperties } from "react";

import { platformOf } from "@/lib/platforms";

import styles from "./PlatformIcon.module.css";

interface PlatformIconProps {
  source: string;
  /** 不认识这个平台时，用名字的第一个字 */
  name: string;
  size?: number;
  /** 抓取停滞时褪成灰色 */
  muted?: boolean;
}

/** 平台图标。纯装饰：旁边总有平台的名字，所以读屏软件跳过它。 */
export function PlatformIcon({ source, name, size = 22, muted = false }: PlatformIconProps) {
  const platform = platformOf(source, name);
  if (platform.icon === undefined) {
    const mark = name.slice(0, 1);
    return (
      <i
        className={styles.icon}
        data-kind="letter"
        data-latin={/^[A-Za-z]$/.test(mark)}
        data-muted={muted}
        style={{ "--s": `${size}px` } as CSSProperties}
        aria-hidden="true"
      >
        {mark}
      </i>
    );
  }
  return (
    <i
      className={styles.icon}
      data-kind={platform.plate === undefined ? "fill" : "plate"}
      data-muted={muted}
      style={{ "--s": `${size}px`, "--plate": platform.plate } as CSSProperties}
      aria-hidden="true"
    >
      <img src={platform.icon} alt="" decoding="async" draggable={false} />
    </i>
  );
}

/** 几个平台的图标排成一排，表示一件事同时出现在这些平台上。 */
export function PlatformStack({ platforms }: { platforms: readonly { source: string; name: string }[] }) {
  return (
    <span className={styles.stack}>
      {platforms.map((platform) => (
        <PlatformIcon key={platform.source} source={platform.source} name={platform.name} size={18} />
      ))}
    </span>
  );
}
