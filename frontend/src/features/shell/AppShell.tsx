import { Outlet } from "@tanstack/react-router";
import { lazy, Suspense, useState } from "react";

import { ReportJobsProvider } from "@/features/report/jobs";
import { isTyping, useHotkey } from "@/lib/hooks";
import { Logo } from "@/ui/Icon";
import { ToastProvider } from "@/ui/Toast";

import styles from "./AppShell.module.css";
import { TopBar } from "./TopBar";

const CommandPalette = lazy(async () => ({
  default: (await import("@/features/search/CommandPalette")).CommandPalette,
}));

/**
 * 所有页面共用的外壳：顶栏、页面内容、搜索面板、轻提示。
 * 正在生成的解读报告也记在这一层：换一张榜、换一页接着看，进度不会断。
 */
export function AppShell() {
  const [searching, setSearching] = useState(false);

  // ⌘K / Ctrl+K 在任何地方都能打开搜索；单按一个 / 也可以，但打字时不抢
  useHotkey(
    (event) =>
      ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") ||
      (event.key === "/" &&
        !isTyping(event) &&
        !event.metaKey &&
        !event.ctrlKey),
    () => {
      setSearching(true);
    },
  );

  return (
    <ToastProvider>
      <ReportJobsProvider>
        <a href="#main" className={styles.skip}>
          跳到正文
        </a>
        <TopBar
          onSearch={() => {
            setSearching(true);
          }}
        />
        <main id="main" className={styles.main}>
          <Outlet />
        </main>
        <footer className="page">
          <div className={styles.foot}>
            <span className={styles.brand}>
              <Logo size={18} />
              BuzzHive
            </span>
            <span>
              数据来自各平台的公开榜单，各按自己的节奏定时抓取。同一件事的合并与热度都按规则计算；榜单上的「解读」只在你点了之后才调用大模型，写成一份标出依据的
              PDF 报告。
            </span>
          </div>
        </footer>
        {searching && (
          <Suspense fallback={null}>
            <CommandPalette onClose={() => { setSearching(false); }} />
          </Suspense>
        )}
      </ReportJobsProvider>
    </ToastProvider>
  );
}
