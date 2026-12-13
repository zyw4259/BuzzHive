import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
} from "react";

import styles from "./Toast.module.css";

type Tone = "plain" | "danger";

/** 提示上的一个动作：一个在新标签页打开的链接，比如「打开报告」。 */
export interface ToastAction {
  label: string;
  href: string;
}

interface ToastItem {
  id: number;
  message: string;
  tone: Tone;
  action: ToastAction | undefined;
}

type Notify = (message: string, tone?: Tone, action?: ToastAction) => void;

const ToastContext = createContext<Notify | null>(null);

const LIFETIME_MS = 4200;
/** 带动作的提示多留一会儿，来得及点 */
const ACTION_LIFETIME_MS = 12_000;

/** 轻提示：告诉用户刚才的操作结果，几秒后自己消失，不打断操作。 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const notify = useCallback<Notify>(
    (message, tone = "plain", action) => {
      const id = nextId.current++;
      setItems((current) => [
        ...current.slice(-2),
        { id, message, tone, action },
      ]);
      window.setTimeout(
        () => {
          dismiss(id);
        },
        action ? ACTION_LIFETIME_MS : LIFETIME_MS,
      );
    },
    [dismiss],
  );

  const value = useMemo(() => notify, [notify]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className={styles.region} role="status" aria-live="polite">
        {items.map((item) => (
          <div key={item.id} className={styles.toast} data-tone={item.tone}>
            {item.message}
            {item.action && (
              <a
                className={styles.action}
                href={item.action.href}
                target="_blank"
                rel="noreferrer"
                onClick={() => {
                  dismiss(item.id);
                }}
              >
                {item.action.label}
              </a>
            )}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): Notify {
  const notify = useContext(ToastContext);
  if (!notify) throw new Error("useToast 要在 ToastProvider 里面用");
  return notify;
}
