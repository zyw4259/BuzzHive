import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import {
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

import type { FeedStatus, SearchHit } from "@/api/client";
import { feedsQuery, searchQuery } from "@/api/queries";
import { formatAgo, safeHref } from "@/lib/format";
import { IS_MAC, useDebounced, useNow } from "@/lib/hooks";
import { toParam } from "@/lib/time";
import { Icon } from "@/ui/Icon";
import { Kbd } from "@/ui/Kbd";

import styles from "./CommandPalette.module.css";

type Option =
  | { kind: "feed"; id: string; feed: FeedStatus }
  | { kind: "item"; id: string; hit: SearchHit };

interface CommandPaletteProps {
  onClose: () => void;
}

/**
 * 搜索面板。一个输入框做两件事：
 *   - 按名字找榜单，回车跳过去；
 *   - 在收录过的全部条目里找标题或摘要含有这些字的，回车打开原文，
 *     ⌘/Ctrl + 回车则回到它最后在榜的那个时刻去看当时的榜单。
 */
export function CommandPalette({ onClose }: CommandPaletteProps) {
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (!element.open) element.showModal();
  }, []);

  // 点对话框外面的遮罩关闭。遮罩是 dialog 元素自己的一部分，所以看点击目标是不是它本身。
  const onBackdrop = (event: MouseEvent<HTMLDialogElement>) => {
    if (event.target === event.currentTarget) event.currentTarget.close();
  };

  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-label="搜索"
      onClose={onClose}
      onClick={onBackdrop}
    >
      <Palette onClose={() => { dialog.current?.close(); }} />
    </dialog>
  );
}

function Palette({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const listId = useId();
  const list = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const now = useNow();

  const trimmed = text.trim();
  const settled = useDebounced(trimmed, 160);
  const feeds = useQuery(feedsQuery());
  const hits = useQuery(searchQuery(settled));
  const waiting = trimmed !== "" && (settled !== trimmed || hits.isFetching);

  const options = useMemo<Option[]>(() => {
    const needle = trimmed.toLowerCase();
    const matchedFeeds = (feeds.data ?? []).filter(
      (feed) =>
        needle === "" ||
        feed.name.toLowerCase().includes(needle) ||
        feed.source_name.toLowerCase().includes(needle),
    );
    const feedOptions: Option[] = matchedFeeds.map((feed) => ({
      kind: "feed",
      id: `feed-${feed.slug}`,
      feed,
    }));
    const itemOptions: Option[] =
      trimmed === "" || settled !== trimmed || hits.isPlaceholderData
        ? []
        : (hits.data ?? []).map((hit) => ({ kind: "item", id: `item-${hit.item_id}`, hit }));
    return [...feedOptions, ...itemOptions];
  }, [trimmed, settled, feeds.data, hits.data, hits.isPlaceholderData]);

  const current = options[Math.min(active, options.length - 1)];

  useEffect(() => {
    if (!current) return;
    list.current?.querySelector(`[data-id="${current.id}"]`)?.scrollIntoView({ block: "nearest" });
  }, [current]);

  const openOption = (option: Option, alternate: boolean) => {
    if (option.kind === "feed") {
      void navigate({ to: "/feeds/$slug", params: { slug: option.feed.slug }, viewTransition: true });
    } else if (alternate) {
      // 回到它最后在榜的时刻。多加一秒，确保落在那份快照之后。
      const at = toParam(Date.parse(option.hit.last_seen_at) + 1000);
      void navigate({
        to: "/feeds/$slug",
        params: { slug: option.hit.feed_slug },
        search: { at },
        viewTransition: true,
      });
    } else {
      const href = safeHref(option.hit.url);
      if (href) window.open(href, "_blank", "noopener,noreferrer");
    }
    onClose();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return; // 输入法选字时的回车和方向键不归我们管
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (options.length === 0) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((index) => (Math.min(index, options.length - 1) + step + options.length) % options.length);
    } else if (event.key === "Enter" && current) {
      event.preventDefault();
      openOption(current, event.metaKey || event.ctrlKey);
    }
  };

  const feedOptions = options.filter((option) => option.kind === "feed");
  const itemOptions = options.filter((option) => option.kind === "item");

  return (
    <div className={styles.palette}>
      <div className={styles.field}>
        <Icon name="search" size={18} />
        <input
          className={styles.input}
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={current?.id}
          aria-autocomplete="list"
          aria-label="搜索榜单或标题"
          placeholder="搜索榜单，或收录过的标题"
          autoComplete="off"
          spellCheck={false}
          autoFocus
          value={text}
          onChange={(event) => {
            setText(event.target.value);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
        />
        {waiting && <span className={styles.spinner} aria-hidden="true" />}
        <button type="button" className={styles.close} onClick={onClose} aria-label="关闭搜索">
          <Kbd>esc</Kbd>
        </button>
      </div>

      <div ref={list} id={listId} className={styles.results} role="listbox" aria-label="搜索结果">
        {feedOptions.length > 0 && (
          <Group title="榜单">
            {feedOptions.map((option) => (
              <Row
                key={option.id}
                option={option}
                active={option.id === current?.id}
                onPick={openOption}
                onHover={() => {
                  setActive(options.indexOf(option));
                }}
              >
                <span className={styles.primary}>{option.feed.name}</span>
                <span className={styles.aside}>{option.feed.source_name}</span>
              </Row>
            ))}
          </Group>
        )}

        {itemOptions.length > 0 && (
          <Group title="条目">
            {itemOptions.map((option) => (
              <Row
                key={option.id}
                option={option}
                active={option.id === current?.id}
                onPick={openOption}
                onHover={() => {
                  setActive(options.indexOf(option));
                }}
              >
                <span className={styles.primary}>
                  <Highlight text={option.hit.title} needle={settled} />
                </span>
                <span className={styles.secondary}>
                  <span>{option.hit.feed_name}</span>
                  {option.hit.best_rank !== null && <span>最高第 {option.hit.best_rank}</span>}
                  <span>{formatAgo(Date.parse(option.hit.last_seen_at), now)}在榜</span>
                </span>
              </Row>
            ))}
          </Group>
        )}

        {options.length === 0 && !waiting && (
          <p className={styles.nothing}>
            {hits.isError
              ? "搜索没有成功，稍后再试一次。"
              : `没有找到含「${trimmed}」的榜单或条目。换个更短的词试试。`}
          </p>
        )}
      </div>

      <footer className={styles.footer} aria-hidden="true">
        <span>
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> 选择
        </span>
        <span>
          <Kbd>↵</Kbd> 打开
        </span>
        <span>
          <Kbd>{IS_MAC ? "⌘" : "Ctrl"}</Kbd>
          <Kbd>↵</Kbd> 看它在榜时的榜单
        </span>
      </footer>
    </div>
  );
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={title} className={styles.group}>
      <p className={styles.heading} aria-hidden="true">
        {title}
      </p>
      {children}
    </div>
  );
}

interface RowProps {
  option: Option;
  active: boolean;
  onPick: (option: Option, alternate: boolean) => void;
  onHover: () => void;
  children: ReactNode;
}

function Row({ option, active, onPick, onHover, children }: RowProps) {
  return (
    <div
      id={option.id}
      data-id={option.id}
      role="option"
      aria-selected={active}
      className={styles.option}
      data-kind={option.kind}
      onPointerMove={active ? undefined : onHover}
      onClick={(event) => {
        onPick(option, event.metaKey || event.ctrlKey);
      }}
    >
      {children}
      <Icon name={option.kind === "feed" ? "enter" : "external"} size={14} className={styles.go} />
    </div>
  );
}

/** 把标题里与搜索词相同的部分标出来。 */
function Highlight({ text, needle }: { text: string; needle: string }) {
  if (needle === "") return text;
  const parts: ReactNode[] = [];
  const haystack = text.toLowerCase();
  const target = needle.toLowerCase();
  let from = 0;
  for (;;) {
    const found = haystack.indexOf(target, from);
    if (found === -1) break;
    if (found > from) parts.push(text.slice(from, found));
    parts.push(<mark key={found}>{text.slice(found, found + target.length)}</mark>);
    from = found + target.length;
  }
  parts.push(text.slice(from));
  return parts;
}
