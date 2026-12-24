/**
 * "Write a part for me": a whole-song part for one instrument that follows the beat's own chords (found by
 * listening, bar by bar), its tempo and its sections (quiet bars get less, the loud parts get the most).
 * Same seed, same part: repeats of a section get the same notes, the way a player repeats a hook.
 */
import type { EdKey, EdNote, EdPart, EdStyle } from "../types";
import { newId } from "../components/editor/PianoRoll";
import { drumPattern, roleMap, groovable } from "./patterns";
import type { InstrumentInfo, Piece } from "./library";

export type PartRole = "chords" | "pad" | "bass" | "arp" | "melody" | "drums" | "accents";
export type Feel = "simple" | "normal" | "busy";

export const ROLES: { v: PartRole; label: string; hint: string }[] = [
  { v: "chords", label: "Chords", hint: "Plays the song's chords in a rhythm" },
  { v: "pad", label: "Pad", hint: "Long held chords under everything" },
  { v: "bass", label: "Bass line", hint: "Low notes on the chords' roots" },
  { v: "arp", label: "Arpeggio", hint: "The chord's notes one after another" },
  { v: "melody", label: "Melody", hint: "A tune in the loud parts, repeated like a hook" },
  { v: "drums", label: "Drums", hint: "A groove for the tempo, with fills before new parts" },
  { v: "accents", label: "Accents", hint: "A hit at the start of each part" },
];

export interface HarmonyBar { bar: number; root: number | null; minor: boolean; energy: number; busy: number }

export interface PartContext {
  bars: HarmonyBar[];
  parts: EdPart[] | null;
  key: EdKey;
  bpm: number;
  beatsPerBar: number;
}

/** What an instrument most naturally plays. */
export function defaultRole(inst: InstrumentInfo | undefined, id: string): PartRole {
  if (!inst) return id === "kit-custom" ? "accents" : "melody";
  const g = inst.group;
  if (inst.kit) return groovable(inst.pieces ?? []) ? "drums" : "accents";
  if (g === "Bass") return "bass";
  if (g === "Voices" || /pad/.test(id) || id === "strings" || id === "choir-aah" || id === "choir-ooh") return "pad";
  if (g === "Strings & orchestra") return id === "pizzicato" || id === "orch-hit" || id === "string-stabs" || id === "timpani" ? "accents" : "pad";
  if (g === "Winds & brass" || /lead/.test(id) || id === "sitar") return "melody";
  if (g === "Mallets & bells" || g === "Found sounds" || id === "pluck" || id === "harp" || id === "kalimba" || /chip/.test(id)) return "arp";
  if (g === "FX") return "accents";
  return "chords"; // keys, guitars, other synths
}

/** The roles that make sense for an instrument. */
export function rolesFor(inst: InstrumentInfo | undefined, id: string): PartRole[] {
  if (id === "kit-custom") return ["accents"];
  if (inst?.kit) return groovable(inst.pieces ?? []) ? ["drums", "accents"] : ["accents"];
  if (inst?.group === "Bass") return ["bass", "melody", "accents"];
  return ["chords", "pad", "bass", "arp", "melody", "accents"];
}

/** Sound settings that suit the role (on top of the instrument's own). */
export function styleForRole(role: PartRole, s: EdStyle): EdStyle {
  const out = { ...s, play: s.play === "strum" && (role === "chords" || role === "pad") ? "strum" as const : "written" as const, humanize: 0.25 };
  if (role === "pad") Object.assign(out, { attack: Math.max(s.attack, 0.45), reverb: Math.max(s.reverb, 0.35), length: 1 });
  if (role === "melody") Object.assign(out, { reverb: Math.max(s.reverb, 0.2), echo: Math.max(s.echo, 0.12) });
  if (role === "arp") Object.assign(out, { echo: Math.max(s.echo, 0.15), length: 0.9 });
  if (role === "bass") Object.assign(out, { reverb: 0, length: 0.95 });
  return out;
}

/** How loud the new track starts, so it sits under the beat instead of on top of it. */
export const gainForRole = (r: PartRole) => ({ chords: 0.6, pad: 0.55, bass: 0.75, arp: 0.5, melody: 0.65, drums: 0.7, accents: 0.6 }[r]);

// ----------------------------------------------------------------- helpers
function rng(seed: number) {
  let s = (seed >>> 0) || 1;
  return () => {
    s ^= s << 13; s >>>= 0;
    s ^= s >> 17;
    s ^= s << 5; s >>>= 0;
    return s / 4294967296;
  };
}
const hash = (...xs: (string | number)[]) => {
  let h = 2166136261;
  for (const c of xs.join("|")) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return h >>> 0;
};
const pick = <T,>(r: () => number, xs: T[]) => xs[Math.floor(r() * xs.length) % xs.length];
const clampTo = (p: number, lo: number, hi: number) => {
  while (p < lo) p += 12;
  while (p > hi) p -= 12;
  return p;
};
const STEPS_MAJ = [0, 2, 4, 5, 7, 9, 11];
const STEPS_MIN = [0, 2, 3, 5, 7, 8, 10];

interface Chord { root: number; minor: boolean }

/** The chord for every bar: the beat's own, or the key's chords where the beat has none. */
function chordsOf(ctx: PartContext): Map<number, Chord> {
  const out = new Map<number, Chord>();
  const tonic = ctx.key.tonic ?? 9;
  const minor = ctx.key.tonic == null ? true : ctx.key.mode === "minor";
  const fallback = minor ? [[0, true], [8, false], [3, false], [10, false]] : [[0, false], [7, false], [9, true], [5, false]];
  let last: Chord | null = null;
  for (const b of ctx.bars) {
    if (b.root != null) last = { root: b.root, minor: b.minor };
    const f = fallback[((b.bar % 4) + 4) % 4] as [number, boolean];
    out.set(b.bar, last ?? { root: (tonic + f[0]) % 12, minor: f[1] });
  }
  if (!ctx.bars.some((b) => b.root != null)) {
    for (const b of ctx.bars) {
      const f = fallback[((Math.floor(b.bar) % 4) + 4) % 4] as [number, boolean];
      out.set(b.bar, { root: (tonic + f[0]) % 12, minor: f[1] });
    }
  }
  return out;
}
const tones = (c: Chord) => [c.root, (c.root + (c.minor ? 3 : 4)) % 12, (c.root + 7) % 12];
function scaleSet(ctx: PartContext, c: Chord): number[] {
  if (ctx.key.tonic != null && ctx.key.mode) return (ctx.key.mode === "minor" ? STEPS_MIN : STEPS_MAJ).map((s) => (s + ctx.key.tonic!) % 12);
  return (c.minor ? STEPS_MIN : STEPS_MAJ).map((s) => (s + c.root) % 12);
}

/** The part each bar belongs to ("A", "B", "Intro"...) and where parts change. */
function sections(ctx: PartContext) {
  const bpb = ctx.beatsPerBar;
  const label = (bar: number) => ctx.parts?.find((p) => bar * bpb >= p.a - 1e-6 && bar * bpb < p.b - 1e-6)?.label ?? "A";
  const partStart = (bar: number) => !!ctx.parts?.some((p) => Math.abs(p.a - bar * bpb) < 1e-6) || bar === ctx.bars[0]?.bar;
  const partEnd = (bar: number) => !!ctx.parts?.some((p) => Math.abs(p.b - (bar + 1) * bpb) < 1e-6);
  const startOf = (bar: number) => {
    const p = ctx.parts?.find((x) => bar * bpb >= x.a - 1e-6 && bar * bpb < x.b - 1e-6);
    return p ? Math.round(p.a / bpb) : ctx.bars[0]?.bar ?? 0;
  };
  return { label, partStart, partEnd, startOf };
}
type Level = "low" | "mid" | "high";
const level = (e: number): Level => (e < 0.12 ? "low" : e > 0.65 ? "high" : "mid");

// ----------------------------------------------------------------- the parts
/** A whole-song part. `range` is the instrument's playable range (MIDI). */
export function makePart(role: PartRole, ctx: PartContext, range: [number, number], seed: number, feel: Feel,
  pieces: Piece[] | null = null): EdNote[] {
  ctx = { ...ctx, bars: ctx.bars.filter((b) => b.bar >= 0) }; // nothing before bar 1 (a pickup is the beat's own)
  const bpb = ctx.beatsPerBar;
  const chords = chordsOf(ctx);
  const sec = sections(ctx);
  // how much to play in a bar: the intro and outro, and near-silent bars, get the least
  const lvl = (b: HarmonyBar): Level => {
    const lab = sec.label(b.bar);
    return lab === "Intro" || lab === "Outro" ? (b.energy > 0.65 ? "mid" : "low") : level(b.energy);
  };
  const fast = ctx.bpm >= 125; // half-time feel: fewer notes per bar
  const notes: EdNote[] = [];
  const add = (t: number, d: number, p: number, v: number) =>
    notes.push({ id: newId(), t: Math.round(t * 1000) / 1000, d: Math.max(0.05, Math.round(d * 1000) / 1000), p, v: Math.min(1, Math.max(0.05, v)) });
  const [lo, hi] = range;
  const mid = (lo + hi) / 2;
  const highs = ctx.bars.filter((b) => b.energy > 0.65).length;
  const vel = (b: HarmonyBar, base: number) => base * (0.78 + 0.3 * b.energy);
  const within = (xs: [number, number][]) => xs.filter(([t]) => t < bpb - 1e-6).map(([t, d]) => [t, Math.min(d, bpb - t)] as [number, number]);

  if (role === "drums") {
    const id = ctx.bpm >= 130 ? "trap" : ctx.bpm >= 115 ? "four" : ctx.bpm >= 80 && ctx.bpm <= 100 ? "boombap" : "basic";
    const map = pieces ? roleMap(pieces) : (gm: number) => gm;
    const snare = map(38) ?? map(39);
    for (const b of ctx.bars) {
      const lv = lvl(b);
      if (lv === "low" && feel !== "busy") continue;
      const pat = feel === "simple" || lv === "low" ? (id === "trap" ? "basic" : id) : id;
      const groove = drumPattern(pat === "basic" && feel === "simple" ? "basic" : pat, b.bar * bpb, 1, bpb, map);
      for (const n of groove) {
        if (feel === "simple" && map(42) != null && n.p === map(42) && (n.t % 1) > 0.01) continue; // hats on the beat only
        add(n.t, n.d, n.p, n.v * (0.85 + 0.2 * b.energy));
      }
      if (snare != null && sec.partEnd(b.bar) && feel !== "simple") {
        const from = bpb - 1;
        for (let k = 0; k < 4; k++) add(b.bar * bpb + from + k / 4, 0.25, snare, 0.5 + k * 0.12);
      }
    }
    return notes;
  }

  if (role === "accents") {
    const p = pieces?.length ? pieces[0].p : clampTo(60, lo, hi);
    for (const b of ctx.bars) {
      if (!sec.partStart(b.bar) && !(feel === "busy" && lvl(b) === "high" && (b.bar - sec.startOf(b.bar)) % 4 === 0)) continue;
      const c = chords.get(b.bar)!;
      const pitch = pieces?.length ? p : clampTo(c.root + 60, Math.max(lo, mid - 8), Math.min(hi, mid + 8));
      add(b.bar * bpb, pieces?.length ? 1 : bpb, pitch, vel(b, 0.85));
      if (!pieces?.length && feel !== "simple") add(b.bar * bpb, bpb, clampTo(pitch + 12, lo, hi), vel(b, 0.6));
    }
    return notes;
  }

  if (role === "bass") {
    const bottom = Math.max(lo, 28), top = Math.max(bottom + 11, Math.min(hi, 52)); // a whole octave, even on a high instrument
    const pats: Record<Feel, [number, number, number][][]> = { // [beat, length, which: 0 root, 1 fifth, 2 octave]
      simple: [[[0, bpb, 0]], [[0, 2.5, 0], [2.5, 1.5, 0]]],
      normal: fast ? [[[0, 1.5, 0], [1.5, 1, 0], [3, 1, 2]], [[0, 2, 0], [2.5, 1.5, 1]]]
        : [[[0, 0.75, 0], [0.75, 0.75, 0], [1.5, 1, 1], [3, 1, 0]], [[0, 1.5, 0], [2, 1, 0], [3, 0.5, 2], [3.5, 0.5, 1]]],
      busy: fast ? [[[0, 0.75, 0], [0.75, 0.75, 0], [1.5, 0.5, 2], [2, 1, 0], [3, 0.5, 1], [3.5, 0.5, 0]]]
        : [[[0, 0.5, 0], [0.5, 0.5, 2], [1, 0.5, 0], [1.5, 0.5, 1], [2, 0.5, 0], [2.5, 0.5, 2], [3, 0.5, 1], [3.5, 0.5, 0]]],
    };
    const r = rng(hash(seed, "bass"));
    const choice = pick(r, pats[feel]);
    for (const b of ctx.bars) {
      const lv = lvl(b);
      const c = chords.get(b.bar)!;
      const root = clampTo(c.root + 36, bottom, top);
      const pat = lv === "low" ? pats.simple[0] : choice;
      for (const [t, d0, w] of pat) {
        if (t >= bpb - 1e-6) continue;
        const d = Math.min(d0, bpb - t);
        const p = w === 0 ? root : w === 1 ? (root + 7 <= top ? root + 7 : root - 5) : (root + 12 <= hi ? root + 12 : root);
        add(b.bar * bpb + t, d * 0.95, p, vel(b, t === 0 ? 0.9 : 0.75));
      }
    }
    return notes;
  }

  if (role === "chords" || role === "pad") {
    const center = Math.max(lo + 7, Math.min(hi - 9, role === "pad" ? 62 : 60));
    const pats: Record<Feel, [number, number][][]> = {
      simple: [[[0, bpb]]],
      normal: fast ? [[[0, 2.5], [2.5, 1.5]], [[0, 1.5], [1.5, 2.5]]] : [[[0, 1.5], [1.5, 1], [2.5, 1.5]], [[0, 2], [2, 2]], [[0, 0.75], [0.75, 1.25], [2, 2]]],
      busy: fast ? [[[0, 0.75], [0.75, 0.75], [1.5, 1], [3, 1]], [[0.5, 0.4], [1.5, 0.4], [2.5, 0.4], [3.5, 0.4]]]
        : [[[0, 0.5], [0.75, 0.5], [1.5, 0.5], [2, 0.5], [2.75, 0.5], [3.5, 0.5]], [[0.5, 0.3], [1.5, 0.3], [2.5, 0.3], [3.5, 0.3]]],
    };
    const r = rng(hash(seed, role));
    const choice = role === "pad" ? pats.simple[0] : pick(r, pats[feel]);
    let prev: number[] | null = null;
    for (const b of ctx.bars) {
      const lv = lvl(b);
      if (b.root == null && ctx.bars.some((x) => x.root != null) && lv === "low") continue;
      const c = chords.get(b.bar)!;
      // the inversion closest to the last chord: smooth, like a pianist's left hand
      const pcs = tones(c);
      let best: number[] = [], cost = Infinity;
      for (let inv = 0; inv < 3; inv++) {
        const order = [...pcs.slice(inv), ...pcs.slice(0, inv)];
        let base = clampTo(order[0] + 60, center - 7, center + 5);
        const v = order.map((pc, k) => {
          let p = base;
          if (k) { p = base + ((pc - base) % 12 + 12) % 12; base = p; }
          return p;
        });
        const ref = prev ?? [center - 4, center, center + 3];
        const cst = v.reduce((a, p, k) => a + Math.abs(p - (ref[k] ?? ref[ref.length - 1])), 0);
        if (cst < cost && v[v.length - 1] <= hi && v[0] >= lo) { cost = cst; best = v; }
      }
      if (!best.length) continue;
      prev = best;
      const pat = role === "pad" ? (lv === "high" || feel === "busy" ? [[0, bpb / 2], [bpb / 2, bpb / 2]] as [number, number][] : [[0, bpb]] as [number, number][])
        : lv === "low" ? [[0, bpb]] as [number, number][] : within(choice);
      const voicing = role === "pad" && lv === "high" && best[0] - 12 >= lo ? [best[0] - 12, ...best] : best;
      for (const [t, d] of pat) for (const p of voicing) add(b.bar * bpb + t, d * (role === "pad" ? 1.02 : 0.92), p, vel(b, role === "pad" ? 0.55 : 0.68));
    }
    return notes;
  }

  if (role === "arp") {
    const rate = feel === "busy" && ctx.bpm < 135 ? 0.25 : feel === "simple" ? 1 : 0.5;
    const shapes = [[0, 1, 2, 3], [0, 1, 2, 1], [0, 2, 1, 3], [3, 2, 1, 0], [0, 2, 3, 1]];
    const r = rng(hash(seed, "arp"));
    const shape = pick(r, shapes);
    const base = Math.max(lo, Math.min(hi - 14, 62));
    for (const b of ctx.bars) {
      const lv = lvl(b);
      if (lv === "low" && feel === "simple") continue;
      const c = chords.get(b.bar)!;
      const pcs = tones(c);
      const ladder = [...pcs.map((pc) => clampTo(pc + 60, base, base + 11)).sort((a, z) => a - z)];
      ladder.push(ladder[0] + 12);
      const steps = Math.round(bpb / (lv === "low" ? 1 : rate));
      const dt = bpb / steps;
      for (let k = 0; k < steps; k++) {
        const p = ladder[shape[k % shape.length] % ladder.length];
        if (p > hi) continue;
        add(b.bar * bpb + k * dt, dt * 0.9, p, vel(b, k % 2 ? 0.5 : 0.62));
      }
    }
    return notes;
  }

  // melody: a 4-bar phrase per section (repeated sections repeat it), only where the song is loud enough
  const cells: [number, number][][] = feel === "simple"
    ? [[[0, 1.5], [2, 2]], [[0, 1], [1, 1], [2, 2]], [[0.5, 1.5], [2, 2]]]
    : feel === "busy"
      ? [[[0, 0.5], [0.5, 0.5], [1, 1], [2, 0.5], [2.5, 0.5], [3, 1]], [[0, 0.75], [0.75, 0.75], [1.5, 0.5], [2, 1], [3, 0.5], [3.5, 0.5]]]
      : [[[0, 1], [1, 0.5], [1.5, 1.5], [3, 1]], [[0, 0.5], [0.5, 1], [1.5, 0.5], [2, 2]], [[0.5, 0.5], [1, 1], [2, 0.5], [2.5, 1.5]]];
  const center = Math.max(lo + 5, Math.min(hi - 7, 69));
  const playHere = (b: HarmonyBar) => {
    const lv = lvl(b);
    return highs >= 4 ? lv === "high" || (feel === "busy" && lv === "mid") : lv !== "low";
  };
  for (const b of ctx.bars) {
    if (!playHere(b)) continue;
    const lab = sec.label(b.bar);
    const k = ((b.bar - sec.startOf(b.bar)) % 8 + 8) % 8; // place in an 8-bar phrase (4 + answer)
    const pr = rng(hash(seed, "mel", lab, Math.floor(k / 4) % 2 ? "b" : "a"));
    const cellA = pick(pr, cells), cellB = pick(pr, cells);
    const kk = k % 4;
    const cell = kk === 3 ? [[0, 1], [1, bpb - 1]] as [number, number][] : kk === 1 ? cellB : cellA; // bar 4 resolves
    const c = chords.get(b.bar)!;
    const sc = scaleSet(ctx, c);
    const chordPcs = tones(c);
    const r = rng(hash(seed, "pitch", lab, k));
    let deg = Math.floor(r() * 3) * 2; // start on a chord-ish degree
    const toPitch = (d: number) => {
      const oct = Math.floor(d / 7);
      const pc = sc[((d % 7) + 7) % 7];
      return clampTo(pc + 60 + oct * 12, center - 7, center + 9);
    };
    const nearestChordTone = (p: number) => {
      let best = p, dist = 99;
      for (let q = p - 6; q <= p + 6; q++) if (chordPcs.includes(((q % 12) + 12) % 12) && Math.abs(q - p) < dist) { best = q; dist = Math.abs(q - p); }
      return best;
    };
    for (const [t, d] of within(cell)) {
      deg += pick(r, [-1, 1, 1, -2, 2, 0, -1, 3]);
      let p = toPitch(deg);
      if (t % 2 === 0 || kk === 3) p = nearestChordTone(p); // strong beats sit on the chord
      if (p < lo || p > hi) p = clampTo(p, lo, hi);
      add(b.bar * bpb + t, d * 0.9, p, vel(b, t === 0 ? 0.8 : 0.68));
    }
  }
  return notes;
}

/** Where to start listening: two bars before the first loud part (the hook), or the start. */
export function auditionStart(ctx: PartContext): number {
  const first = ctx.bars.find((b) => level(b.energy) === "high");
  const bar = first ? Math.max(ctx.bars[0]?.bar ?? 0, first.bar - 2) : 0;
  return Math.max(0, bar) * ctx.beatsPerBar;
}
