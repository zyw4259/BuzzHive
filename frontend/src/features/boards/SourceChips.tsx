import { Link } from "@tanstack/react-router";
import { Fragment, type RefObject, useEffect, useLayoutEffect, useMemo, useRef } from "react";

import type { FeedStatus } from "@/api/client";
import { CATEGORIES, type Category } from "@/lib/board";
import { platformOf } from "@/lib/platforms";
import { Icon } from "@/ui/Icon";
import { PlatformIcon } from "@/ui/PlatformIcon";

import styles from "./SourceChips.module.css";

interface Source {
  slug: string;
  name: string;
  category: string;
  /** 这个平台的榜单，按目录顺序；点平台进第一个 */
  feeds: FeedStatus[];
}

function sourcesOf(feeds: readonly FeedStatus[]): Source[] {
  const found = new Map<string, Source>();
  for (const feed of feeds) {
    const source = found.get(feed.source_slug);
    if (source) source.feeds.push(feed);
    else {
      found.set(feed.source_slug, {
        slug: feed.source_slug,
        name: feed.source_name,
        category: feed.category,
        feeds: [feed],
      });
    }
  }
  return [...found.values()];
}

interface SourceChipsProps {
  feeds: readonly FeedStatus[] | undefined;
  cat: Category | undefined;
  /** 正在看的榜单；undefined 表示正在看主榜 */
  current: string | undefined;
}

/**
 * 来源一排：所有平台都在这里，点一下就看那个平台自己的榜。像仪器上的一排通道选择器，装在一条白色的面板里。
 * 按领域分组；桌面上放不下时整组换行（不把一个领域拆成两半），手机上横着滑。
 */
export function SourceChips({ feeds, cat, current }: SourceChipsProps) {
  const nav = useRef<HTMLElement>(null);
  const sources = useMemo(() => sourcesOf(feeds ?? []), [feeds]);
  const groups = CATEGORIES.filter((category) => cat === undefined || category.value === cat)
    .map((category) => ({ ...category, sources: sources.filter((s) => s.category === category.value) }))
    .filter((group) => group.sources.length > 0);
  const selected =
    current === undefined
      ? undefined
      : sources.find((source) => source.feeds.some((feed) => feed.slug === current))?.slug;

  useChipLayout(nav, `${cat ?? "all"}:${String(sources.length)}`, selected);

  return (
    <nav ref={nav} className={styles.chips} aria-label="来源">
      <Link
        to="/"
        search={(previous) => ({ at: previous.at, range: previous.range, cat: previous.cat })}
        className={styles.chip}
        data-all="true"
        aria-current={current === undefined ? "page" : undefined}
        resetScroll={false}
      >
        <Icon name="grid" size={14} />
        全部
      </Link>
      {groups.map((group, index) => (
        <Fragment key={group.value}>
          {index > 0 && <span className={styles.gap} data-gap="true" aria-hidden="true" />}
          <span className={styles.group}>
            {group.sources.map((source) => {
              const target = source.feeds[0];
              if (!target) return null;
              return (
                <Link
                  key={source.slug}
                  to="/feeds/$slug"
                  params={{ slug: target.slug }}
                  search={(previous) => ({ at: previous.at, range: previous.range, cat: previous.cat })}
                  className={styles.chip}
                  aria-current={selected === source.slug ? "page" : undefined}
                  title={source.name}
                  resetScroll={false}
                >
                  <PlatformIcon source={source.slug} name={source.name} size={20} />
                  {platformOf(source.slug, source.name).short}
                </Link>
              );
            })}
          </span>
        </Fragment>
      ))}
    </nav>
  );
}

/**
 * 两件排版上的小事：
 *   - 折行时，落在两行之间的分隔线藏起来，否则第二行开头会多出一道竖线；
 *   - 手机上横着滑时，被截断的一头淡出，并让选中的那个滑进视野。
 */
function useChipLayout(ref: RefObject<HTMLElement | null>, signature: string, selected: string | undefined) {
  useLayoutEffect(() => {
    const nav = ref.current;
    if (!nav) return;
    const update = () => {
      const gaps = [...nav.querySelectorAll<HTMLElement>("[data-gap]")];
      for (const gap of gaps) gap.hidden = false;
      for (const gap of gaps) {
        const before = gap.previousElementSibling;
        const after = gap.nextElementSibling;
        if (before instanceof HTMLElement && after instanceof HTMLElement) {
          gap.hidden = before.offsetTop !== after.offsetTop;
        }
      }
      const { scrollLeft, scrollWidth, clientWidth } = nav;
      const left = scrollLeft > 2;
      const right = scrollLeft + clientWidth < scrollWidth - 2;
      nav.dataset.fade = left && right ? "both" : left ? "left" : right ? "right" : "none";
    };
    update();
    nav.addEventListener("scroll", update, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(nav);
    return () => {
      nav.removeEventListener("scroll", update);
      observer?.disconnect();
    };
  }, [ref, signature]);

  useEffect(() => {
    const nav = ref.current;
    const chip = nav?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!nav || !chip || nav.scrollWidth <= nav.clientWidth) return;
    // 只横着滚这一排，不动整页
    const box = nav.getBoundingClientRect();
    const own = chip.getBoundingClientRect();
    if (own.left < box.left + 48) nav.scrollBy({ left: own.left - box.left - 64, behavior: "smooth" });
    else if (own.right > box.right - 48) {
      nav.scrollBy({ left: own.right - box.right + 64, behavior: "smooth" });
    }
  }, [ref, selected]);
}
