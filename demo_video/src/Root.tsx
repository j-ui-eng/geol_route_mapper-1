import { Composition } from "remotion";
import { Demo } from "./Demo";
import { DURATION, FPS } from "./script";

export const RemotionRoot: React.FC = () => (
  <Composition
    id="GrmDemo"
    component={Demo}
    durationInFrames={DURATION}
    fps={FPS}
    width={1920}
    height={1080}
  />
);
