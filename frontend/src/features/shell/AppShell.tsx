import { Outlet } from "@tanstack/react-router";
import { useState } from "react";

import { CommandPalette } from "@/features/search/CommandPalette";
import { isTyping, useHotkey } from "@/lib/hooks";
import { ToastProvider } from "@/ui/Toast";

import styles from "./AppShell.module.css";
import { TopBar } from "./TopBar";

/** 所有页面共用的外壳：顶栏、页面内容、搜索面板、轻提示。 */
export function AppShell() {
  const [searching, setSearching] = useState(false);

  // ⌘K / Ctrl+K 在任何地方都能打开搜索；单按一个 / 也可以，但打字时不抢
  useHotkey(
    (event) =>
      ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") ||
      (event.key === "/" && !isTyping(event) && !event.metaKey && !event.ctrlKey),
    () => {
      setSearching(true);
    },
  );

  return (
    <ToastProvider>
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
      <CommandPalette
        open={searching}
        onClose={() => {
          setSearching(false);
        }}
      />
    </ToastProvider>
  );
}
