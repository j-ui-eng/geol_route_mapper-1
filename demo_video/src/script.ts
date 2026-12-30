// The story: which screenshot is shown, what is clicked, and for how long.
import targets from "../public/ui_targets.json";

export const FPS = 30;
export const INTRO = 105;
export const PREVIEW = 135;
export const CASES = 165;
export const AGENT = 135;
export const OUTRO = 105;
export const MOVE = 20;
export const HOVER = 8;
export const CLICK = 8;
export const BUSY = 14;
export const FADE = 8;

export type Rect = [number, number, number, number];

export type Action = {
  before: string;
  after: string;
  target: Rect;
  caption: string;
  busy: boolean;
  hold: number;
};

const byName = targets as unknown as Record<string, Rect | null>;

/** `name`_a is the window just before the real click, `after` the window once it finished. */
const act = (
  name: string,
  caption: string,
  hold: number,
  busy = true,
  after = `${name}_b`,
): Action => ({
  before: `${name}_a`,
  after,
  target: byName[`${name}_a`] as Rect,
  caption,
  busy,
  hold,
});

const boundary = (n: number, label: string): Action[] => [
  act(`model${n}`, "Step 3　境界を1本ずつ作図（" + label + "）", 56),
  act(`hide${n}`, "地層等高線を非表示にして境界線を確認", 45, false),
];

export const ACTIONS: Action[] = [
  act(
    "basemap",
    "Step 1　ベースマップ生成（10・50 m 等高線と道路。1 m は非表示の別レイヤ）",
    84,
  ),
  act(
    "load",
    "Step 2　露頭を一括配置（GeoTrail 取込・地図クリック入力にも対応）",
    84,
    true,
    "load_c",
  ),
  ...boundary(1, "A1/A2"),
  ...boundary(2, "A2/A3"),
  ...boundary(3, "A3/A4"),
  act("compose", "Step 4　一括作図で地層をポリゴン塗色", 75),
  act("dot", "走向傾斜記号を「黒＋地層色の点」に切替", 50, false),
  act("print", "Step 5　凡例・タイトル・1 m 等高線入りの印刷図を作成", 66),
];

export const actionLength = (action: Action) =>
  MOVE + HOVER + CLICK + (action.busy ? BUSY : 0) + FADE + action.hold;

export const DURATION =
  INTRO +
  ACTIONS.reduce((sum, action) => sum + actionLength(action), 0) +
  PREVIEW +
  CASES +
  AGENT +
  OUTRO;
