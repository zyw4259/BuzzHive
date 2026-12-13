import type {
  AnchorHTMLAttributes,
  ButtonHTMLAttributes,
  ReactNode,
} from "react";

import styles from "./Button.module.css";
import { Icon, type IconName } from "./Icon";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** solid 用于页面上最主要的那个动作；soft 是常规按钮；ghost 用在成排出现的次要动作上 */
  variant?: "solid" | "soft" | "ghost";
  size?: "sm" | "md";
  icon?: IconName;
  /** 进行中：显示转圈并暂时不可点 */
  busy?: boolean;
  children?: ReactNode;
}

export function Button({
  variant = "soft",
  size = "md",
  icon,
  busy = false,
  disabled,
  children,
  className,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      className={[styles.button, styles[variant], styles[size], className]
        .filter(Boolean)
        .join(" ")}
      disabled={disabled ?? busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? (
        <span className={styles.spinner} aria-hidden="true" />
      ) : (
        icon && <Icon name={icon} />
      )}
      {children}
    </button>
  );
}

interface LinkButtonProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  href: string;
  variant?: "solid" | "soft" | "ghost";
  size?: "sm" | "md";
  icon?: IconName;
  children?: ReactNode;
}

/** 长得和按钮一样的链接：去别处（打开、下载一个文件）用它，这样右键、中键、拖拽都是链接该有的行为。 */
export function LinkButton({
  variant = "soft",
  size = "md",
  icon,
  children,
  className,
  ...rest
}: LinkButtonProps) {
  return (
    <a
      className={[styles.button, styles[variant], styles[size], className]
        .filter(Boolean)
        .join(" ")}
      {...rest}
    >
      {icon && <Icon name={icon} />}
      {children}
    </a>
  );
}
