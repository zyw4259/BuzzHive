import { useEffect, useMemo, useState } from "react";

import styles from "./DotClock.module.css";

/*
 * 蜂窝点阵：小六边形交错排成 15 行，没亮的格子就是巢脾的纹理。
 * 数字先用 Archivo 画到一块看不见的画布上，再在每个格子的中心取样，落在笔画里的格子点亮。
 * 所有格子只画成两条路径（亮的、暗的），时间变了只换路径，不增删元素。
 */
const R = 2.35; // 格子的外接圆半径
const GAP = 0.7;
const ROWS = 15;
const MIN_COLS = 52;
const FONT_SIZE = 70;
const FONT = `560 ${String(FONT_SIZE)}px "Archivo"`;
const PITCH = R * Math.sqrt(3) + GAP;
const ROW_PITCH = 1.5 * R + GAP * 0.87;
const HEIGHT = (ROWS - 1) * ROW_PITCH + 2 * R;
const SCALE = 4; // 画布按 4 倍画，取样更准

const round = (value: number) => Math.round(value * 100) / 100;

function hexPath(cx: number, cy: number): string {
  const points = Array.from({ length: 6 }, (_, k) => {
    const angle = (Math.PI / 180) * (60 * k - 90);
    return `${String(round(cx + R * Math.cos(angle)))} ${String(round(cy + R * Math.sin(angle)))}`;
  });
  return `M${points.join("L")}Z`;
}

function condense(context: CanvasRenderingContext2D) {
  context.font = FONT;
  // 收窄的字形放进格子里更匀称；不支持的浏览器照常画，只是宽一点
  if ("fontStretch" in context) context.fontStretch = "condensed";
}

interface Matrix {
  width: number;
  lit: string;
  off: string;
}

function sample(text: string, ink: boolean): Matrix | null {
  const probe = document.createElement("canvas").getContext("2d");
  if (!probe) return null;
  condense(probe);
  const cols = Math.max(MIN_COLS, Math.ceil(probe.measureText(text).width / PITCH) + 4);
  const width = cols * PITCH + PITCH / 2;

  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(width * SCALE);
  canvas.height = Math.ceil(HEIGHT * SCALE);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return null;
  context.scale(SCALE, SCALE);
  condense(context);
  context.textBaseline = "alphabetic";
  if (ink) context.fillText(text, PITCH * 2, HEIGHT / 2 + FONT_SIZE * 0.35);
  const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;

  let lit = "";
  let off = "";
  for (let row = 0; row < ROWS; row++) {
    for (let col = 0; col < cols; col++) {
      const cx = PITCH / 2 + col * PITCH + (row % 2 === 1 ? PITCH / 2 : 0);
      const cy = R + row * ROW_PITCH;
      const alpha = pixels[(Math.round(cy * SCALE) * canvas.width + Math.round(cx * SCALE)) * 4 + 3] ?? 0;
      if (alpha > 140) lit += hexPath(cx, cy);
      else off += hexPath(cx, cy);
    }
  }
  return { width: round(width), lit, off };
}

/** 字体到了才取样，否则会用系统字体画一遍再跳成 Archivo。 */
function useFontReady(): boolean {
  const [ready, setReady] = useState(() => document.fonts.check(FONT));
  useEffect(() => {
    if (ready) return;
    let alive = true;
    const done = () => {
      if (alive) setReady(true);
    };
    document.fonts.load(FONT).then(done, done);
    return () => {
      alive = false;
    };
  }, [ready]);
  return ready;
}

/** 读数窗里的数字。只是画出来给人看；读屏软件读的是旁边的文字。 */
export function DotClock({ text, past }: { text: string; past: boolean }) {
  const ready = useFontReady();
  const matrix = useMemo(() => sample(text, ready), [text, ready]);
  if (!matrix) return null;
  return (
    <svg
      className={styles.matrix}
      viewBox={`0 0 ${String(matrix.width)} ${String(round(HEIGHT))}`}
      data-past={past}
      aria-hidden="true"
    >
      <path className={styles.off} d={matrix.off} />
      {matrix.lit && <path className={styles.lit} d={matrix.lit} />}
    </svg>
  );
}
