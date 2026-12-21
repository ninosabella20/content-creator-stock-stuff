import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import type { EdKey, EdNote, EdTrack } from "../../types";
import type { Piece } from "../../editor/synth";

export type ChordKind = "note" | "triad" | "seventh" | "power" | "octave";

const KEYS_MELODIC = 58;
const KEYS_KIT = 136;
const STRIP = 34;
const VEL = 58;
const NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
const MAJOR = [0, 2, 4, 5, 7, 9, 11];
const MINOR = [0, 2, 3, 5, 7, 8, 10];
const TOP = 108; // C8
const BOTTOM = 21; // A0

export const noteName = (p: number) => `${NAMES[p % 12]}${Math.floor(p / 12) - 1}`;

export function scaleOf(key: EdKey): Set<number> | null {
  if (key.tonic == null || !key.mode) return null;
  return new Set((key.mode === "minor" ? MINOR : MAJOR).map((i) => (i + key.tonic!) % 12));
}

/** The nearest pitch in the key (ties go down). */
export function toKey(p: number, scale: Set<number> | null): number {
  if (!scale) return p;
  for (let k = 0; k < 7; k++) {
    if (scale.has((((p - k) % 12) + 12) % 12)) return p - k;
    if (scale.has((((p + k) % 12) + 12) % 12)) return p + k;
  }
  return p;
}

/** Chord on `root`, built from the key's own notes when there is one. */
export function chordOf(root: number, kind: ChordKind, scale: Set<number> | null): number[] {
  if (kind === "note") return [root];
  if (kind === "power") return [root, root + 7, root + 12];
  if (kind === "octave") return [root, root + 12];
  const n = kind === "seventh" ? 4 : 3;
  if (!scale) return [0, 4, 7, 10].slice(0, n).map((i) => root + i);
  const out = [root];
  let p = root;
  while (out.length < n) {
    // two scale steps up
    let steps = 0;
    while (steps < 2) {
      p++;
      if (scale.has(p % 12)) steps++;
    }
    out.push(p);
  }
  return out;
}

let uid = 0;
export const newId = () => `${Date.now().toString(36)}${(uid++).toString(36)}${Math.random().toString(36).slice(2, 5)}`;

let clipboard: EdNote[] = [];

export interface RollHandle {
  scrollToBeat: (b: number) => void;
}

interface Props {
  track: EdTrack;
  kit: Piece[] | null; // the rows when the track is a kit
  color: string;
  ghosts: EdNote[];
  bpm: number;
  offset: number;
  beatsPerBar: number;
  totalBeats: number;
  duration: number;
  peaks: [number, number][] | null;
  keyInfo: EdKey;
  snap: number;
  zoom: number;
  inKey: boolean;
  chord: ChordKind;
  playing: boolean;
  getPos: () => number;
  loop: [number, number] | null; // beats
  cuts: [number, number][]; // beats left out of the song
  onBegin: () => void;
  onNotes: (notes: EdNote[]) => void;
  onAudition: (p: number, v?: number) => void;
  onSeek: (beat: number) => void;
  onView: (from: number, to: number) => void;
  onZoom: (z: number) => void;
}

type Drag =
  | { kind: "move"; x0: number; y0: number; b0: number; r0: number; orig: EdNote[]; moved: boolean; hitId: string; wasSelected: boolean }
  | { kind: "resize"; x0: number; b0: number; orig: EdNote[]; moved: boolean }
  | { kind: "empty"; x0: number; y0: number; moved: boolean; additive: boolean; base: Set<string> }
  | { kind: "vel"; ids: string[] | null }
  | { kind: "seek" };

export const PianoRoll = forwardRef<RollHandle, Props>(function PianoRoll(props, ref) {
  const p = props;
  const kit = p.kit;
  const drums = !!kit;
  const rowH = drums ? 24 : 14;
  const KEYS_W = drums ? KEYS_KIT : KEYS_MELODIC;
  const keysRef = useRef(KEYS_W);
  keysRef.current = KEYS_W;
  const rows = kit ? Math.max(1, kit.length) : TOP - BOTTOM + 1;
  const pitchOfRow = useCallback((r: number) => (kit ? kit[r]?.p : TOP - r), [kit]);
  const rowOfPitch = useCallback((pp: number) => (kit ? kit.findIndex((d) => d.p === pp) : TOP - pp), [kit]);

  const box = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 800, h: 420 });
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [band, setBand] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const drag = useRef<Drag | null>(null);
  const lastLen = useRef(1);
  const lastClick = useRef<{ id: string; at: number } | null>(null);
  const propsRef = useRef(p);
  propsRef.current = p;
  const scale = scaleOf(p.keyInfo);

  const fullW = KEYS_W + p.totalBeats * p.zoom;
  const fullH = STRIP + rows * rowH + VEL;

  // ---------------------------------------------------------------- sizing and scrolling
  useLayoutEffect(() => {
    const el = box.current!;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    setSize({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, []);

  // start where the notes are (or the instrument's middle)
  const placed = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (placed.current === p.track.id + (drums ? "d" : "m")) return;
    placed.current = p.track.id + (drums ? "d" : "m");
    const el = box.current!;
    if (drums) {
      el.scrollTop = 0;
      return;
    }
    const ps = p.track.notes.map((n) => n.p);
    const mid = ps.length ? (Math.min(...ps) + Math.max(...ps)) / 2 : 62;
    el.scrollTop = Math.max(0, STRIP + rowOfPitch(Math.round(mid)) * rowH - el.clientHeight / 2);
  }, [p.track.id, drums, p.track.notes, rowOfPitch, rowH]);

  useImperativeHandle(ref, () => ({
    scrollToBeat: (b: number) => {
      const el = box.current;
      if (el) el.scrollLeft = Math.max(0, b * propsRef.current.zoom - 40);
    },
  }), []);

  const [scroll, setScroll] = useState({ x: 0, y: 0 });
  const onScroll = () => {
    const el = box.current!;
    setScroll({ x: el.scrollLeft, y: el.scrollTop });
  };
  useEffect(() => {
    const el = box.current!;
    const from = el.scrollLeft / p.zoom;
    p.onView(from, from + (size.w - KEYS_W) / p.zoom);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scroll.x, size.w, p.zoom]);

  // ctrl/cmd + wheel zooms around the pointer
  useEffect(() => {
    const el = box.current!;
    const wheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      const z = propsRef.current.zoom;
      const nz = Math.min(320, Math.max(8, z * Math.pow(1.0015, -e.deltaY)));
      const rect = el.getBoundingClientRect();
      const bx = (el.scrollLeft + e.clientX - rect.left - keysRef.current) / z;
      propsRef.current.onZoom(nz);
      requestAnimationFrame(() => (el.scrollLeft = Math.max(0, bx * nz - (e.clientX - rect.left - keysRef.current))));
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  // ---------------------------------------------------------------- geometry
  const spb = 60 / p.bpm;
  const xOf = (b: number) => KEYS_W + b * p.zoom - scroll.x;
  const yOfRow = (r: number) => STRIP + r * rowH - scroll.y;
  const beatAt = (x: number) => (x - KEYS_W + scroll.x) / p.zoom;
  const rowAt = (y: number) => Math.floor((y - STRIP + scroll.y) / rowH);
  const snapFloor = (b: number) => Math.floor(b / p.snap + 1e-6) * p.snap;
  const snapRound = (b: number) => Math.round(b / p.snap) * p.snap;
  const noteW = (n: EdNote) => (drums ? Math.max(6, Math.min(n.d, p.snap) * p.zoom) : n.d * p.zoom);

  const hit = (x: number, y: number): EdNote | null => {
    const r = rowAt(y);
    const notes = p.track.notes;
    for (let i = notes.length - 1; i >= 0; i--) {
      const n = notes[i];
      if (rowOfPitch(n.p) !== r) continue;
      const x0 = xOf(n.t);
      if (x >= x0 && x <= x0 + Math.max(noteW(n), 6)) return n;
    }
    return null;
  };

  // ---------------------------------------------------------------- drawing
  const draw = useCallback(() => {
    const c = cv.current;
    if (!c) return;
    const P = propsRef.current;
    const dpr = window.devicePixelRatio || 1;
    const W = size.w;
    const H = size.h;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) {
      c.width = Math.round(W * dpr);
      c.height = Math.round(H * dpr);
    }
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    const gridBottom = H - VEL;
    const b0 = Math.max(0, Math.floor(beatAt(KEYS_W)));
    const b1 = Math.min(P.totalBeats, Math.ceil(beatAt(W)) + 1);

    // rows
    g.save();
    g.beginPath();
    g.rect(KEYS_W, STRIP, W - KEYS_W, gridBottom - STRIP);
    g.clip();
    const r0 = Math.max(0, rowAt(STRIP));
    const r1 = Math.min(rows - 1, rowAt(gridBottom));
    for (let r = r0; r <= r1; r++) {
      const pp = pitchOfRow(r);
      const y = yOfRow(r);
      const inScale = drums || !scale || scale.has(pp % 12);
      const black = !drums && [1, 3, 6, 8, 10].includes(pp % 12);
      g.fillStyle = drums ? (r % 2 ? "rgba(255,255,255,0.025)" : "rgba(255,255,255,0.045)")
        : inScale ? (black ? "rgba(255,255,255,0.035)" : "rgba(255,255,255,0.055)") : "rgba(0,0,0,0.28)";
      g.fillRect(KEYS_W, y, W - KEYS_W, rowH - 1);
      if (!drums && scale && P.keyInfo.tonic != null && pp % 12 === P.keyInfo.tonic) {
        g.fillStyle = "rgba(196,167,231,0.07)";
        g.fillRect(KEYS_W, y, W - KEYS_W, rowH - 1);
      }
    }
    // loop region
    if (P.loop) {
      g.fillStyle = "rgba(156,207,216,0.06)";
      g.fillRect(xOf(P.loop[0]), STRIP, (P.loop[1] - P.loop[0]) * P.zoom, gridBottom - STRIP);
    }
    // cut out of the song (notes there aren't played)
    for (const [ca, cb] of P.cuts) {
      if (cb < b0 || ca > b1) continue;
      g.fillStyle = "rgba(10,8,16,0.5)";
      g.fillRect(xOf(ca), STRIP, (cb - ca) * P.zoom, gridBottom - STRIP);
      g.fillStyle = "rgba(235,111,146,0.8)";
      g.fillRect(xOf(ca), STRIP, (cb - ca) * P.zoom, 2);
    }
    // grid lines
    const sub = P.snap * P.zoom >= 6 ? P.snap : P.zoom >= 24 ? 0.25 : 1;
    for (let b = Math.floor(b0 / sub) * sub; b <= b1; b += sub) {
      const x = Math.round(xOf(b)) + 0.5;
      const bar = Math.abs(b / P.beatsPerBar - Math.round(b / P.beatsPerBar)) < 1e-6;
      const beat = Math.abs(b - Math.round(b)) < 1e-6;
      g.strokeStyle = bar ? "rgba(255,255,255,0.22)" : beat ? "rgba(255,255,255,0.1)" : "rgba(255,255,255,0.04)";
      g.beginPath();
      g.moveTo(x, STRIP);
      g.lineTo(x, gridBottom);
      g.stroke();
    }
    // other tracks, faintly
    g.fillStyle = "rgba(255,255,255,0.07)";
    if (!drums) {
      for (const n of P.ghosts) {
        const r = rowOfPitch(n.p);
        if (r < r0 || r > r1) continue;
        const x = xOf(n.t);
        if (x > W || x + n.d * P.zoom < KEYS_W) continue;
        g.fillRect(x, yOfRow(r) + 2, Math.max(2, n.d * P.zoom - 1), rowH - 5);
      }
    }
    // notes
    for (const n of P.track.notes) {
      const r = rowOfPitch(n.p);
      if (r < r0 || r > r1) continue;
      const x = xOf(n.t);
      const w = Math.max(4, noteW(n) - 1);
      if (x > W || x + w < KEYS_W) continue;
      const y = yOfRow(r) + 1;
      const on = sel.has(n.id);
      g.globalAlpha = 0.45 + 0.55 * n.v;
      g.fillStyle = P.color;
      g.beginPath();
      g.roundRect(x, y, w, rowH - 3, 3);
      g.fill();
      g.globalAlpha = 1;
      if (on) {
        g.strokeStyle = "#fff";
        g.lineWidth = 1.5;
        g.stroke();
        g.lineWidth = 1;
      }
      if (w > 30 && rowH >= 14 && !drums) {
        g.fillStyle = "rgba(10,10,20,0.75)";
        g.font = "9px Inter, sans-serif";
        g.fillText(noteName(n.p), x + 3, y + rowH - 6);
      }
    }
    g.restore();

    // the beat strip: waveform and bar numbers
    g.fillStyle = "#12141d";
    g.fillRect(0, 0, W, STRIP);
    g.save();
    g.beginPath();
    g.rect(KEYS_W, 0, W - KEYS_W, STRIP);
    g.clip();
    if (P.peaks && P.peaks.length) {
      const n = P.peaks.length;
      g.fillStyle = "rgba(156,207,216,0.45)";
      for (let x = KEYS_W; x < W; x += 1) {
        const sec = P.offset + beatAt(x) * spb;
        const sec2 = P.offset + beatAt(x + 1) * spb;
        if (sec < 0 || sec > P.duration) continue;
        const i0 = Math.floor((sec / P.duration) * n);
        const i1 = Math.max(i0 + 1, Math.floor((sec2 / P.duration) * n));
        let lo = 0;
        let hi = 0;
        for (let i = i0; i < Math.min(i1, n); i++) {
          lo = Math.min(lo, P.peaks[i][0]);
          hi = Math.max(hi, P.peaks[i][1]);
        }
        const mid = STRIP / 2 + 4;
        g.fillRect(x, mid - hi * 13, 1, Math.max(1, (hi - lo) * 13));
      }
    }
    g.fillStyle = "rgba(230,227,238,0.75)";
    g.font = "10px Inter, sans-serif";
    const barPx = P.beatsPerBar * P.zoom;
    const every = barPx >= 40 ? 1 : barPx >= 18 ? 2 : barPx >= 8 ? 4 : 8;
    for (let bar = Math.floor(b0 / P.beatsPerBar); bar * P.beatsPerBar <= b1; bar++) {
      if (bar % every) continue;
      const x = xOf(bar * P.beatsPerBar);
      g.fillRect(x, 0, 1, 7);
      g.fillText(String(bar + 1), x + 3, 9);
    }
    g.restore();

    // velocity lane
    g.fillStyle = "#10121a";
    g.fillRect(0, gridBottom, W, VEL);
    g.strokeStyle = "rgba(255,255,255,0.1)";
    g.beginPath();
    g.moveTo(0, gridBottom + 0.5);
    g.lineTo(W, gridBottom + 0.5);
    g.stroke();
    g.save();
    g.beginPath();
    g.rect(KEYS_W, gridBottom, W - KEYS_W, VEL);
    g.clip();
    for (const n of P.track.notes) {
      const x = xOf(n.t);
      if (x < KEYS_W - 4 || x > W) continue;
      const h = (VEL - 10) * n.v;
      g.fillStyle = sel.has(n.id) ? "#fff" : P.color;
      g.globalAlpha = sel.size && !sel.has(n.id) ? 0.35 : 0.85;
      g.fillRect(x, H - 4 - h, 3, h);
      g.beginPath();
      g.arc(x + 1.5, H - 4 - h, 2.5, 0, Math.PI * 2);
      g.fill();
    }
    g.globalAlpha = 1;
    g.restore();

    // keys column
    g.fillStyle = "#151824";
    g.fillRect(0, STRIP, KEYS_W, gridBottom - STRIP);
    g.save();
    g.beginPath();
    g.rect(0, STRIP, KEYS_W, gridBottom - STRIP);
    g.clip();
    g.font = drums ? "11px Inter, sans-serif" : "9.5px Inter, sans-serif";
    for (let r = r0; r <= r1; r++) {
      const pp = pitchOfRow(r);
      const y = yOfRow(r);
      if (drums) {
        g.fillStyle = r % 2 ? "#1a1d2a" : "#1e2131";
        g.fillRect(0, y, KEYS_W, rowH - 1);
        g.fillStyle = "rgba(230,227,238,0.85)";
        if (kit![r]) {
          let name = kit![r].name;
          while (name.length > 3 && g.measureText(name).width > KEYS_W - 8) name = name.slice(0, -2) + "…";
          g.fillText(name, 5, y + rowH / 2 + 3.5);
        }
        continue;
      }
      const black = [1, 3, 6, 8, 10].includes(pp % 12);
      g.fillStyle = black ? "#252838" : "#d9d6e2";
      g.fillRect(0, y, KEYS_W - 1, rowH - 1);
      if (pp % 12 === 0 || (scale && P.keyInfo.tonic === pp % 12)) {
        g.fillStyle = black ? "#e6e3ee" : "#2a2438";
        g.fillText(noteName(pp), 5, y + rowH - 4);
      }
    }
    g.restore();
    g.fillStyle = "#12141d";
    g.fillRect(0, 0, KEYS_W, STRIP);
    g.fillRect(0, gridBottom, KEYS_W, VEL);
    g.fillStyle = "rgba(154,150,171,0.9)";
    g.font = "9.5px Inter, sans-serif";
    g.fillText("Beat", 6, 20);
    g.fillText("Velocity", 6, gridBottom + 16);

    // rubber band
    if (band) {
      g.strokeStyle = "rgba(196,167,231,0.9)";
      g.fillStyle = "rgba(196,167,231,0.12)";
      const x = Math.min(band.x0, band.x1);
      const y = Math.min(band.y0, band.y1);
      g.fillRect(x, y, Math.abs(band.x1 - band.x0), Math.abs(band.y1 - band.y0));
      g.strokeRect(x + 0.5, y + 0.5, Math.abs(band.x1 - band.x0), Math.abs(band.y1 - band.y0));
    }

    // playhead
    const pos = (P.getPos() - P.offset) / spb;
    const px = xOf(pos);
    if (px >= KEYS_W && px <= W) {
      g.fillStyle = "#f6c177";
      g.fillRect(Math.round(px), 0, 1.5, H);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size, scroll, sel, band, p.track, p.ghosts, p.zoom, p.snap, p.peaks, p.loop, p.cuts, p.keyInfo, p.bpm, p.offset, p.color, drums]);

  useEffect(() => draw(), [draw]);
  useEffect(() => {
    if (!p.playing) {
      draw();
      return;
    }
    let raf = 0;
    const loop = () => {
      // keep the playhead in view
      const el = box.current;
      const P = propsRef.current;
      if (el && !drag.current) {
        const b = (P.getPos() - P.offset) / (60 / P.bpm);
        const x = b * P.zoom;
        const visible = el.clientWidth - keysRef.current;
        if (x < el.scrollLeft || x > el.scrollLeft + visible - 20) el.scrollLeft = Math.max(0, x - 30);
      }
      draw();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [p.playing, draw]);

  // a different track: nothing selected
  useEffect(() => setSel(new Set()), [p.track.id]);

  // ---------------------------------------------------------------- editing
  const setNotes = (notes: EdNote[]) => p.onNotes(notes);

  const pointer = (e: React.PointerEvent) => {
    const r = cv.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  const onDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    box.current?.focus({ preventScroll: true });
    const { x, y } = pointer(e);
    const H = size.h;
    if (y < STRIP) {
      if (x >= KEYS_W) {
        drag.current = { kind: "seek" };
        p.onSeek(Math.max(0, beatAt(x)));
      }
      return;
    }
    if (y > H - VEL) {
      const near = p.track.notes.filter((n) => Math.abs(xOf(n.t) - x) <= 5);
      if (!near.length) return;
      p.onBegin();
      const ids = near.some((n) => sel.has(n.id)) ? [...sel] : [near[0].id];
      drag.current = { kind: "vel", ids };
      velAt(y, ids);
      return;
    }
    if (x < KEYS_W) {
      const pp = pitchOfRow(rowAt(y));
      if (pp != null) p.onAudition(pp);
      return;
    }
    const n = hit(x, y);
    if (n) {
      const wasSelected = sel.has(n.id);
      let next = sel;
      if (e.shiftKey) {
        next = new Set(sel);
        if (wasSelected) next.delete(n.id);
        else next.add(n.id);
      } else if (!wasSelected) next = new Set([n.id]);
      setSel(next);
      const moving = p.track.notes.filter((m) => next.has(m.id));
      p.onBegin();
      const right = xOf(n.t) + noteW(n);
      if (!drums && x > right - 7 && noteW(n) > 12) {
        drag.current = { kind: "resize", x0: x, b0: beatAt(x), orig: moving.map((m) => ({ ...m })), moved: false };
      } else {
        drag.current = {
          kind: "move", x0: x, y0: y, b0: beatAt(x), r0: rowAt(y), orig: moving.map((m) => ({ ...m })), moved: false,
          hitId: n.id, wasSelected,
        };
        p.onAudition(n.p, n.v);
      }
      return;
    }
    drag.current = { kind: "empty", x0: x, y0: y, moved: false, additive: e.shiftKey, base: e.shiftKey ? new Set(sel) : new Set() };
  };

  const velAt = (y: number, ids: string[]) => {
    const v = Math.min(1, Math.max(0.05, (size.h - 4 - y) / (VEL - 10)));
    const set = new Set(ids);
    setNotes(p.track.notes.map((n) => (set.has(n.id) ? { ...n, v: Math.round(v * 100) / 100 } : n)));
  };

  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    const { x, y } = pointer(e);
    const cvEl = cv.current!;
    if (!d) {
      // cursor hints
      const n = y > STRIP && y < size.h - VEL && x > KEYS_W ? hit(x, y) : null;
      cvEl.style.cursor = n ? (!drums && x > xOf(n.t) + noteW(n) - 7 && noteW(n) > 12 ? "ew-resize" : "grab")
        : y < STRIP ? "pointer" : "crosshair";
      return;
    }
    if (d.kind === "seek") {
      p.onSeek(Math.max(0, beatAt(x)));
    } else if (d.kind === "vel") {
      if (d.ids) velAt(y, d.ids);
    } else if (d.kind === "move") {
      if (!d.moved && Math.hypot(x - d.x0, y - d.y0) < 4) return;
      d.moved = true;
      const dt = snapRound(beatAt(x) - d.b0);
      const dr = rowAt(y) - d.r0;
      const ids = new Set(d.orig.map((n) => n.id));
      const minT = Math.min(...d.orig.map((n) => n.t));
      const tShift = Math.max(-minT, dt);
      const moved = d.orig.map((n) => {
        let r = rowOfPitch(n.p) + dr;
        r = Math.max(0, Math.min(rows - 1, r));
        let pp = pitchOfRow(r);
        if (!drums && p.inKey) pp = toKey(pp, scale);
        return { ...n, t: Math.max(0, n.t + tShift), p: pp };
      });
      const before = d.orig.find((n) => n.id === d.hitId);
      const after = moved.find((n) => n.id === d.hitId);
      if (before && after && after.p !== (p.track.notes.find((n) => n.id === d.hitId)?.p ?? before.p)) p.onAudition(after.p, after.v);
      setNotes([...p.track.notes.filter((n) => !ids.has(n.id)), ...moved]);
    } else if (d.kind === "resize") {
      d.moved = true;
      const dd = snapRound(beatAt(x) - d.b0);
      const ids = new Set(d.orig.map((n) => n.id));
      const resized = d.orig.map((n) => ({ ...n, d: Math.max(p.snap, Math.max(1 / 32, n.d + dd)) }));
      if (resized.length === 1) lastLen.current = resized[0].d;
      setNotes([...p.track.notes.filter((n) => !ids.has(n.id)), ...resized]);
    } else if (d.kind === "empty") {
      if (!d.moved && Math.hypot(x - d.x0, y - d.y0) < 4) return;
      d.moved = true;
      setBand({ x0: d.x0, y0: d.y0, x1: x, y1: y });
      const ba = beatAt(Math.min(d.x0, x));
      const bb = beatAt(Math.max(d.x0, x));
      const ra = rowAt(Math.min(d.y0, y));
      const rb = rowAt(Math.max(d.y0, y));
      const next = new Set(d.base);
      for (const n of p.track.notes) {
        const r = rowOfPitch(n.p);
        if (r >= ra && r <= rb && n.t + Math.max(n.d, 1 / 16) > ba && n.t < bb) next.add(n.id);
      }
      setSel(next);
    }
  };

  const onUp = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    setBand(null);
    if (!d) return;
    const { x, y } = pointer(e);
    if (d.kind === "move" && !d.moved) {
      const now = performance.now();
      const dbl = lastClick.current && lastClick.current.id === d.hitId && now - lastClick.current.at < 320;
      lastClick.current = { id: d.hitId, at: now };
      // drum grid: a click on a hit removes it; piano roll: a double click does
      if ((drums && d.wasSelected) || dbl) {
        setNotes(p.track.notes.filter((n) => n.id !== d.hitId));
        setSel(new Set());
        lastClick.current = null;
      } else if (!e.shiftKey) setSel(new Set([d.hitId]));
      return;
    }
    if (d.kind === "move" && d.orig.length === 1) lastLen.current = d.orig[0].d;
    if (d.kind === "empty" && !d.moved) {
      const r = rowAt(y);
      if (r < 0 || r >= rows) return;
      const t = Math.max(0, snapFloor(beatAt(x)));
      if (t >= p.totalBeats) return;
      let root = pitchOfRow(r);
      if (root == null) return; // a kit with no sounds yet
      if (!drums && p.inKey) root = toKey(root, scale);
      const ps = drums ? [root] : chordOf(root, p.chord, scale).filter((q) => q <= 127);
      const len = drums ? p.snap : Math.max(p.snap, lastLen.current);
      const added = ps.map((q) => ({ id: newId(), t, d: len, p: q, v: 0.8 }));
      p.onBegin();
      setNotes([...p.track.notes, ...added]);
      setSel(new Set(added.map((n) => n.id)));
      added.forEach((n) => p.onAudition(n.p));
    }
  };

  const onContext = (e: React.MouseEvent) => {
    e.preventDefault();
    const r = cv.current!.getBoundingClientRect();
    const n = hit(e.clientX - r.left, e.clientY - r.top);
    if (n) {
      p.onBegin();
      setNotes(p.track.notes.filter((m) => m.id !== n.id));
    }
  };

  const onKey = (e: React.KeyboardEvent) => {
    const mod = e.metaKey || e.ctrlKey;
    const chosen = p.track.notes.filter((n) => sel.has(n.id));
    if ((e.key === "Delete" || e.key === "Backspace") && chosen.length) {
      e.preventDefault();
      p.onBegin();
      setNotes(p.track.notes.filter((n) => !sel.has(n.id)));
      setSel(new Set());
    } else if (mod && e.key.toLowerCase() === "a") {
      e.preventDefault();
      setSel(new Set(p.track.notes.map((n) => n.id)));
    } else if (e.key === "Escape") {
      setSel(new Set());
    } else if (mod && e.key.toLowerCase() === "c" && chosen.length) {
      e.preventDefault();
      clipboard = chosen.map((n) => ({ ...n }));
    } else if (mod && e.key.toLowerCase() === "v" && clipboard.length) {
      e.preventDefault();
      const at = Math.max(0, snapRound((p.getPos() - p.offset) / spb));
      const t0 = Math.min(...clipboard.map((n) => n.t));
      const added = clipboard.map((n) => ({ ...n, id: newId(), t: at + n.t - t0 }));
      p.onBegin();
      setNotes([...p.track.notes, ...added]);
      setSel(new Set(added.map((n) => n.id)));
    } else if (mod && e.key.toLowerCase() === "d" && chosen.length) {
      // duplicate right after the selection, to the next bar line if the selection fills whole bars
      e.preventDefault();
      const t0 = Math.min(...chosen.map((n) => n.t));
      const t1 = Math.max(...chosen.map((n) => n.t + n.d));
      const bar = p.beatsPerBar;
      let span = Math.ceil((t1 - t0) / p.snap - 1e-6) * p.snap;
      if (span > bar / 2) span = Math.ceil(span / bar - 1e-6) * bar;
      const added = chosen.map((n) => ({ ...n, id: newId(), t: n.t + span }));
      p.onBegin();
      setNotes([...p.track.notes, ...added]);
      setSel(new Set(added.map((n) => n.id)));
    } else if (e.key.startsWith("Arrow") && chosen.length) {
      e.preventDefault();
      p.onBegin();
      const up = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
      const right = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      const ids = new Set(chosen.map((n) => n.id));
      setNotes(p.track.notes.map((n) => {
        if (!ids.has(n.id)) return n;
        let pp = n.p;
        if (up && !drums) pp = Math.max(0, Math.min(127, n.p + up * (e.shiftKey ? 12 : 1)));
        if (up && drums) {
          const r = Math.max(0, Math.min(rows - 1, rowOfPitch(n.p) - up));
          pp = pitchOfRow(r);
        }
        return { ...n, p: pp, t: Math.max(0, n.t + right * p.snap) };
      }));
    }
  };

  return (
    <div className="roll" ref={box} onScroll={onScroll} tabIndex={0} onKeyDown={onKey} style={{ maxHeight: fullH + 2 }}>
      <div style={{ width: fullW, height: fullH, position: "relative" }}>
        <canvas
          ref={cv}
          style={{ position: "sticky", left: 0, top: 0, width: size.w, height: size.h, display: "block" }}
          onPointerDown={onDown}
          onPointerMove={onMove}
          onPointerUp={onUp}
          onContextMenu={onContext}
        />
      </div>
    </div>
  );
});
