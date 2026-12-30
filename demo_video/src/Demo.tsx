import {
  AbsoluteFill,
  Easing,
  Img,
  interpolate,
  Sequence,
  staticFile,
  useCurrentFrame,
} from "remotion";
import {
  Action,
  ACTIONS,
  actionLength,
  AGENT,
  BUSY,
  CASES,
  CLICK,
  FADE,
  HOVER,
  INTRO,
  MOVE,
  OUTRO,
  PREVIEW,
  Rect,
} from "./script";

const FONT = '"Yu Gothic UI", "Meiryo", sans-serif';
const INK = "#1d3a12";
const PALE = "#eaf4e3";
const ACCENT = "#f59e0b";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

type Point = [number, number];

const centre = ([x, y, w, h]: Rect): Point => [x + w / 2, y + h / 2];

/** A slightly bowed path, as a hand moves a mouse. */
const along = (from: Point, to: Point, t: number): Point => {
  const dx = to[0] - from[0];
  const dy = to[1] - from[1];
  const bow: Point = [
    (from[0] + to[0]) / 2 - dy * 0.14,
    (from[1] + to[1]) / 2 + dx * 0.14,
  ];
  const at = (i: 0 | 1) =>
    (1 - t) * (1 - t) * from[i] + 2 * (1 - t) * t * bow[i] + t * t * to[i];
  return [at(0), at(1)];
};

const Screen: React.FC<{ name: string; opacity?: number }> = ({
  name,
  opacity = 1,
}) => (
  <Img
    src={staticFile(`frames/${name}.png`)}
    style={{ position: "absolute", width: 1920, height: 1080, opacity }}
  />
);

const Cursor: React.FC<{ at: Point; pressed: boolean }> = ({ at, pressed }) => (
  <svg
    width={44}
    height={60}
    viewBox="0 0 22 30"
    style={{
      position: "absolute",
      left: at[0] - 2,
      top: at[1] - 2,
      scale: pressed ? "0.88" : "1",
      filter: "drop-shadow(0 3px 4px rgba(0,0,0,0.35))",
    }}
  >
    <path
      d="M1 1v23l6-5 4 9 4-2-4-9h8z"
      fill="#fff"
      stroke="#111"
      strokeWidth={1.6}
      strokeLinejoin="round"
    />
  </svg>
);

const Caption: React.FC<{ text: string }> = ({ text }) => {
  const frame = useCurrentFrame();
  return (
    <div
      style={{
        position: "absolute",
        left: 10,
        width: 1340,
        bottom: 62,
        display: "flex",
        justifyContent: "center",
        opacity: interpolate(frame, [0, 8], [0, 1], clamp),
      }}
    >
      <div
        style={{
          background: "rgba(29, 58, 18, 0.94)",
          color: "#fff",
          fontFamily: FONT,
          fontSize: 34,
          fontWeight: 600,
          padding: "16px 36px",
          borderRadius: 12,
          whiteSpace: "nowrap",
        }}
      >
        {text}
      </div>
    </div>
  );
};

const Busy: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <div
      style={{
        position: "absolute",
        left: 690,
        top: 500,
        display: "flex",
        alignItems: "center",
        gap: 18,
        padding: "18px 28px",
        borderRadius: 12,
        background: "rgba(255,255,255,0.95)",
        boxShadow: "0 8px 24px rgba(0,0,0,0.2)",
        fontFamily: FONT,
        fontSize: 32,
        color: INK,
      }}
    >
      <div
        style={{
          width: 34,
          height: 34,
          borderRadius: "50%",
          border: "5px solid #b7db9e",
          borderTopColor: "#3f7d20",
          rotate: `${frame * 30}deg`,
        }}
      />
      処理中
    </div>
  );
};

const Step: React.FC<{ action: Action; from: Point }> = ({ action, from }) => {
  const frame = useCurrentFrame();
  const click = MOVE + HOVER;
  const busyStart = click + CLICK;
  const fadeStart = busyStart + (action.busy ? BUSY : 0);
  const shown = fadeStart + FADE;
  const to = centre(action.target);
  const t = interpolate(frame, [0, MOVE], [0, 1], {
    ...clamp,
    easing: Easing.bezier(0.45, 0, 0.2, 1),
  });
  const [x, y, w, h] = action.target;
  const ripple = interpolate(frame, [click, click + 14], [0, 1], clamp);

  return (
    <AbsoluteFill>
      <AbsoluteFill>
        <Screen name={action.before} />
        <Screen
          name={action.after}
          opacity={interpolate(frame, [fadeStart, shown], [0, 1], clamp)}
        />
      </AbsoluteFill>
      {frame >= MOVE - 4 && frame < fadeStart ? (
        <div
          style={{
            position: "absolute",
            left: x - 5,
            top: y - 5,
            width: w + 2,
            height: h + 2,
            border: `4px solid ${ACCENT}`,
            borderRadius: 8,
            background:
              frame >= click ? "rgba(245,158,11,0.28)" : "rgba(245,158,11,0.1)",
          }}
        />
      ) : null}
      {frame >= click && ripple < 1 ? (
        <div
          style={{
            position: "absolute",
            left: to[0] - 70 * ripple,
            top: to[1] - 70 * ripple,
            width: 140 * ripple,
            height: 140 * ripple,
            borderRadius: "50%",
            border: `5px solid ${ACCENT}`,
            opacity: 1 - ripple,
          }}
        />
      ) : null}
      {action.busy && frame >= busyStart && frame < fadeStart ? <Busy /> : null}
      <Cursor
        at={along(from, to, t)}
        pressed={frame >= click && frame < click + 5}
      />
      <Caption text={action.caption} />
    </AbsoluteFill>
  );
};

/** A full pale card that fades in. */
const Card: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        background: PALE,
        alignItems: "center",
        justifyContent: "center",
        fontFamily: FONT,
        color: INK,
        opacity: interpolate(frame, [0, FADE], [0, 1], clamp),
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const Title: React.FC = () => {
  const frame = useCurrentFrame();
  const rise = interpolate(frame, [0, 18], [0, 1], {
    ...clamp,
    easing: Easing.bezier(0.16, 1, 0.3, 1),
  });
  return (
    <AbsoluteFill
      style={{
        background: PALE,
        alignItems: "center",
        justifyContent: "center",
        fontFamily: FONT,
        color: INK,
        opacity: interpolate(frame, [INTRO - FADE, INTRO], [1, 0], clamp),
      }}
    >
      <Img
        src={staticFile("icon.svg")}
        style={{ width: 240, height: 240, opacity: rise }}
      />
      <div
        style={{ fontSize: 92, fontWeight: 700, marginTop: 40, opacity: rise }}
      >
        GeolRouteMapper for QGIS
      </div>
      <div style={{ fontSize: 44, marginTop: 20, opacity: rise }}>
        DEM と露頭データから、地質図と調査用ベースマップを数分で作成
      </div>
    </AbsoluteFill>
  );
};

const Preview: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <Card>
      <Img
        src={staticFile("frames/print_layout.png")}
        style={{
          width: 1330,
          height: 940,
          marginBottom: 90,
          boxShadow: "0 12px 36px rgba(0,0,0,0.22)",
          scale: String(interpolate(frame, [0, PREVIEW], [0.98, 1], clamp)),
        }}
      />
      <div
        style={{
          position: "absolute",
          bottom: 28,
          fontSize: 38,
          fontWeight: 600,
        }}
      >
        出力した PDF：凡例・タイトル・1 m 等高線入り
      </div>
    </Card>
  );
};

const Cases: React.FC = () => (
  <Card>
    <div
      style={{ position: "absolute", top: 60, fontSize: 60, fontWeight: 700 }}
    >
      不整合・断層・褶曲にも対応
    </div>
    <div style={{ display: "flex", gap: 40, marginTop: 70 }}>
      {[
        ["demo_b.png", "不整合と断層"],
        ["demo_c.png", "褶曲・不整合・断層"],
      ].map(([file, label]) => (
        <div key={file} style={{ textAlign: "center" }}>
          <Img
            src={staticFile(file)}
            style={{
              width: 900,
              height: 636,
              boxShadow: "0 8px 24px rgba(0,0,0,0.2)",
            }}
          />
          <div style={{ fontSize: 36, marginTop: 20 }}>{label}</div>
        </div>
      ))}
    </div>
  </Card>
);

const CALLS = [
  "api.generate_basemap(contour_interval=10, index_interval=50)",
  'api.add_outcrop(x, y, strike_deg=30, dip_deg=20, label="A")',
  "api.run_stratigraphy_model()",
  'api.create_print_layout(paper="A3", scale=7000)',
];

const Agent: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <Card>
      <div style={{ fontSize: 60, fontWeight: 700 }}>
        AI エージェント連携（qgis_code 対応）
      </div>
      <div style={{ fontSize: 38, marginTop: 20 }}>
        同じ操作を Python API / qgis_code 経由で AI から自動実行できる
      </div>
      <div
        style={{
          marginTop: 60,
          background: INK,
          color: "#eaf4e3",
          borderRadius: 16,
          padding: "36px 52px",
          fontFamily: "Consolas, monospace",
          fontSize: 36,
          lineHeight: 1.9,
          whiteSpace: "pre",
        }}
      >
        {CALLS.map((call, i) => (
          <div
            key={call}
            style={{
              opacity: interpolate(
                frame,
                [14 + i * 12, 24 + i * 12],
                [0, 1],
                clamp,
              ),
            }}
          >
            {call}
          </div>
        ))}
      </div>
    </Card>
  );
};

const Ending: React.FC = () => (
  <Card>
    <Img src={staticFile("icon.svg")} style={{ width: 200, height: 200 }} />
    <div style={{ fontSize: 72, fontWeight: 700, marginTop: 36 }}>
      GeolRouteMapper
    </div>
    <div style={{ fontSize: 46, marginTop: 14 }}>
      QGIS プラグイン / オープンソース
    </div>
    <div style={{ fontSize: 38, marginTop: 24 }}>
      github.com/petrologyF/geol_route_mapper
    </div>
    <div style={{ position: "absolute", bottom: 40, fontSize: 28 }}>
      地図: 地理院タイル（国土地理院） / 地質データは合成
    </div>
  </Card>
);

export const Demo: React.FC = () => {
  let start = INTRO;
  let from: Point = [900, 620];
  const steps = ACTIONS.map((action) => {
    const step = { action, start, from };
    start += actionLength(action);
    from = centre(action.target);
    return step;
  });

  return (
    <AbsoluteFill style={{ background: PALE }}>
      {steps.map((step) => (
        <Sequence
          key={step.action.before}
          from={step.start}
          durationInFrames={actionLength(step.action)}
          premountFor={30}
        >
          <Step action={step.action} from={step.from} />
        </Sequence>
      ))}
      {/* the first screenshot waits under the title while it fades out */}
      <Sequence from={INTRO - FADE} durationInFrames={FADE} premountFor={30}>
        <Screen name={ACTIONS[0].before} />
      </Sequence>
      <Sequence durationInFrames={INTRO}>
        <Title />
      </Sequence>
      <Sequence from={start} durationInFrames={PREVIEW} premountFor={30}>
        <Preview />
      </Sequence>
      <Sequence
        from={start + PREVIEW}
        durationInFrames={CASES}
        premountFor={30}
      >
        <Cases />
      </Sequence>
      <Sequence
        from={start + PREVIEW + CASES}
        durationInFrames={AGENT}
        premountFor={30}
      >
        <Agent />
      </Sequence>
      <Sequence
        from={start + PREVIEW + CASES + AGENT}
        durationInFrames={OUTRO}
        premountFor={30}
      >
        <Ending />
      </Sequence>
    </AbsoluteFill>
  );
};
