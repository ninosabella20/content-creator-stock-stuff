import { useEffect, useRef } from "react";

export interface Region {
  start: number;
  end: number;
  color: string;
  label?: string;
}

interface Props {
  peaks: [number, number][] | null;
  duration: number;
  progress?: number; // seconds
  height?: number;
  regions?: Region[];
  markers?: number[];
  onSeek?: (t: number) => void;
  color?: string;
}

/** Canvas waveform (min/max peaks), with played portion, regions and markers. */
export function Waveform({ peaks, duration, progress = 0, height = 64, regions, markers, onSeek, color = "#c4a7e7" }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const draw = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = c.clientWidth;
      const h = height;
      c.width = Math.max(1, Math.floor(w * dpr));
      c.height = Math.floor(h * dpr);
      const g = c.getContext("2d")!;
      g.scale(dpr, dpr);
      g.clearRect(0, 0, w, h);
      const css = getComputedStyle(document.documentElement);
      const dim = css.getPropertyValue("--wave-dim").trim() || "rgba(255,255,255,0.18)";
      if (regions && duration > 0) {
        for (const r of regions) {
          const x0 = (r.start / duration) * w;
          const x1 = (r.end / duration) * w;
          g.fillStyle = r.color;
          g.globalAlpha = 0.14;
          g.fillRect(x0, 0, Math.max(1, x1 - x0), h);
          g.globalAlpha = 0.65;
          g.fillRect(x0, h - 3, Math.max(1, x1 - x0 - 1), 3);
        }
        g.globalAlpha = 1;
      }
      if (peaks && peaks.length) {
        const mid = h / 2;
        const n = peaks.length;
        const maxAbs = Math.max(0.05, ...peaks.map(([a, b]) => Math.max(Math.abs(a), Math.abs(b))));
        const playedX = duration > 0 ? (progress / duration) * w : 0;
        const bar = Math.max(1, w / n);
        for (let i = 0; i < n; i++) {
          const x = (i / n) * w;
          const [mn, mx] = peaks[i];
          const y0 = mid - (mx / maxAbs) * (mid - 3);
          const y1 = mid - (mn / maxAbs) * (mid - 3);
          g.fillStyle = x <= playedX ? color : dim;
          g.fillRect(x, y0, Math.max(1, bar - (bar > 2 ? 0.6 : 0)), Math.max(1, y1 - y0));
        }
      }
      if (markers && duration > 0) {
        g.fillStyle = "rgba(255,255,255,0.35)";
        for (const m of markers) g.fillRect((m / duration) * w, 0, 1, h);
      }
      if (duration > 0 && progress > 0) {
        g.fillStyle = "#fff";
        g.fillRect((progress / duration) * w, 0, 1.5, h);
      }
    };
    draw();
    const ro = new ResizeObserver(draw);
    ro.observe(c);
    return () => ro.disconnect();
  }, [peaks, duration, progress, height, regions, markers, color]);

  return (
    <canvas
      ref={ref}
      className={"waveform" + (onSeek ? " seekable" : "")}
      style={{ height }}
      role={onSeek ? "slider" : "img"}
      aria-label="Waveform"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(progress)}
      tabIndex={onSeek ? 0 : -1}
      onKeyDown={(e) => {
        if (!onSeek) return;
        if (e.key === "ArrowRight") onSeek(Math.min(duration, progress + 10));
        if (e.key === "ArrowLeft") onSeek(Math.max(0, progress - 10));
      }}
      onClick={(e) => {
        if (!onSeek || duration <= 0) return;
        const r = (e.target as HTMLCanvasElement).getBoundingClientRect();
        onSeek(((e.clientX - r.left) / r.width) * duration);
      }}
    />
  );
}
