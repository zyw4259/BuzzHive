import {
  type CSSProperties,
  lazy,
  Suspense,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import type { EditionKind } from "@/api/client";
import {
  type ScopeChoice,
  scopeKey,
  stageLabel,
  stepFraction,
} from "@/lib/report";
import { Icon } from "@/ui/Icon";

import { useReportJobs } from "./jobs";
import styles from "./ReportButton.module.css";

const ReportPanel = lazy(async () => ({ default: (await import("./ReportPanel")).ReportPanel }));

interface ReportButtonProps {
  /** 正在看的是哪张榜：某个领域、某个平台，都没有就是全网 */
  scope: ScopeChoice;
  /** 解读单个平台时，平台的名字 */
  sourceName?: string | undefined;
  /** 正在看的时刻；null 表示现在。面板默认解读这个时刻所在的一天或一周 */
  moment: number | null;
  initialKind?: EditionKind;
  /** 地方紧的时候（手机上的工具栏）只留图标，文字仍然读得到 */
  compact?: boolean;
}

/**
 * 「解读」：榜单工具栏上的一个按钮，点开是一张小面板，在那里生成这张榜的日报或周报（PDF）。
 *
 * 模型只在读者点了「生成报告」之后才被调用。没点开面板之前，这个按钮不发任何请求。
 * 生成要一两分钟：其间按钮自己就是进度表，写好了亮一盏灯。
 */
export function ReportButton({
  scope,
  sourceName,
  moment,
  initialKind = "daily",
  compact = false,
}: ReportButtonProps) {
  const [open, setOpen] = useState(false);
  // 面板第一次打开之后才渲染，之后留着（关上时要播完收起的动画）
  const [mounted, setMounted] = useState(false);
  // 面板默认和按钮右对齐；那样会伸出屏幕左边时，往右挪这么多像素
  const [shift, setShift] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const id = useId();
  const key = scopeKey(scope);
  const { jobs, watch } = useReportJobs();

  const working = jobs.find(
    (job) =>
      job.scope === key &&
      (job.status === "queued" || job.status === "running"),
  );
  const unseen = jobs.find(
    (job) =>
      job.scope === key &&
      !job.seen &&
      job.status !== "queued" &&
      job.status !== "running",
  );

  useEffect(() => {
    watch(key, open);
    return () => {
      watch(key, false);
    };
  }, [key, open, watch]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target))
        setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // 按钮不一定在工具栏的右头（榜单页的按钮排在一行动作的最左边）：
  // 右对齐放不下时把面板往右挪，挪到左右都留出一点边
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const button = trigger.current;
      const panel = pop.current;
      if (!button || !panel) return;
      const edge = 12;
      const width = panel.offsetWidth;
      const wanted = button.getBoundingClientRect().right - width;
      const room = document.documentElement.clientWidth - width - edge;
      setShift(
        Math.round(
          Math.min(Math.max(wanted, edge), Math.max(edge, room)) - wanted,
        ),
      );
    };
    place();
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("resize", place);
    };
  }, [open]);

  // 面板从按钮往下展开，按钮靠近屏幕底部时会有一截落在屏幕外面：
  // 打开时、以及内容到了面板变高时，把页面滚动刚好够的一点，让整张面板都看得见
  useEffect(() => {
    const element = pop.current;
    if (!open || !element || typeof ResizeObserver === "undefined") return;
    const reveal = () => {
      element.scrollIntoView({ block: "nearest", behavior: "smooth" });
    };
    const observer = new ResizeObserver(reveal);
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [open]);

  return (
    <div className={styles.report} ref={root}>
      <button
        ref={trigger}
        type="button"
        className={styles.trigger}
        data-compact={compact}
        data-state={working ? "working" : unseen ? unseen.status : "idle"}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setMounted(true);
          setOpen((value) => !value);
        }}
      >
        {working ? (
          <>
            <Ring fraction={stepFraction(working.progress)} />
            <span>{stageLabel(working.progress)}</span>
          </>
        ) : unseen?.status === "published" ? (
          <>
            <i className={styles.lamp} aria-hidden="true" />
            <span>报告好了</span>
          </>
        ) : (
          <>
            <Icon name="spark" />
            <span>解读</span>
          </>
        )}
      </button>
      <div
        ref={pop}
        className={styles.pop}
        id={id}
        role="dialog"
        aria-label="解读报告"
        data-open={open}
        inert={!open}
        style={{ "--shift": `${shift}px` } as CSSProperties}
      >
        {mounted && (
          <Suspense fallback={<span role="status">正在加载解读…</span>}>
            <ReportPanel
              key={`${key}:${initialKind}`}
              scope={scope}
              sourceName={sourceName}
              moment={moment}
              initialKind={initialKind}
              open={open}
              onClose={() => {
                setOpen(false);
                trigger.current?.focus();
              }}
            />
          </Suspense>
        )}
      </div>
    </div>
  );
}

/** 按钮上的小圆环：做到哪儿了。 */
function Ring({ fraction }: { fraction: number }) {
  const length = 2 * Math.PI * 6;
  return (
    <svg
      className={styles.ring}
      width={16}
      height={16}
      viewBox="0 0 16 16"
      aria-hidden="true"
    >
      <circle cx={8} cy={8} r={6} />
      <circle
        cx={8}
        cy={8}
        r={6}
        style={
          {
            "--length": length,
            "--rest": length * (1 - Math.max(0.06, fraction)),
          } as CSSProperties
        }
      />
    </svg>
  );
}
