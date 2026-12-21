import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { EdPart, EdTrack } from "../../types";

const RULER = 22;
const PARTS = 20;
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
  sel: [number, number] | null; // the chosen bars (beats), looping or not
  parts: EdPart[] | null; // the beat's parts, found by listening
  cuts: [number, number][]; // beats left out of the song
  playing: boolean;
  getPos: () => number;
  onSeek: (beat: number) => void;
  onLoop: (l: [number, number] | null) => void;
  onPart: (part: EdPart) => void;
  onShow: (beat: number, track?: string) => void;
}

const PART_COLORS = ["#9ccfd8", "#c4a7e7", "#f6c177", "#ebbcba", "#a3be8c", "#8fbcbb", "#d08770", "#b48ead"];
export const partColor = (label: string) =>
  label === "Intro" || label === "Outro" ? "#8b8798" : PART_COLORS[(label.charCodeAt(0) - 65 + PART_COLORS.length * 4) % PART_COLORS.length];
const cutCovers = (cuts: [number, number][], a: number, b: number) => cuts.some(([x, y]) => x <= a + 1e-6 && y >= b - 1e-6);

/** The whole song at a glance: bars, the beat's parts and waveform, every track's notes, what is cut out,
 *  the loop and the playhead. */
export function Overview(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const [w, setW] = useState(800);
  const ref = useRef(p);
  ref.current = p;
  const TOP = RULER + PARTS;
  const H = TOP + BEAT + p.tracks.length * LANE;
  const spb = 60 / p.bpm;
  const xOfSec = (s: number) => (s / p.duration) * w;
  const xOfBeat = (b: number) => xOfSec(p.offset + b * spb);
  const beatAt = (x: number) => ((x / w) * p.duration - p.offset) / spb;
  const drag = useRef<{ x0: number; moved: boolean; zone: "ruler" | "parts" | "lanes"; track?: string } | null>(null);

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
    g.fillRect(0, TOP, w, BEAT);
    P.tracks.forEach((t, i) => {
      g.fillStyle = t.id === P.selected ? "rgba(196,167,231,0.1)" : i % 2 ? "rgba(255,255,255,0.02)" : "rgba(255,255,255,0.035)";
      g.fillRect(0, TOP + BEAT + i * LANE, w, LANE - 1);
    });
    // the beat's parts
    g.font = "10px Inter, sans-serif";
    if (P.parts) {
      for (const pt of P.parts) {
        const a = Math.max(0, xOfBeat(pt.a));
        const b = Math.min(w, xOfBeat(pt.b));
        const gone = cutCovers(P.cuts, pt.a, pt.b);
        g.globalAlpha = gone ? 0.25 : 0.32;
        g.fillStyle = partColor(pt.label);
        g.fillRect(a + 1, RULER + 2, Math.max(1, b - a - 2), PARTS - 4);
        g.globalAlpha = gone ? 0.45 : 0.95;
        const text = pt.label;
        if (b - a > g.measureText(text).width + 8) {
          g.fillStyle = "rgba(240,238,246,1)";
          g.fillText(text, a + 5, RULER + 14);
        }
        g.globalAlpha = 1;
      }
    } else {
      g.fillStyle = "rgba(230,227,238,0.35)";
      g.fillText("Finding the parts…", 6, RULER + 14);
    }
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
      const mid = TOP + BEAT / 2;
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
      const y0 = TOP + BEAT + i * LANE + 3;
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
    // cut out: dark and hatched, with a red mark on the ruler
    for (const [ca, cb] of P.cuts) {
      const a = Math.max(0, xOfBeat(ca));
      const b = Math.min(w, xOfBeat(cb));
      if (b <= a) continue;
      g.fillStyle = "rgba(10,8,16,0.62)";
      g.fillRect(a, RULER, b - a, H - RULER);
      g.save();
      g.beginPath();
      g.rect(a, RULER, b - a, H - RULER);
      g.clip();
      g.strokeStyle = "rgba(235,111,146,0.28)";
      g.lineWidth = 1;
      for (let x = a - H; x < b; x += 8) {
        g.beginPath();
        g.moveTo(x, H);
        g.lineTo(x + H, 0);
        g.stroke();
      }
      g.restore();
      g.fillStyle = "rgba(235,111,146,0.9)";
      g.fillRect(a, RULER - 4, b - a, 3);
    }
    // the chosen bars
    if (P.sel) {
      const a = Math.max(0, xOfBeat(P.sel[0]));
      const b = Math.min(w, xOfBeat(P.sel[1]));
      g.strokeStyle = "rgba(240,238,246,0.85)";
      g.lineWidth = 1.5;
      g.strokeRect(a + 1, RULER + 1, Math.max(2, b - a - 2), PARTS - 2);
      g.lineWidth = 1;
    }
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
    g.strokeRect(Math.round(va) + 0.5, TOP + 0.5, Math.max(4, vb - va), H - TOP - 1);
    // playhead
    const px = xOfSec(P.getPos());
    g.fillStyle = "#f6c177";
    g.fillRect(Math.round(px), 0, 1.5, H);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w, H, p.tracks, p.peaks, p.selected, p.view, p.loop, p.sel, p.parts, p.cuts, p.bpm, p.offset, p.duration, p.beatsPerBar, p.colors]);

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
    else if (y < TOP) drag.current = { x0: x, moved: false, zone: "parts" };
    else {
      const i = Math.floor((y - TOP - BEAT) / LANE);
      drag.current = { x0: x, moved: false, zone: "lanes", track: y > TOP + BEAT ? p.tracks[i]?.id : undefined };
      p.onShow(Math.max(0, beatAt(x)), drag.current.track);
    }
  };
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const { x } = xy(e);
    if (Math.abs(x - d.x0) > 4) d.moved = true;
    if ((d.zone === "ruler" || d.zone === "parts") && d.moved) {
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
    if (d.zone === "parts" && !d.moved) {
      const b = beatAt(x);
      const pt = p.parts?.find((q) => b >= q.a && b < q.b);
      if (pt) p.onPart(pt);
      return;
    }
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
        title="Click to jump there. Click a part (the coloured strip), or drag along the bar numbers, to choose bars."
      />
    </div>
  );
}

export const OVERVIEW_TOP = RULER + PARTS + BEAT;
