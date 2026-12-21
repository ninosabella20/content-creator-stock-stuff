/**
 * Turns the tracks into timed notes (applying how each track is played), plays them over the beat, and renders
 * the finished song offline for export. Preview and export use the same code, so they sound the same.
 */
import type { EdNote, EdStyle, EdTrack, EditorSession } from "../types";
import { registerSample, type Sample } from "./library";
import { click, isKit, playNote, reverbImpulse } from "./synth";

export const DEFAULT_STYLE: EdStyle = {
  play: "written", rate: 0.25, strum_ms: 30, swing: 0, swing_grid: 16, humanize: 0, length: 1, attack: 0,
  tone: 0.5, octave: 0, reverb: 0.15, echo: 0,
};

export interface Ev {
  sec: number; // song time
  dur: number; // seconds
  midi: number;
  vel: number;
  track: string;
}

/** A stable pseudo-random number from a string, so humanizing gives the same result every time. */
function rnd(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 100000) / 100000;
}

function lowerBound(ev: Ev[], sec: number): number {
  let lo = 0;
  let hi = ev.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (ev[m].sec < sec) lo = m + 1;
    else hi = m;
  }
  return lo;
}

const near = (a: number, b: number, eps = 1e-3) => Math.abs(a - b) < eps;

/** Delays the off-beat 8ths or 16ths. Works in beats. */
function swingT(t: number, s: EdStyle): number {
  if (!s.swing) return t;
  const unit = s.swing_grid === 8 ? 0.5 : 0.25;
  const k = t / unit;
  const r = Math.round(k);
  if (!near(k, r, 0.02) || r % 2 === 0) return t;
  return t + s.swing * unit / 3; // full swing = triplet feel
}

/** One track's notes as played: chords strummed or arpeggiated, notes repeated, swing, humanize, length. */
export function expandTrack(tr: EdTrack, bpm: number, offset: number): Ev[] {
  const s = { ...DEFAULT_STYLE, ...tr.style };
  const spb = 60 / bpm;
  const drums = isKit(tr.instrument);
  const notes = [...tr.notes].sort((a, b) => a.t - b.t || a.p - b.p);
  const raw: { t: number; d: number; p: number; v: number; id: string }[] = [];
  const shift = drums ? 0 : Math.round(s.octave) * 12 + Math.round(s.tune ?? 0);

  // group notes that start together into chords
  const chords: EdNote[][] = [];
  for (const n of notes) {
    const last = chords[chords.length - 1];
    if (last && near(last[0].t, n.t, 1 / 48)) last.push(n);
    else chords.push([n]);
  }
  const rate = Math.max(1 / 16, s.rate || 0.25);
  chords.forEach((ch, ci) => {
    const t0 = ch[0].t;
    const play = drums && s.play !== "repeat" ? "written" : s.play;
    if (play === "written" || (play === "strum" && ch.length < 2)) {
      ch.forEach((n) => raw.push({ ...n, p: n.p + shift }));
    } else if (play === "strum") {
      const down = ci % 2 === 0;
      const order = [...ch].sort((a, b) => (down ? a.p - b.p : b.p - a.p));
      const step = s.strum_ms / 1000 / spb;
      order.forEach((n, i) => raw.push({ ...n, t: n.t + i * step, d: Math.max(1 / 32, n.d - i * step), p: n.p + shift }));
    } else if (play === "repeat") {
      for (const n of ch) {
        const steps = Math.max(1, Math.round(n.d / rate));
        for (let k = 0; k < steps; k++) raw.push({ ...n, id: `${n.id}:${k}`, t: n.t + k * rate, d: rate * 0.9, p: n.p + shift });
      }
    } else {
      // arpeggio across the chord's length
      const up = [...ch].sort((a, b) => a.p - b.p);
      const seq = play === "arp-down" ? [...up].reverse()
        : play === "arp-updown" && up.length > 2 ? [...up, ...up.slice(1, -1).reverse()] : up;
      const span = Math.max(...ch.map((n) => n.d));
      const steps = Math.max(1, Math.round(span / rate));
      for (let k = 0; k < steps; k++) {
        const n = seq[k % seq.length];
        raw.push({ ...n, id: `${n.id}:${k}`, t: t0 + k * rate, d: rate * 0.95, p: n.p + shift });
      }
    }
  });

  return raw.map((n) => {
    const t = swingT(n.t, s);
    let v = n.v;
    let sec = offset + t * spb;
    if (s.humanize > 0) {
      sec += (rnd(n.id + "t") - 0.5) * 2 * s.humanize * 0.022;
      v = Math.min(1, Math.max(0.05, v + (rnd(n.id + "v") - 0.5) * 2 * s.humanize * 0.18));
    }
    const dur = Math.max(drums ? 0.05 : 0.03, n.d * spb * s.length);
    return { sec: Math.max(0, sec), dur, midi: Math.max(0, Math.min(127, n.p)), vel: v, track: tr.id };
  });
}

export function audibleTracks(tracks: EdTrack[]): EdTrack[] {
  const solo = tracks.some((t) => t.solo);
  return tracks.filter((t) => !t.mute && (!solo || t.solo));
}

export function expandAll(d: Pick<EditorSession, "tracks" | "bpm" | "offset">): Ev[] {
  return d.tracks.flatMap((t) => expandTrack(t, d.bpm, d.offset)).sort((a, b) => a.sec - b.sec);
}

// ------------------------------------------------------------------ mixer graph
interface Bus {
  input: GainNode;
  pan: StereoPannerNode;
  out: GainNode;
  rev: GainNode;
  echo: GainNode;
}

class Graph {
  master: GainNode;
  beat: GainNode;
  buses = new Map<string, Bus>();
  reverb: ConvolverNode;
  delay: DelayNode;
  constructor(public ctx: BaseAudioContext, bpm: number) {
    this.master = ctx.createGain();
    this.master.gain.value = 1; // the beat stays at its own level unless you change it
    this.master.connect(ctx.destination);
    this.beat = ctx.createGain();
    this.beat.connect(this.master);
    this.reverb = ctx.createConvolver();
    this.reverb.buffer = reverbImpulse(ctx);
    const rg = ctx.createGain();
    rg.gain.value = 0.9;
    this.reverb.connect(rg).connect(this.master);
    // a dotted-8th echo with darker repeats
    this.delay = ctx.createDelay(4);
    this.delay.delayTime.value = Math.min(3.9, (60 / bpm) * 0.75);
    const fb = ctx.createGain();
    fb.gain.value = 0.38;
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.value = 3500;
    this.delay.connect(lp).connect(fb).connect(this.delay);
    lp.connect(this.master);
  }

  bus(t: EdTrack): Bus {
    let b = this.buses.get(t.id);
    if (!b) {
      const c = this.ctx;
      b = { input: c.createGain(), pan: c.createStereoPanner(), out: c.createGain(), rev: c.createGain(), echo: c.createGain() };
      b.input.connect(b.pan).connect(b.out).connect(this.master);
      b.out.connect(b.rev).connect(this.reverb);
      b.out.connect(b.echo).connect(this.delay);
      this.buses.set(t.id, b);
    }
    return b;
  }

  /** Volumes, pans and sends (live while playing). */
  mix(d: Pick<EditorSession, "tracks" | "beat_gain" | "bpm">, live: boolean) {
    const now = this.ctx.currentTime;
    const set = (p: AudioParam, v: number) => (live ? p.setTargetAtTime(v, now, 0.02) : (p.value = v));
    set(this.beat.gain, d.beat_gain);
    set(this.delay.delayTime, Math.min(3.9, (60 / d.bpm) * 0.75));
    const on = new Set(audibleTracks(d.tracks).map((t) => t.id));
    for (const t of d.tracks) {
      const b = this.bus(t);
      const s = { ...DEFAULT_STYLE, ...t.style };
      set(b.out.gain, on.has(t.id) ? t.gain : 0);
      set(b.pan.pan, t.pan);
      set(b.rev.gain, s.reverb * 0.7);
      set(b.echo.gain, s.echo * 0.5);
    }
  }
}

function voiceOf(t: EdTrack, bpm: number) {
  const s = { ...DEFAULT_STYLE, ...t.style };
  return { tone: s.tone, attack: s.attack, tune: isKit(t.instrument) ? s.tune ?? 0 : 0, bpm };
}

/** Recorded sounds: fetched and decoded once, then playable by any track (and the export). */
const loaded = new Set<string>();
export async function loadSamples(ctx: BaseAudioContext, samples: Sample[], url: (id: string) => string): Promise<void> {
  await Promise.all(samples.map(async (s) => {
    const key = `${s.id}:${s.root}:${s.name}`;
    if (loaded.has(key)) return;
    const data = await (await fetch(url(s.id))).arrayBuffer();
    registerSample(s, await ctx.decodeAudioData(data));
    loaded.add(key);
  }));
}

// ------------------------------------------------------------------ cut parts
type State = Pick<EditorSession, "tracks" | "bpm" | "offset" | "beat_gain" | "duration" | "beats_per_bar"> & {
  cuts?: [number, number][];
};

/** The cut-out stretches in song seconds, sorted and merged. */
export function cutSeconds(st: Pick<State, "bpm" | "offset" | "duration" | "cuts">): [number, number][] {
  const spb = 60 / st.bpm;
  const out: [number, number][] = [];
  for (const [a, b] of [...(st.cuts ?? [])].sort((x, y) => x[0] - y[0])) {
    const sa = Math.max(0, st.offset + a * spb);
    const sb = Math.min(st.duration, st.offset + b * spb);
    if (sb - sa < 0.001) continue;
    const last = out[out.length - 1];
    if (last && sa <= last[1] + 1e-6) last[1] = Math.max(last[1], sb);
    else out.push([sa, sb]);
  }
  return out;
}

/** The parts of [from, to) that are kept (song seconds). */
export function keptSpans(st: Pick<State, "bpm" | "offset" | "duration" | "cuts">, from: number, to: number): [number, number][] {
  const out: [number, number][] = [];
  let cur = from;
  for (const [a, b] of cutSeconds(st)) {
    if (b <= cur) continue;
    if (a >= to) break;
    if (a > cur) out.push([cur, Math.min(a, to)]);
    cur = Math.max(cur, b);
  }
  if (cur < to) out.push([cur, to]);
  return out.filter(([a, b]) => b - a > 0.01);
}

/** Where a song second lands once the cuts are taken out (null: it is cut). */
export function keptTime(st: Pick<State, "bpm" | "offset" | "duration" | "cuts">, sec: number): number | null {
  let gone = 0;
  for (const [a, b] of cutSeconds(st)) {
    if (sec < a) break;
    if (sec < b) return null;
    gone += b - a;
  }
  return sec - gone;
}

/** Joins between kept parts (and loop passes) cross over this long, centred on the join. */
const XF = 0.012;

/** Plays one kept part of the beat into ``dest``: fades in across its start when it follows a join, and
 *  always fades out across its end (the next thing is a join or the end of the song). */
function beatPart(ctx: BaseAudioContext, buf: AudioBuffer, dest: AudioNode, at: number, from: number, to: number,
  join: boolean): AudioBufferSourceNode | null {
  if (from >= buf.duration) return null;
  const h = XF / 2;
  const s0 = join ? Math.max(0, from - h) : from;
  const t0 = at - (from - s0);
  const end = at + (to - from);
  const src = ctx.createBufferSource();
  src.buffer = buf;
  const g = ctx.createGain();
  src.connect(g).connect(dest);
  if (join && from - s0 > 0) {
    g.gain.setValueAtTime(0, t0);
    g.gain.linearRampToValueAtTime(1, at + h);
  } else g.gain.setValueAtTime(1, t0);
  g.gain.setValueAtTime(1, Math.max(t0, end - h));
  g.gain.linearRampToValueAtTime(0, end + h);
  src.start(Math.max(0, t0), s0);
  src.stop(end + h);
  return src;
}

// ------------------------------------------------------------------ live playback

interface Segment {
  ctxStart: number; // context time when this pass starts
  from: number; // song seconds
  to: number;
  src: AudioBufferSourceNode | null;
  cursor: number; // song seconds scheduled so far
}

export class Engine {
  ctx: AudioContext | null = null;
  buffer: AudioBuffer | null = null;
  private g: Graph | null = null;
  private state: State | null = null;
  private events: Ev[] = [];
  private segs: Segment[] = [];
  private queue: [number, number][] = []; // kept parts still to play
  private looping = false;
  private timer: number | null = null;
  playing = false;
  loop: [number, number] | null = null; // song seconds
  metronome = false;

  private context(): AudioContext {
    if (!this.ctx) this.ctx = new AudioContext({ sampleRate: 44100, latencyHint: "interactive" });
    if (this.ctx.state === "suspended") this.ctx.resume().catch(() => undefined);
    return this.ctx;
  }

  async load(url: string): Promise<AudioBuffer> {
    const data = await (await fetch(url)).arrayBuffer();
    const ctx = this.context(); // after the download: the page may have closed the old one meanwhile
    const buf = await ctx.decodeAudioData(data);
    if (this.ctx === ctx) this.buffer = buf;
    return buf;
  }

  /** New notes or settings: used from the next note on (already-started notes finish). */
  update(st: State) {
    this.state = st;
    this.events = expandAll(st);
    this.g?.mix(st, true);
  }

  private graph(): Graph {
    const ctx = this.context();
    if (!this.g) {
      this.g = new Graph(ctx, this.state?.bpm ?? 120);
      if (this.state) this.g.mix(this.state, false);
    }
    return this.g;
  }

  /** Plays one note now (when placing or clicking a key). */
  audition(t: EdTrack, midi: number, vel = 0.8, beats = 0.5) {
    const g = this.graph();
    const ctx = this.context();
    // straight to the speakers at the track's volume, so it's heard even when the track is muted
    const a = ctx.createGain();
    a.gain.value = Math.max(0.3, t.gain);
    const pan = ctx.createStereoPanner();
    pan.pan.value = t.pan;
    a.connect(pan).connect(g.master);
    const s = { ...DEFAULT_STYLE, ...t.style };
    const m = isKit(t.instrument) ? midi : midi + s.octave * 12 + Math.round(s.tune ?? 0);
    playNote(ctx, a, t.instrument, m, ctx.currentTime + 0.01, (beats * 60) / (this.state?.bpm ?? 120), vel, voiceOf(t, this.state?.bpm ?? 120));
  }

  /** Fetches and decodes recorded sounds so tracks (and the export) can play them. */
  samples(list: Sample[], url: (id: string) => string): Promise<void> {
    return loadSamples(this.context(), list, url);
  }

  private demo: GainNode | null = null;
  /** A short taste of a sound: a kit plays its first pieces in turn, an instrument a little phrase. */
  preview(inst: string, opts: { pieces?: number[]; root?: number; dur?: number; gap?: number } = {}) {
    const ctx = this.context();
    const g = this.graph();
    this.stopPreview();
    const a = ctx.createGain();
    a.gain.value = 0.85;
    a.connect(g.master);
    this.demo = a;
    const v = { tone: 0.5, attack: 0, tune: 0, bpm: this.state?.bpm ?? 120 };
    const t0 = ctx.currentTime + 0.03;
    if (opts.pieces) {
      opts.pieces.slice(0, 8).forEach((p, i) => playNote(ctx, a, inst, p, t0 + i * (opts.gap ?? 0.3), opts.dur ?? 0.25, 0.85, v));
      return;
    }
    const r = opts.root ?? 60;
    const phrase: [number, number, number][] = [[0, 0, 0.3], [0.3, 4, 0.3], [0.6, 7, 0.3], [0.9, 12, 0.6], [1.6, 0, 0.9], [1.6, 7, 0.9], [1.6, 4, 0.9]];
    for (const [t, iv, d] of phrase) playNote(ctx, a, inst, r + iv, t0 + t, d, 0.8, v);
  }
  stopPreview() {
    const a = this.demo;
    if (!a || !this.ctx) return;
    this.demo = null;
    a.gain.setTargetAtTime(0, this.ctx.currentTime, 0.03);
    window.setTimeout(() => a.disconnect(), 300);
  }

  /** Song position (seconds) now. */
  position(): number {
    if (!this.ctx || !this.playing || !this.segs.length) return this.pausedAt;
    const now = this.ctx.currentTime;
    let seg = this.segs[0];
    for (const s of this.segs) if (s.ctxStart <= now) seg = s;
    return Math.min(seg.to, seg.from + Math.max(0, now - seg.ctxStart));
  }

  pausedAt = 0;

  play(from: number) {
    if (!this.state || !this.buffer) return;
    this.stop(false);
    const ctx = this.context();
    this.g = null; // a fresh graph: stopped notes stay stopped
    const g = this.graph();
    // a loop whose bars are all cut out plays nothing: play on without it
    this.looping = !!this.loop && from >= this.loop[0] && from < this.loop[1] && keptSpans(this.state, this.loop[0], this.loop[1]).length > 0;
    const end = this.looping ? this.loop![1] : this.state.duration;
    this.queue = keptSpans(this.state, from, end);
    const first = this.queue.shift();
    if (!first) { // nothing left to play from here (it's all cut)
      this.pausedAt = 0;
      this.onEnd?.();
      return;
    }
    this.playing = true;
    this.segs = [this.segment(ctx.currentTime + 0.06, first[0], first[1], g, false)];
    this.timer = window.setInterval(() => this.tick(), 25);
    this.tick();
  }

  private segment(at: number, from: number, to: number, g: Graph, join: boolean): Segment {
    const src = this.buffer ? beatPart(g.ctx, this.buffer, g.beat, at, from, to, join) : null;
    return { ctxStart: at, from, to, src, cursor: from };
  }

  private tick() {
    if (!this.ctx || !this.state || !this.g) return;
    const now = this.ctx.currentTime;
    const ahead = now + 0.2;
    const tracks = new Map(this.state.tracks.map((t) => [t.id, t]));
    const spb = 60 / this.state.bpm;
    for (const seg of this.segs) {
      const until = Math.min(seg.to, seg.from + (ahead - seg.ctxStart));
      if (until <= seg.cursor) continue;
      for (let i = lowerBound(this.events, seg.cursor); i < this.events.length && this.events[i].sec < until; i++) {
        const e = this.events[i];
        const t = tracks.get(e.track);
        if (!t) continue;
        const at = seg.ctxStart + (e.sec - seg.from);
        const dur = Math.min(e.dur, seg.to - e.sec + 0.05);
        playNote(this.ctx, this.g.bus(t).input, t.instrument, e.midi, Math.max(at, now), dur, e.vel, voiceOf(t, this.state.bpm));
      }
      if (this.metronome) {
        const k0 = Math.ceil((seg.cursor - this.state.offset) / spb - 1e-6);
        for (let k = k0; this.state.offset + k * spb < until; k++) {
          const sec = this.state.offset + k * spb;
          if (sec < seg.cursor) continue;
          const bpb = this.state.beats_per_bar;
          click(this.ctx, this.g.master, seg.ctxStart + (sec - seg.from), ((k % bpb) + bpb) % bpb === 0);
        }
      }
      seg.cursor = until;
    }
    // the next kept part, the next pass of the loop, or the end of the song
    const last = this.segs[this.segs.length - 1];
    const lastEnd = last.ctxStart + (last.to - last.from);
    if (ahead >= lastEnd) {
      if (!this.queue.length && this.looping && this.loop && this.loop[1] - this.loop[0] > 0.05) {
        this.queue = keptSpans(this.state, this.loop[0], this.loop[1]);
      }
      const next = this.queue.shift();
      if (next) {
        this.segs.push(this.segment(lastEnd, next[0], next[1], this.g, true));
        this.segs = this.segs.filter((s) => s.ctxStart + (s.to - s.from) > now - 0.5);
      } else if (now >= lastEnd) {
        this.stop(false);
        this.pausedAt = 0;
        this.onEnd?.();
      }
    }
  }

  onEnd: (() => void) | null = null;

  stop(remember = true) {
    if (remember && this.playing) this.pausedAt = this.position();
    if (this.timer != null) window.clearInterval(this.timer);
    this.timer = null;
    if (this.g && this.ctx) {
      const m = this.g.master;
      m.gain.setTargetAtTime(0, this.ctx.currentTime, 0.01);
      const old = this.g;
      window.setTimeout(() => old.master.disconnect(), 120);
      for (const s of this.segs) {
        try {
          s.src?.stop(this.ctx.currentTime + 0.05);
        } catch {
          /* already stopped */
        }
      }
      this.g = null;
    }
    this.segs = [];
    this.queue = [];
    this.playing = false;
  }

  close() {
    this.stop(false);
    const c = this.ctx;
    this.ctx = null;
    this.buffer = null;
    if (c && c.state !== "closed") c.close().catch(() => undefined);
  }
}

// ------------------------------------------------------------------ export
/** Renders the beat and every track, exactly as previewed, to a stereo 32-bit float WAV. */
export async function renderMix(st: State, beat: AudioBuffer, onProgress?: (p: number) => void): Promise<Blob> {
  const sr = 44100;
  const full = { ...st, duration: beat.duration };
  // the beat with its cut parts taken out: kept parts back to back, crossfaded at each join
  const spans = keptSpans(full, 0, beat.duration);
  if (!spans.length) throw new Error("Every part of the beat is cut out: bring some back first.");
  const starts: number[] = [];
  let kept = 0;
  for (const [a, b] of spans) {
    starts.push(kept);
    kept += b - a;
  }
  const audible = new Set(audibleTracks(st.tracks).map((t) => t.id));
  // notes move with the beat; notes in a cut part go with it, and a note that rings over a cut stops there
  const events: Ev[] = [];
  for (const e of expandAll(st)) {
    if (!audible.has(e.track)) continue;
    const k = spans.findIndex(([a, b], i) => e.sec >= a - 1e-6 && (e.sec < b || (i === spans.length - 1 && b >= beat.duration - 1e-6)));
    if (k < 0) continue;
    const [a, b] = spans[k];
    const lastPart = k === spans.length - 1 && b >= beat.duration - 1e-6;
    events.push({ ...e, sec: starts[k] + (e.sec - a), dur: lastPart ? e.dur : Math.min(e.dur, b - e.sec + 0.05) });
  }
  const lastNote = events.reduce((m, e) => Math.max(m, e.sec + e.dur), 0);
  const tailed = st.tracks.some((t) => (t.style?.reverb ?? 0) > 0 || (t.style?.echo ?? 0) > 0);
  const length = Math.max(kept, lastNote > kept - 0.05 ? Math.min(lastNote + (tailed ? 2.5 : 1), kept + 30) : 0);
  const ctx = new OfflineAudioContext(2, Math.ceil(length * sr), sr);
  const g = new Graph(ctx, st.bpm);
  g.mix(st, false);
  spans.forEach(([a, b], i) => beatPart(ctx, beat, g.beat, starts[i], a, b, i > 0));
  const tracks = new Map(st.tracks.map((t) => [t.id, t]));
  for (const e of events) {
    const t = tracks.get(e.track)!;
    playNote(ctx, g.bus(t).input, t.instrument, e.midi, e.sec, e.dur, e.vel, voiceOf(t, st.bpm));
  }
  let timer: number | null = null;
  if (onProgress) timer = window.setInterval(() => onProgress(Math.min(0.99, ctx.currentTime / length)), 200);
  try {
    const out = await ctx.startRendering();
    onProgress?.(1);
    return wav(out);
  } finally {
    if (timer != null) window.clearInterval(timer);
  }
}

export function wav(b: AudioBuffer): Blob {
  const ch = b.numberOfChannels;
  const n = b.length;
  const data = new DataView(new ArrayBuffer(44 + n * ch * 4));
  const str = (o: number, s: string) => [...s].forEach((c, i) => data.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF");
  data.setUint32(4, 36 + n * ch * 4, true);
  str(8, "WAVE");
  str(12, "fmt ");
  data.setUint32(16, 16, true);
  data.setUint16(20, 3, true); // float
  data.setUint16(22, ch, true);
  data.setUint32(24, b.sampleRate, true);
  data.setUint32(28, b.sampleRate * ch * 4, true);
  data.setUint16(32, ch * 4, true);
  data.setUint16(34, 32, true);
  str(36, "data");
  data.setUint32(40, n * ch * 4, true);
  const chans = Array.from({ length: ch }, (_, c) => b.getChannelData(c));
  let o = 44;
  for (let i = 0; i < n; i++) for (let c = 0; c < ch; c++, o += 4) data.setFloat32(o, chans[c][i], true);
  return new Blob([data.buffer], { type: "audio/wav" });
}
