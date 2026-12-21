/** Ready-made starting points: drum grooves and chord progressions in the song's key. */
import type { EdKey, EdNote } from "../types";
import type { Piece, Role } from "./library";
import { chordOf, newId, scaleOf } from "../components/editor/PianoRoll";

export const DRUM_PATTERNS: { id: string; name: string }[] = [
  { id: "basic", name: "Basic groove" },
  { id: "four", name: "Four on the floor" },
  { id: "trap", name: "Trap hats" },
  { id: "boombap", name: "Boom bap" },
  { id: "hats", name: "Just hats" },
];

/** One bar of a groove (4/4), as [beat, piece, velocity]. */
function bar(id: string, i: number): [number, number, number][] {
  const out: [number, number, number][] = [];
  const hats8 = () => [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5].forEach((b, k) => out.push([b, 42, k % 2 ? 0.55 : 0.75]));
  switch (id) {
    case "four":
      [0, 1, 2, 3].forEach((b) => out.push([b, 36, 0.95]));
      [1, 3].forEach((b) => out.push([b, 39, 0.8]));
      [0.5, 1.5, 2.5, 3.5].forEach((b) => out.push([b, 46, 0.6]));
      break;
    case "trap":
      out.push([0, 36, 1], [1.75, 36, 0.85], [2.5, 36, 0.9]);
      out.push([2, 39, 0.9]);
      for (let k = 0; k < (i % 2 ? 14 : 16); k++) out.push([k / 4, 42, k % 4 === 0 ? 0.8 : k % 2 ? 0.45 : 0.6]);
      if (i % 2 === 1) for (let k = 0; k < 6; k++) out.push([3 + 0.5 + k / 12, 42, 0.5]); // a roll at the end
      break;
    case "boombap":
      out.push([0, 36, 1], [1.75, 36, 0.7], [2.5, 36, 0.9]);
      [1, 3].forEach((b) => out.push([b, 38, 0.9]));
      [0, 0.66, 1, 1.66, 2, 2.66, 3, 3.66].forEach((b, k) => out.push([b, 42, k % 2 ? 0.5 : 0.7]));
      break;
    case "hats":
      hats8();
      break;
    default:
      out.push([0, 36, 1], [2, 36, 0.9], [2.5, 36, 0.7]);
      [1, 3].forEach((b) => out.push([b, 38, 0.9]));
      hats8();
  }
  return out;
}

const GM_ROLE: Record<number, Role> = { 36: "kick", 38: "snare", 39: "clap", 42: "hat", 46: "open" };
const FALLBACK: Record<Role, Role[]> = {
  kick: [], snare: ["clap"], clap: ["snare"], hat: ["perc"], open: ["hat", "perc"], perc: ["hat"],
};

/** Which of a kit's rows plays each part of a groove (by the pieces' roles), or null when the kit has no such part. */
export function roleMap(pieces: Piece[]): (gm: number) => number | null {
  const find = (r: Role) => pieces.find((x) => x.role === r)?.p;
  return (gm) => {
    const r = GM_ROLE[gm];
    if (!r) return null;
    for (const c of [r, ...FALLBACK[r]]) {
      const p = find(c);
      if (p != null) return p;
    }
    return null;
  };
}

/** Kits a groove makes sense on: ones with at least a kick or snare part. */
export const groovable = (pieces: Piece[]) => pieces.some((x) => x.role === "kick" || x.role === "snare" || x.role === "clap");

export function drumPattern(id: string, fromBeat: number, bars: number, beatsPerBar: number,
  map: (gm: number) => number | null = (gm) => gm): EdNote[] {
  const notes: EdNote[] = [];
  const t0 = Math.floor(fromBeat / beatsPerBar) * beatsPerBar;
  for (let i = 0; i < bars; i++) {
    for (const [b, gm, v] of bar(id, i)) {
      const p = map(gm);
      if (b >= beatsPerBar || p == null) continue;
      notes.push({ id: newId(), t: Math.round((t0 + i * beatsPerBar + b) * 1000) / 1000, d: 0.25, p, v });
    }
  }
  return notes;
}

export const PROGRESSIONS: { id: string; name: string; major: number[]; minor: number[] }[] = [
  { id: "pop", name: "I – V – vi – IV", major: [0, 4, 5, 3], minor: [0, 5, 2, 6] },
  { id: "sad", name: "vi – IV – I – V", major: [5, 3, 0, 4], minor: [0, 5, 2, 6] },
  { id: "jazz", name: "ii – V – I – I", major: [1, 4, 0, 0], minor: [1, 4, 0, 0] },
  { id: "dark", name: "i – VI – III – VII", major: [5, 3, 0, 4], minor: [0, 5, 2, 6] },
  { id: "two", name: "Two chords", major: [0, 3, 0, 3], minor: [0, 5, 0, 5] },
];

/** A chord per bar, built on the key's own notes, around middle C (or `center`). */
export function progression(id: string, key: EdKey, fromBeat: number, bars: number, beatsPerBar: number,
  seventh: boolean, center = 60): EdNote[] {
  const pr = PROGRESSIONS.find((p) => p.id === id) ?? PROGRESSIONS[0];
  const scale = scaleOf(key);
  const tonic = key.tonic ?? 0;
  const minor = key.mode === "minor";
  const steps = (minor ? [0, 2, 3, 5, 7, 8, 10] : [0, 2, 4, 5, 7, 9, 11]);
  const degrees = minor ? pr.minor : pr.major;
  const t0 = Math.floor(fromBeat / beatsPerBar) * beatsPerBar;
  const notes: EdNote[] = [];
  let base = center - 6 + ((((tonic - (center - 6)) % 12) + 12) % 12);
  if (base > center + 2) base -= 12;
  for (let i = 0; i < bars; i++) {
    const deg = degrees[i % degrees.length];
    let root = base + steps[deg];
    if (root > center + 5) root -= 12;
    const ps = chordOf(root, seventh ? "seventh" : "triad", scale ?? new Set(steps.map((s) => (s + tonic) % 12)));
    for (const p of ps) notes.push({ id: newId(), t: t0 + i * beatsPerBar, d: beatsPerBar, p, v: 0.7 });
  }
  return notes;
}
