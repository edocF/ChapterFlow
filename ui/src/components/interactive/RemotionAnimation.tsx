import { useCallback, useMemo, useRef } from "react";
import {
  AbsoluteFill,
  Easing,
  Sequence,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Player, type PlayerRef } from "@remotion/player";
import { useOptionalLearningRuntime } from "../../chapter/LearningRuntime";

export type RemotionElement = {
  id: string;
  kind: "heading" | "text" | "badge" | "code" | "box" | "arrow" | "metric" | "list";
  content: string;
  subtext?: string;
  x?: number;
  y?: number;
  enter_frame?: number;
  motion?: "fade" | "slide_up" | "scale_spring" | "typewriter" | "highlight";
  tone?: "default" | "accent" | "success" | "warning" | "danger" | "muted";
};

export type RemotionScene = {
  id: string;
  title: string;
  duration_frames?: number;
  caption?: string;
  transition?: "cut" | "fade" | "slide";
  elements: RemotionElement[];
};

export type RemotionAnimationProps = {
  interaction_id: string;
  title: string;
  description?: string;
  fps?: number;
  width?: number;
  height?: number;
  style?: "minimal" | "data" | "narrative" | "terminal";
  scenes: RemotionScene[];
  telemetry_fields?: string[];
};

type ThemePalette = {
  bg: string;
  surface: string;
  border: string;
  fg: string;
  muted: string;
  accent: string;
  success: string;
  warning: string;
  danger: string;
  fontBody: string;
  fontMono: string;
};

const PALETTES: Record<NonNullable<RemotionAnimationProps["style"]>, ThemePalette> = {
  minimal: {
    bg: "#0f1419",
    surface: "#182028",
    border: "#2a3542",
    fg: "#f4f7fa",
    muted: "#9aa8b8",
    accent: "#60a5fa",
    success: "#34d399",
    warning: "#fbbf24",
    danger: "#f87171",
    fontBody: '"Plus Jakarta Sans", "PingFang SC", system-ui, sans-serif',
    fontMono: '"JetBrains Mono", Consolas, monospace',
  },
  data: {
    bg: "#0b1220",
    surface: "#121d33",
    border: "#233554",
    fg: "#eef4ff",
    muted: "#8ea4c8",
    accent: "#38bdf8",
    success: "#4ade80",
    warning: "#facc15",
    danger: "#fb7185",
    fontBody: '"Plus Jakarta Sans", "PingFang SC", system-ui, sans-serif',
    fontMono: '"JetBrains Mono", Consolas, monospace',
  },
  narrative: {
    bg: "#1c1917",
    surface: "#292524",
    border: "#44403c",
    fg: "#fafaf9",
    muted: "#a8a29e",
    accent: "#f59e0b",
    success: "#6ee7b7",
    warning: "#fcd34d",
    danger: "#fca5a5",
    fontBody: 'Georgia, "Noto Serif SC", serif',
    fontMono: '"JetBrains Mono", Consolas, monospace',
  },
  terminal: {
    bg: "#090d12",
    surface: "#111821",
    border: "#1f2e3d",
    fg: "#d6f5e3",
    muted: "#7aa28c",
    accent: "#22d3ee",
    success: "#4ade80",
    warning: "#f59e0b",
    danger: "#f43f5e",
    fontBody: '"JetBrains Mono", Consolas, monospace',
    fontMono: '"JetBrains Mono", Consolas, monospace',
  },
};

function toneColor(palette: ThemePalette, tone: RemotionElement["tone"]): string {
  switch (tone) {
    case "accent":
      return palette.accent;
    case "success":
      return palette.success;
    case "warning":
      return palette.warning;
    case "danger":
      return palette.danger;
    case "muted":
      return palette.muted;
    default:
      return palette.fg;
  }
}

function AnimatedElement({
  element,
  palette,
}: {
  element: RemotionElement;
  palette: ThemePalette;
}) {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const enter = Math.max(0, element.enter_frame ?? 0);
  const localFrame = Math.max(0, frame - enter);
  const motion = element.motion ?? "fade";
  const color = toneColor(palette, element.tone);

  const opacity = interpolate(localFrame, [0, Math.max(6, Math.round(fps * 0.35))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  let transform = "none";
  if (motion === "slide_up") {
    const dy = interpolate(localFrame, [0, Math.max(8, Math.round(fps * 0.4))], [24, 0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    });
    transform = `translateY(${dy}px)`;
  } else if (motion === "scale_spring") {
    const scale = spring({
      frame: localFrame,
      fps,
      config: { damping: 14, stiffness: 130, mass: 0.8 },
    });
    transform = `scale(${0.86 + 0.14 * scale})`;
  }

  let visibleText = element.content;
  if (motion === "typewriter") {
    const chars = Math.floor(
      interpolate(localFrame, [0, Math.max(12, Math.round(fps * 0.8))], [0, element.content.length], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      }),
    );
    visibleText = element.content.slice(0, chars);
  }

  const highlightBg =
    motion === "highlight"
      ? `rgba(96, 165, 250, ${interpolate(localFrame, [0, 10, 24], [0, 0.28, 0.14], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })})`
      : undefined;

  const positioned =
    typeof element.x === "number" && typeof element.y === "number"
      ? ({
          position: "absolute",
          left: `${element.x}%`,
          top: `${element.y}%`,
          transform: `translate(-50%, -50%) ${transform === "none" ? "" : transform}`.trim(),
        } as const)
      : ({ transform } as const);

  const baseStyle = {
    opacity: frame < enter ? 0 : opacity,
    color,
    ...positioned,
  };

  if (element.kind === "heading") {
    return (
      <div style={{ ...baseStyle, fontSize: 34, fontWeight: 700, letterSpacing: "-0.02em", lineHeight: 1.2 }}>
        {visibleText}
        {element.subtext && (
          <div style={{ fontSize: 18, fontWeight: 400, color: palette.muted, marginTop: 8 }}>
            {element.subtext}
          </div>
        )}
      </div>
    );
  }

  if (element.kind === "badge") {
    return (
      <span
        style={{
          ...baseStyle,
          display: "inline-block",
          padding: "6px 14px",
          borderRadius: 999,
          border: `1px solid ${color}`,
          background: palette.surface,
          fontSize: 15,
          fontWeight: 600,
        }}
      >
        {visibleText}
      </span>
    );
  }

  if (element.kind === "code") {
    return (
      <pre
        style={{
          ...baseStyle,
          margin: 0,
          padding: "14px 18px",
          borderRadius: 10,
          border: `1px solid ${palette.border}`,
          background: palette.surface,
          fontFamily: palette.fontMono,
          fontSize: 16,
          lineHeight: 1.5,
          whiteSpace: "pre-wrap",
          textAlign: "left",
        }}
      >
        {visibleText}
      </pre>
    );
  }

  if (element.kind === "metric") {
    return (
      <div
        style={{
          ...baseStyle,
          padding: "14px 20px",
          borderRadius: 12,
          border: `1px solid ${palette.border}`,
          background: palette.surface,
          display: "inline-flex",
          flexDirection: "column",
          gap: 4,
        }}
      >
        <span style={{ fontSize: 30, fontWeight: 700, fontFamily: palette.fontMono }}>{visibleText}</span>
        {element.subtext && <span style={{ fontSize: 14, color: palette.muted }}>{element.subtext}</span>}
      </div>
    );
  }

  if (element.kind === "box") {
    return (
      <div
        style={{
          ...baseStyle,
          padding: "14px 18px",
          borderRadius: 12,
          border: `1.5px solid ${color}`,
          background: highlightBg ?? palette.surface,
          fontSize: 18,
          fontWeight: 500,
          maxWidth: "84%",
        }}
      >
        <div>{visibleText}</div>
        {element.subtext && (
          <div style={{ fontSize: 14, color: palette.muted, marginTop: 6 }}>{element.subtext}</div>
        )}
      </div>
    );
  }

  if (element.kind === "arrow") {
    return (
      <div style={{ ...baseStyle, display: "inline-flex", alignItems: "center", gap: 8, fontSize: 16 }}>
        <svg width="42" height="18" viewBox="0 0 42 18" aria-hidden="true">
          <line x1="2" y1="9" x2="34" y2="9" stroke={color} strokeWidth="2.5" strokeLinecap="round" />
          <polyline points="28,3 36,9 28,15" fill="none" stroke={color} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span>{visibleText}</span>
      </div>
    );
  }

  if (element.kind === "list") {
    const items = visibleText
      .split("\n")
      .map((line) => line.replace(/^[-*•]\s*/, "").trim())
      .filter(Boolean);
    return (
      <ul
        style={{
          ...baseStyle,
          margin: 0,
          paddingLeft: 22,
          fontSize: 18,
          lineHeight: 1.6,
          textAlign: "left",
        }}
      >
        {items.map((item, idx) => (
          <li key={idx}>{item}</li>
        ))}
      </ul>
    );
  }

  return (
    <div
      style={{
        ...baseStyle,
        fontSize: 20,
        lineHeight: 1.5,
        background: highlightBg,
        padding: highlightBg ? "4px 10px" : undefined,
        borderRadius: highlightBg ? 6 : undefined,
        maxWidth: "85%",
      }}
    >
      {visibleText}
    </div>
  );
}

function SceneView({
  scene,
  sceneIndex,
  totalScenes,
  palette,
}: {
  scene: RemotionScene;
  sceneIndex: number;
  totalScenes: number;
  palette: ThemePalette;
}) {
  const frame = useCurrentFrame();
  const duration = Math.max(15, scene.duration_frames ?? 90);
  const transition = scene.transition ?? "fade";

  let sceneOpacity = 1;
  let sceneTranslateX = 0;
  if (transition === "fade") {
    const fadeIn = interpolate(frame, [0, 10], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const fadeOut = interpolate(frame, [Math.max(10, duration - 10), duration], [1, 0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    sceneOpacity = Math.min(fadeIn, fadeOut);
  } else if (transition === "slide") {
    sceneTranslateX = interpolate(frame, [0, 12], [48, 0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    });
    sceneOpacity = interpolate(frame, [0, 8], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
  }

  const flowElements = scene.elements.filter((el) => typeof el.x !== "number" || typeof el.y !== "number");
  const positionedElements = scene.elements.filter((el) => typeof el.x === "number" && typeof el.y === "number");

  return (
    <AbsoluteFill
      style={{
        backgroundColor: palette.bg,
        color: palette.fg,
        fontFamily: palette.fontBody,
        opacity: sceneOpacity,
        transform: sceneTranslateX ? `translateX(${sceneTranslateX}px)` : undefined,
        padding: "36px 48px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 14, color: palette.muted }}>
        <span style={{ fontWeight: 600, color: palette.accent }}>{scene.title}</span>
        <span style={{ fontFamily: palette.fontMono }}>
          {sceneIndex + 1} / {totalScenes}
        </span>
      </div>

      <div
        style={{
          position: "relative",
          flex: 1,
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          alignItems: "center",
          gap: 16,
          textAlign: "center",
        }}
      >
        {flowElements.map((el) => (
          <AnimatedElement key={el.id} element={el} palette={palette} />
        ))}
        {positionedElements.map((el) => (
          <AnimatedElement key={el.id} element={el} palette={palette} />
        ))}
      </div>

      {scene.caption ? (
        <div
          style={{
            borderTop: `1px solid ${palette.border}`,
            paddingTop: 12,
            fontSize: 15,
            color: palette.muted,
            textAlign: "center",
          }}
        >
          {scene.caption}
        </div>
      ) : (
        <div />
      )}
    </AbsoluteFill>
  );
}

type CompositionProps = {
  scenes: RemotionScene[];
  style: NonNullable<RemotionAnimationProps["style"]>;
};

export function ChapterMotionComposition({ scenes, style }: CompositionProps) {
  const palette = PALETTES[style] ?? PALETTES.minimal;
  let offset = 0;

  return (
    <AbsoluteFill style={{ backgroundColor: palette.bg }}>
      {scenes.map((scene, idx) => {
        const duration = Math.max(15, scene.duration_frames ?? 90);
        const from = offset;
        offset += duration;
        return (
          <Sequence key={scene.id} from={from} durationInFrames={duration}>
            <SceneView
              scene={scene}
              sceneIndex={idx}
              totalScenes={scenes.length}
              palette={palette}
            />
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
}

export function RemotionAnimation({
  interaction_id,
  title,
  description,
  fps = 30,
  width = 960,
  height = 540,
  style = "minimal",
  scenes,
}: RemotionAnimationProps) {
  const runtime = useOptionalLearningRuntime();
  const playerRef = useRef<PlayerRef>(null);
  const emittedStartRef = useRef(false);

  const safeScenes = useMemo(
    () =>
      scenes.length > 0
        ? scenes
        : [
            {
              id: "empty",
              title,
              duration_frames: fps * 3,
              elements: [{ id: "t1", kind: "heading" as const, content: title }],
            },
          ],
    [scenes, title, fps],
  );

  const totalFrames = useMemo(
    () => safeScenes.reduce((sum, s) => sum + Math.max(15, s.duration_frames ?? 90), 0),
    [safeScenes],
  );

  const inputProps = useMemo(() => ({ scenes: safeScenes, style }), [safeScenes, style]);

  const handlePlay = useCallback(() => {
    if (emittedStartRef.current) return;
    emittedStartRef.current = true;
    runtime?.emit("answer_submitted", interaction_id, 1, {
      action: "animation_played",
      scene_count: safeScenes.length,
      duration_frames: totalFrames,
    });
  }, [runtime, interaction_id, safeScenes.length, totalFrames]);

  return (
    <section
      className="interactive-demo remotion-animation"
      data-interaction-id={interaction_id}
      aria-label={title}
    >
      <header className="interactive-demo__header">
        <div>
          <h4 className="interactive-demo__title">{title}</h4>
          {description && <p className="interactive-demo__description">{description}</p>}
        </div>
        <span className="interactive-demo__badge">
          Remotion · {safeScenes.length} 幕 · {(totalFrames / fps).toFixed(1)}s
        </span>
      </header>
      <div
        className="remotion-animation__stage"
        onClick={handlePlay}
        style={{
          borderRadius: 10,
          overflow: "hidden",
          border: "1px solid var(--border-subtle, #e2e5e0)",
        }}
      >
        <Player
          ref={playerRef}
          component={ChapterMotionComposition}
          inputProps={inputProps}
          durationInFrames={totalFrames}
          fps={fps}
          compositionWidth={width}
          compositionHeight={height}
          controls
          loop
          style={{ width: "100%", aspectRatio: `${width} / ${height}` }}
        />
      </div>
    </section>
  );
}
