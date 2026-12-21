import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { EdTrack } from "../../types";

const RULER = 22;
const BEAT = 46;
export const LANE = 30;

interface Props {
  duration: number;
  bpm: number;
  offset: number;
  beatsPerBar: number;
  peaks: [number, number][] | null;
  tracks: EdTrack[];
  colors: Record<string, string>;
  selected: string | null;
  view: [number, number]; // beats shown in the piano roll
  loop: [number, number] | null; // beats
  playing: boolean;
  getPos: () => number;
  onSeek: (beat: number) => void;
  onLoop: (l: [number, number] | null) => void;
  onShow: (beat: number, track?: string) => void;
}

/** The whole song at a glance: bars, the beat's waveform, every track's notes, the loop and the playhead. */
export function Overview(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const [w, setW] = useState(800);
  const ref = useRef(p);
  ref.current = p;
  const H = RULER + BEAT + p.tracks.length * LANE;
  const spb = 60 / p.bpm;
  const xOfSec = (s: number) => (s / p.duration) * w;
  const xOfBeat = (b: number) => xOfSec(p.offset + b * spb);
  const beatAt = (x: number) => ((x / w) * p.duration - p.offset) / spb;
  const drag = useRef<{ x0: number; moved: boolean; zone: "ruler" | "lanes"; track?: string } | null>(null);

  useLayoutEffect(() => {
    const el = box.current!;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const draw = useCallback(() => {
    const c = cv.current;
    if (!c) return;
    const P = ref.current;
    const dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(H * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(H * dpr);
    }
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, H);
    // lanes
    g.fillStyle = "rgba(255,255,255,0.03)";
    g.fillRect(0, RULER, w, BEAT);
    P.tracks.forEach((t, i) => {
      g.fillStyle = t.id === P.selected ? "rgba(196,167,231,0.1)" : i % 2 ? "rgba(255,255,255,0.02)" : "rgba(255,255,255,0.035)";
      g.fillRect(0, RULER + BEAT + i * LANE, w, LANE - 1);
    });
    // bars
    const barPx = xOfBeat(P.beatsPerBar) - xOfBeat(0);
    const every = barPx >= 26 ? 1 : barPx >= 13 ? 2 : barPx >= 6 ? 4 : 8;
    g.font = "10px Inter, sans-serif";
    const nb = Math.ceil((P.duration - P.offset) / spb / P.beatsPerBar);
    for (let bar = 0; bar <= nb; bar++) {
      const x = Math.round(xOfBeat(bar * P.beatsPerBar)) + 0.5;
      const major = bar % every === 0;
      g.strokeStyle = major ? "rgba(255,255,255,0.12)" : "rgba(255,255,255,0.04)";
      g.beginPath();
      g.moveTo(x, major ? 0 : RULER - 6);
      g.lineTo(x, H);
      g.stroke();
      if (major) {
        g.fillStyle = "rgba(230,227,238,0.7)";
        g.fillText(String(bar + 1), x + 3, 13);
      }
    }
    // the beat
    if (P.peaks?.length) {
      const n = P.peaks.length;
      const mid = RULER + BEAT / 2;
      g.fillStyle = "rgba(156,207,216,0.55)";
      for (let x = 0; x < w; x++) {
        const i0 = Math.floor((x / w) * n);
        const i1 = Math.max(i0 + 1, Math.floor(((x + 1) / w) * n));
        let lo = 0;
        let hi = 0;
        for (let i = i0; i < Math.min(i1, n); i++) {
          lo = Math.min(lo, P.peaks[i][0]);
          hi = Math.max(hi, P.peaks[i][1]);
        }
        g.fillRect(x, mid - hi * (BEAT / 2 - 3), 1, Math.max(1, (hi - lo) * (BEAT / 2 - 3)));
      }
    }
    // notes, one lane per track
    P.tracks.forEach((t, i) => {
      if (!t.notes.length) return;
      const y0 = RULER + BEAT + i * LANE + 3;
      const hh = LANE - 7;
      const ps = t.notes.map((n) => n.p);
      const lo = Math.min(...ps);
      const span = Math.max(12, Math.max(...ps) - lo);
      g.fillStyle = P.colors[t.id] ?? "#c4a7e7";
      g.globalAlpha = t.mute ? 0.25 : 0.9;
      for (const n of t.notes) {
        const x = xOfBeat(n.t);
        const ww = Math.max(1.5, xOfBeat(n.t + n.d) - x);
        const y = y0 + hh - ((n.p - lo) / span) * (hh - 2) - 2;
        g.fillRect(x, y, ww, 2);
      }
      g.globalAlpha = 1;
    });
    // loop
    if (P.loop) {
      const a = xOfBeat(P.loop[0]);
      const b = xOfBeat(P.loop[1]);
      g.fillStyle = "rgba(156,207,216,0.13)";
      g.fillRect(a, 0, b - a, H);
      g.fillStyle = "rgba(156,207,216,0.85)";
      g.fillRect(a, 0, b - a, 4);
    }
    // what the piano roll shows
    const va = xOfBeat(P.view[0]);
    const vb = xOfBeat(P.view[1]);
    g.strokeStyle = "rgba(196,167,231,0.7)";
    g.strokeRect(Math.round(va) + 0.5, RULER + 0.5, Math.max(4, vb - va), H - RULER - 1);
    // playhead
    const px = xOfSec(P.getPos());
    g.fillStyle = "#f6c177";
    g.fillRect(Math.round(px), 0, 1.5, H);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w, H, p.tracks, p.peaks, p.selected, p.view, p.loop, p.bpm, p.offset, p.duration, p.beatsPerBar, p.colors]);

  useEffect(() => draw(), [draw]);
  useEffect(() => {
    if (!p.playing) {
      draw();
      return;
    }
    let raf = 0;
    const loop = () => {
      draw();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [p.playing, draw]);

  const xy = (e: React.PointerEvent) => {
    const r = cv.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const barSnap = (b: number) => Math.round(b / p.beatsPerBar) * p.beatsPerBar;

  const onDown = (e: React.PointerEvent) => {
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    const { x, y } = xy(e);
    if (y < RULER) drag.current = { x0: x, moved: false, zone: "ruler" };
    else {
      const i = Math.floor((y - RULER - BEAT) / LANE);
      drag.current = { x0: x, moved: false, zone: "lanes", track: y > RULER + BEAT ? p.tracks[i]?.id : undefined };
      p.onShow(Math.max(0, beatAt(x)), drag.current.track);
    }
  };
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const { x } = xy(e);
    if (Math.abs(x - d.x0) > 4) d.moved = true;
    if (d.zone === "ruler" && d.moved) {
      const a = Math.max(0, barSnap(beatAt(Math.min(d.x0, x))));
      let b = barSnap(beatAt(Math.max(d.x0, x)));
      if (b <= a) b = a + p.beatsPerBar;
      p.onLoop([a, b]);
    } else if (d.zone === "lanes") p.onShow(Math.max(0, beatAt(x)), d.track);
  };
  const onUp = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    const { x } = xy(e);
    if (!d.moved || d.zone === "lanes") p.onSeek(Math.max(0, beatAt(x)));
  };

  return (
    <div className="overview" ref={box}>
      <canvas
        ref={cv}
        style={{ width: w, height: H, display: "block", cursor: "pointer" }}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        title="Click to jump there. Drag along the bar numbers to choose a loop."
      />
    </div>
  );
}

export const OVERVIEW_TOP = RULER + BEAT;
