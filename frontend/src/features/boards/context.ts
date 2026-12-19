import { createContext, useContext } from "react";

import type { Category } from "@/lib/board";
import type { RangeKey } from "@/lib/time";

import type { useBoardData } from "./useBoardData";

/** 热榜外层传给两个视图的东西：正在看的时刻、当前时间、所选领域。 */
export interface BoardsState extends ReturnType<typeof useBoardData> {
  /** 正在看的时刻，分三层节奏（见 useMoment）：shown 跟手，queried 驱动查询 */
  moment: { shown: number | null; queried: number | null; set: (time: number | null) => void };
  /** 查询用的时刻参数；undefined 表示现在 */
  at: string | undefined;
  /** 快照回看和实时榜均不应用滚动窗口。 */
  range: RangeKey | undefined;
  now: number;
  /** undefined 表示全网 */
  cat: Category | undefined;
}

export const BoardsContext = createContext<BoardsState | null>(null);

export function useBoards(): BoardsState {
  const state = useContext(BoardsContext);
  if (!state) throw new Error("useBoards 只能用在热榜的外层里面");
  return state;
}
