import { Link, useRouterState } from "@tanstack/react-router";

import { IS_MAC } from "@/lib/hooks";
import { Icon, Logo } from "@/ui/Icon";
import { Kbd } from "@/ui/Kbd";

import styles from "./TopBar.module.css";

/** 页面顶部：品牌、两个栏目、搜索入口。 */
export function TopBar({ onSearch }: { onSearch: () => void }) {
  // 榜单详情页也算在「热榜」栏目下
  const onBoards = useRouterState({
    select: (state) => state.location.pathname === "/" || state.location.pathname.startsWith("/feeds/"),
  });

  return (
    <header className={styles.topbar}>
      <div className={`page ${styles.bar ?? ""}`}>
        <Link to="/" className={styles.brand} aria-label="BuzzHive 首页" viewTransition>
          <Logo size={26} />
          <span className={styles.wordmark}>BuzzHive</span>
        </Link>

        <nav className={styles.nav} aria-label="栏目">
          <Link
            to="/"
            className={styles.link}
            aria-current={onBoards ? "page" : undefined}
            viewTransition
          >
            热榜
          </Link>
          <Link
            to="/sources"
            className={styles.link}
            activeProps={{ "aria-current": "page" }}
            viewTransition
          >
            数据源
          </Link>
        </nav>

        <button type="button" className={styles.search} onClick={onSearch} aria-label="搜索">
          <Icon name="search" />
          <span className={styles.hint}>搜索标题或平台</span>
          <span className={styles.keys} aria-hidden="true">
            <Kbd>{IS_MAC ? "⌘" : "Ctrl"}</Kbd>
            <Kbd>K</Kbd>
          </span>
        </button>
      </div>
    </header>
  );
}
