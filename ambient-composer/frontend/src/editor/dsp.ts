/**
 * Building blocks for the Editor's sounds. Everything here works on any BaseAudioContext, so a sound made for
 * the live preview is made the same way in the offline export.
 */

export const hz = (m: number) => 440 * Math.pow(2, (m - 69) / 12);
export const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));

/** A small seeded random generator: the same "random" every time, so the export sounds like the preview. */
export function rng(seed: number) {
  let s = (Math.abs(Math.floor(seed)) % 2147483646) + 1;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}

// ------------------------------------------------------------- shared buffers
const noiseCache = new WeakMap<BaseAudioContext, AudioBuffer>();
export function noise(ctx: BaseAudioContext): AudioBuffer {
  let b = noiseCache.get(ctx);
  if (!b) {
    b = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate);
    const d = b.getChannelData(0);
    let s = 12345;
    for (let i = 0; i < d.length; i++) {
      s = (s * 1103515245 + 12345) & 0x7fffffff; // fixed seed: export sounds like the preview
      d[i] = (s / 0x7fffffff) * 2 - 1;
    }
    noiseCache.set(ctx, b);
  }
  return b;
}

const waveCache = new WeakMap<BaseAudioContext, Map<string, PeriodicWave>>();
/** A waveform from harmonic amplitudes (sine terms). */
export function wave(ctx: BaseAudioContext, name: string, amps: number[]): PeriodicWave {
  return periodic(ctx, name, () => {
    const real = new Float32Array(amps.length + 1);
    const imag = new Float32Array(amps.length + 1);
    amps.forEach((a, i) => (imag[i + 1] = a));
    return [real, imag];
  });
}

/** A pulse wave with the given duty cycle (0.5 = square, 0.125 = thin and nasal, like old game consoles). */
export function pulse(ctx: BaseAudioContext, duty: number): PeriodicWave {
  return periodic(ctx, `pulse${duty}`, () => {
    const n = 64;
    const real = new Float32Array(n);
    const imag = new Float32Array(n);
    for (let k = 1; k < n; k++) real[k] = (2 / (k * Math.PI)) * Math.sin(k * Math.PI * duty);
    return [real, imag];
  });
}

function periodic(ctx: BaseAudioContext, name: string, make: () => [Float32Array, Float32Array]): PeriodicWave {
  let m = waveCache.get(ctx);
  if (!m) waveCache.set(ctx, (m = new Map()));
  let w = m.get(name);
  if (!w) {
    const [re, im] = make();
    w = ctx.createPeriodicWave(re, im);
    m.set(name, w);
  }
  return w;
}

const curveCache = new Map<number, Float32Array>();
/** A soft-clipping curve: 1 = clean, 10 = heavily driven. */
export function driveCurve(drive: number): Float32Array {
  const k = Math.round(drive * 10) / 10;
  let c = curveCache.get(k);
  if (!c) {
    c = new Float32Array(2048);
    for (let i = 0; i < c.length; i++) {
      const x = (i / (c.length - 1)) * 2 - 1;
      c[i] = Math.tanh(x * k) / Math.tanh(k);
    }
    curveCache.set(k, c);
  }
  return c;
}

export function shaper(ctx: BaseAudioContext, drive: number): WaveShaperNode {
  const s = ctx.createWaveShaper();
  s.curve = driveCurve(Math.max(1, drive));
  s.oversample = "2x";
  return s;
}

export interface PluckOpts {
  bright: number; // 0–1, how bright the pluck is
  pick?: number; // where the string is plucked (0.05 = by the bridge, nasal; 0.5 = the middle, round)
  sustain?: number; // ring time multiplier (1 = nylon guitar)
}

/** Plucked string (Karplus–Strong): a burst of noise in a tuned, slowly darkening loop. Cached per setting. */
const stringCache = new Map<string, AudioBuffer>();
export function pluckedString(ctx: BaseAudioContext, midi: number, o: PluckOpts | number): AudioBuffer {
  const opt: PluckOpts = typeof o === "number" ? { bright: o } : o;
  const bright = clamp(opt.bright, 0, 1);
  const pick = opt.pick ?? 0.18;
  const sus = opt.sustain ?? 1;
  const sr = ctx.sampleRate;
  const key = `${sr}:${midi}:${Math.round(bright * 8)}:${pick}:${sus}`;
  let b = stringCache.get(key);
  if (b) return b;
  const f = hz(midi);
  const n = Math.round(sr * clamp((3.2 - (midi - 40) * 0.035) * Math.sqrt(sus), 0.4, 7));
  b = new AudioBuffer({ length: n, numberOfChannels: 1, sampleRate: sr });
  const out = b.getChannelData(0);
  // the loop: N samples of delay + half a sample from the averaging filter + an allpass for the fraction (stays in tune up high)
  const D = sr / f - 0.5;
  const N = Math.max(2, Math.floor(D - 0.1));
  const d = D - N;
  const C = (1 - d) / (1 + d);
  const buf = new Float32Array(N);
  let s = midi * 7919 + Math.round(pick * 1000);
  for (let i = 0; i < N; i++) {
    s = (s * 1103515245 + 12345) & 0x7fffffff;
    buf[i] = (s / 0x7fffffff) * 2 - 1;
  }
  // a softer pluck when darker, and the comb of the pluck position
  const lp = 0.25 + 0.55 * bright;
  for (let k = 0; k < 2; k++) for (let i = 1; i < N; i++) buf[i] = buf[i - 1] + lp * (buf[i] - buf[i - 1]);
  const pp = Math.max(1, Math.round(N * pick));
  for (let i = N - 1; i >= pp; i--) buf[i] -= buf[i - pp];
  let mean = 0;
  for (let i = 0; i < N; i++) mean += buf[i] / N;
  for (let i = 0; i < N; i++) buf[i] -= mean; // no DC thump
  const base = clamp(0.996 + bright * 0.0025 - (midi - 52) * 0.00004, 0.99, 0.9993);
  const decay = 1 - (1 - base) / sus;
  let idx = 0;
  let prev = 0;
  let apIn = 0;
  let apOut = 0;
  for (let i = 0; i < n; i++) {
    const x = buf[idx];
    out[i] = x;
    const y = decay * 0.5 * (x + prev);
    prev = x;
    const ap = C * y + apIn - C * apOut;
    apIn = y;
    apOut = ap;
    buf[idx] = ap;
    if (++idx >= N) idx = 0;
  }
  let peak = 0;
  for (let i = 0; i < n; i++) peak = Math.max(peak, Math.abs(out[i]));
  if (peak > 0) for (let i = 0; i < n; i++) out[i] /= peak;
  // fade the very end so a cut-off is never a click
  const fade = Math.min(n, Math.round(sr * 0.05));
  for (let i = 0; i < fade; i++) out[n - 1 - i] *= i / fade;
  stringCache.set(key, b);
  return b;
}

// ------------------------------------------------------------- basic nodes
export interface Env {
  a: number; // attack s
  d: number; // decay s (time constant)
  s: number; // sustain level 0–1
  r: number; // release s (time constant)
}

/** A gain envelope: rises, decays towards the sustain level, then releases after `end`. Returns when it's silent. */
export function envelope(g: GainNode, when: number, end: number, peak: number, e: Env): number {
  const p = g.gain;
  p.setValueAtTime(0, when);
  const top = when + Math.max(0.002, e.a);
  p.linearRampToValueAtTime(peak, top);
  const holdEnd = Math.max(top, end);
  if (e.s < 1) p.setTargetAtTime(peak * e.s, top, e.d);
  const atEnd = e.s >= 1 ? peak : peak * (e.s + (1 - e.s) * Math.exp(-(holdEnd - top) / e.d));
  p.setValueAtTime(atEnd, holdEnd);
  p.setTargetAtTime(0, holdEnd, e.r);
  return holdEnd + e.r * 6;
}

export function osc(ctx: BaseAudioContext, type: OscillatorType | PeriodicWave, f: number, detune = 0): OscillatorNode {
  const o = ctx.createOscillator();
  if (type instanceof PeriodicWave) o.setPeriodicWave(type);
  else o.type = type;
  o.frequency.value = clamp(f, 1, ctx.sampleRate / 2 - 100);
  o.detune.value = detune;
  return o;
}

export function filter(ctx: BaseAudioContext, type: BiquadFilterType, f: number, q = 0.7): BiquadFilterNode {
  const b = ctx.createBiquadFilter();
  b.type = type;
  b.frequency.value = clamp(f, 20, ctx.sampleRate / 2 - 100);
  b.Q.value = q;
  return b;
}

export function gain(ctx: BaseAudioContext, v: number): GainNode {
  const g = ctx.createGain();
  g.gain.value = v;
  return g;
}

export function noiseSrc(ctx: BaseAudioContext): AudioBufferSourceNode {
  const s = ctx.createBufferSource();
  s.buffer = noise(ctx);
  s.loop = true;
  return s;
}

/** Start sources at `when` and stop them at `stop` (so nothing keeps running). */
export function run(nodes: AudioScheduledSourceNode[], when: number, stop: number, offset?: number) {
  for (const n of nodes) {
    if (n instanceof AudioBufferSourceNode && offset !== undefined) n.start(when, offset);
    else n.start(when);
    n.stop(Math.max(when + 0.01, stop));
  }
}

const nyq = (ctx: BaseAudioContext) => ctx.sampleRate * 0.45;

// ------------------------------------------------------------- struck objects
/** [frequency ratio, loudness, ring time in seconds] of one way the object vibrates. */
export type Mode = [number, number, number];

export interface ModalOpts {
  attack?: number; // a soft mallet takes a little longer
  click?: { f: number; q?: number; amp: number; decay: number; type?: BiquadFilterType }; // the strike itself
  damp?: number; // stop ringing at the note's end, with this time constant
  trem?: { rate: number; depth: number }; // a vibraphone's spinning fans
  bend?: { from: number; time: number }; // starts this far off pitch and settles (drums, tabla)
  beat?: number; // a second copy of the lowest mode this many Hz off: the slow wobble of bells and gongs
}

/**
 * Anything struck that rings: cups, glasses, bells, bars, pans, drum heads. Each way the object vibrates is a
 * sine at its own frequency ratio that fades at its own rate; a short filtered noise burst is the strike.
 */
export function modal(ctx: BaseAudioContext, out: AudioNode, f: number, when: number, end: number, level: number,
  modes: Mode[], o: ModalOpts = {}): number {
  const sum = gain(ctx, 1);
  sum.connect(out);
  const a = Math.max(0.0008, o.attack ?? 0.001);
  let stop = when;
  const all: Mode[] = o.beat ? [...modes, [modes[0][0] + o.beat / f, modes[0][1] * 0.6, modes[0][2]]] : modes;
  for (const [ratio, amp, tau] of all) {
    const fr = f * ratio;
    if (fr > nyq(ctx) || fr < 15 || amp <= 0) continue;
    const s = osc(ctx, "sine", fr);
    if (o.bend) {
      s.frequency.setValueAtTime(fr * o.bend.from, when);
      s.frequency.exponentialRampToValueAtTime(fr, when + o.bend.time);
    }
    const g = ctx.createGain();
    const pk = amp * level;
    g.gain.setValueAtTime(0, when);
    g.gain.linearRampToValueAtTime(pk, when + a);
    g.gain.setTargetAtTime(0, when + a, tau);
    let st = when + a + tau * 7;
    if (o.damp !== undefined && end < st) {
      g.gain.setValueAtTime(pk * Math.exp(-(Math.max(end, when + a) - when - a) / tau), Math.max(end, when + a));
      g.gain.setTargetAtTime(0, Math.max(end, when + a), o.damp);
      st = Math.min(st, Math.max(end, when + a) + o.damp * 6);
    }
    s.connect(g).connect(sum);
    run([s], when, st);
    stop = Math.max(stop, st);
  }
  if (o.trem) {
    const l = osc(ctx, "sine", o.trem.rate);
    const lg = gain(ctx, o.trem.depth / 2);
    sum.gain.value = 1 - o.trem.depth / 2;
    l.connect(lg).connect(sum.gain);
    run([l], when, stop);
  }
  if (o.click) {
    const c = o.click;
    stop = Math.max(stop, noiseHit(ctx, out, when, level, { type: c.type ?? "bandpass", f: c.f, q: c.q ?? 1, amp: c.amp, decay: c.decay }));
  }
  return stop;
}

export interface NoiseOpts {
  type: BiquadFilterType;
  f: number;
  q?: number;
  amp?: number;
  a?: number; // attack s
  hold?: number; // stays at full level this long before fading
  decay: number; // fade time constant s
  to?: number; // the filter sweeps to this frequency…
  sweep?: number; // …over this many seconds
  lp?: number; // an extra lowpass
}

/** A burst of filtered noise: hats, shakers, snare wires, breath, claps, scrapes, sweeps. */
export function noiseHit(ctx: BaseAudioContext, out: AudioNode, when: number, level: number, o: NoiseOpts): number {
  const n = noiseSrc(ctx);
  const f = filter(ctx, o.type, o.f, o.q ?? 0.7);
  if (o.to) f.frequency.exponentialRampToValueAtTime(clamp(o.to, 20, nyq(ctx)), when + (o.sweep ?? o.decay * 3));
  const g = ctx.createGain();
  const a = Math.max(0.0008, o.a ?? 0.001);
  const pk = (o.amp ?? 1) * level;
  g.gain.setValueAtTime(0, when);
  g.gain.linearRampToValueAtTime(pk, when + a);
  const h = when + a + (o.hold ?? 0);
  if (o.hold) g.gain.setValueAtTime(pk, h);
  g.gain.setTargetAtTime(0, h, o.decay);
  let chain: AudioNode = n.connect(f);
  if (o.lp) chain = chain.connect(filter(ctx, "lowpass", o.lp, 0.5));
  chain.connect(g).connect(out);
  const stop = h + o.decay * 7;
  run([n], when, stop, ((o.f * 7.3) % 1.7) + 0.01);
  return stop;
}

export interface ToneOpts {
  type?: OscillatorType | PeriodicWave;
  f: number;
  to?: number; // pitch falls (or rises) to this…
  sweep?: number; // …over this many seconds
  linear?: boolean;
  amp?: number;
  a?: number;
  hold?: number;
  decay: number;
  drive?: number;
  lp?: number;
}

/** A pitched blip that slides: kicks, toms, pops, drops, zaps. */
export function toneHit(ctx: BaseAudioContext, out: AudioNode, when: number, level: number, o: ToneOpts): number {
  const s = osc(ctx, o.type ?? "sine", o.f);
  if (o.to) {
    const t = when + (o.sweep ?? 0.05);
    if (o.linear) s.frequency.linearRampToValueAtTime(o.to, t);
    else s.frequency.exponentialRampToValueAtTime(Math.max(1, o.to), t);
  }
  const g = ctx.createGain();
  const a = Math.max(0.0008, o.a ?? 0.001);
  const pk = (o.amp ?? 1) * level;
  g.gain.setValueAtTime(0, when);
  g.gain.linearRampToValueAtTime(pk, when + a);
  const h = when + a + (o.hold ?? 0);
  if (o.hold) g.gain.setValueAtTime(pk, h);
  g.gain.setTargetAtTime(0, h, o.decay);
  let chain: AudioNode = s;
  if (o.drive && o.drive > 1) chain = chain.connect(shaper(ctx, o.drive));
  if (o.lp) chain = chain.connect(filter(ctx, "lowpass", o.lp, 0.6));
  chain.connect(g).connect(out);
  const stop = h + o.decay * 7;
  run([s], when, stop);
  return stop;
}

// ------------------------------------------------------------- vowels
/** Formants (frequency, width-Q, level) of sung vowels. */
export const VOWELS: Record<string, [number, number, number][]> = {
  a: [[800, 8, 1], [1150, 10, 0.5], [2900, 20, 0.25], [3900, 25, 0.1]],
  e: [[400, 6, 1], [1620, 14, 0.4], [2400, 20, 0.3], [3300, 25, 0.1]],
  i: [[300, 5, 1], [2100, 18, 0.3], [2900, 22, 0.25], [3500, 25, 0.1]],
  o: [[450, 6, 1], [800, 8, 0.6], [2830, 22, 0.1], [3500, 25, 0.05]],
  u: [[330, 5, 1], [650, 7, 0.4], [2700, 22, 0.05], [3200, 25, 0.03]],
  m: [[260, 4, 1], [1000, 6, 0.1], [2200, 10, 0.05]],
};

// ------------------------------------------------------------- a general synth voice
export interface SynthOpts {
  oscs: { type: OscillatorType | PeriodicWave; ratio?: number; detune?: number; gain?: number }[];
  amp: number;
  env: Env;
  filter?: {
    type?: BiquadFilterType;
    f: number; // a multiple of the note's frequency (or Hz with abs)
    abs?: boolean;
    q?: number;
    env?: { peak: number; tau: number; a?: number }; // the cutoff starts at f×peak and falls back
    lfo?: { rate: number; depth: number }; // depth as a multiple of the cutoff
    max?: number;
  };
  formants?: [number, number, number][];
  formantsTo?: [number, number, number][]; // the vowel changes to this…
  formantTime?: number; // …over this long
  noise?: { gain: number; type: BiquadFilterType; f: number; q?: number; rel?: boolean }; // breath, bow, air
  vib?: { rate: number; depth: number; delay?: number }; // depth in cents
  glide?: { from: number; time: number }; // starts this far off pitch
  drive?: number;
  trem?: { rate: number; depth: number };
  hp?: number;
  lp?: number;
}

export function synth(ctx: BaseAudioContext, out: AudioNode, f: number, when: number, end: number, level: number,
  o: SynthOpts): number {
  const amp = ctx.createGain();
  amp.connect(out);
  const stop = envelope(amp, when, end, o.amp * level, o.env);
  const src = gain(ctx, 1);
  const nodes: AudioScheduledSourceNode[] = [];
  const pitched: OscillatorNode[] = [];
  for (const x of o.oscs) {
    const fr = f * (x.ratio ?? 1);
    if (fr > nyq(ctx)) continue;
    const s = osc(ctx, x.type, fr, x.detune ?? 0);
    if (o.glide) {
      s.frequency.setValueAtTime(fr * o.glide.from, when);
      s.frequency.exponentialRampToValueAtTime(fr, when + o.glide.time);
    }
    const g = gain(ctx, x.gain ?? 1);
    s.connect(g).connect(src);
    nodes.push(s);
    pitched.push(s);
  }
  if (o.vib) {
    const l = osc(ctx, "sine", o.vib.rate);
    const lg = ctx.createGain();
    lg.gain.setValueAtTime(0, when);
    lg.gain.linearRampToValueAtTime(o.vib.depth, when + Math.max(0.01, o.vib.delay ?? 0.2));
    l.connect(lg);
    pitched.forEach((p) => lg.connect(p.detune));
    nodes.push(l);
  }
  let chain: AudioNode = src;
  if (o.drive && o.drive > 1) chain = chain.connect(shaper(ctx, o.drive));
  if (o.filter) {
    const F = o.filter;
    const base = F.abs ? F.f : f * F.f;
    const cap = Math.min(F.max ?? 16000, nyq(ctx));
    const fl = filter(ctx, F.type ?? "lowpass", Math.min(base, cap), F.q ?? 0.7);
    if (F.env) {
      const a = F.env.a ?? 0.002;
      fl.frequency.setValueAtTime(Math.min(base, cap), when);
      fl.frequency.linearRampToValueAtTime(Math.min(base * F.env.peak, cap), when + a);
      fl.frequency.setTargetAtTime(Math.min(base, cap), when + a, F.env.tau);
    }
    if (F.lfo) {
      const l = osc(ctx, "sine", F.lfo.rate);
      const lg = gain(ctx, Math.min(base, cap) * F.lfo.depth);
      l.connect(lg).connect(fl.frequency);
      nodes.push(l);
    }
    chain = chain.connect(fl);
  }
  if (o.formants) {
    const mix = gain(ctx, 1);
    o.formants.forEach(([ff, q, g], i) => {
      const bp = filter(ctx, "bandpass", ff, q);
      if (o.formantsTo) {
        const [f2, q2] = o.formantsTo[i] ?? [ff, q];
        bp.frequency.setValueAtTime(ff, when);
        bp.frequency.exponentialRampToValueAtTime(f2, when + (o.formantTime ?? 0.2));
        bp.Q.linearRampToValueAtTime(q2, when + (o.formantTime ?? 0.2));
      }
      chain.connect(bp).connect(gain(ctx, g * Math.sqrt(q))).connect(mix);
    });
    chain = mix;
  }
  if (o.hp) chain = chain.connect(filter(ctx, "highpass", o.hp, 0.7));
  if (o.lp) chain = chain.connect(filter(ctx, "lowpass", o.lp, 0.7));
  if (o.trem) {
    const tg = gain(ctx, 1 - o.trem.depth / 2);
    const l = osc(ctx, "sine", o.trem.rate);
    l.connect(gain(ctx, o.trem.depth / 2)).connect(tg.gain);
    chain = chain.connect(tg);
    nodes.push(l);
  }
  chain.connect(amp);
  if (o.noise) {
    const N = o.noise;
    const n = noiseSrc(ctx);
    const nf = filter(ctx, N.type, N.rel ? f * N.f : N.f, N.q ?? 1);
    n.connect(nf).connect(gain(ctx, N.gain)).connect(amp);
    run([n], when, stop, (f % 1.3) + 0.01);
  }
  run(nodes, when, stop);
  return stop;
}

/** Two-operator FM: a modulator bends a carrier's pitch very fast. Electric pianos, bells, basses. */
export function fm(ctx: BaseAudioContext, out: AudioNode, f: number, when: number, end: number, level: number, o: {
  ratio: number; index: number; indexTo?: number; indexTau?: number; env: Env; amp: number; drive?: number;
  carrier?: OscillatorType; lp?: number;
}): number {
  const amp = ctx.createGain();
  const stop = envelope(amp, when, end, o.amp * level, o.env);
  const car = osc(ctx, o.carrier ?? "sine", f);
  const mod = osc(ctx, "sine", f * o.ratio);
  const mg = ctx.createGain();
  mg.gain.setValueAtTime(f * o.index, when);
  mg.gain.setTargetAtTime(f * (o.indexTo ?? o.index * 0.2), when, o.indexTau ?? 0.3);
  mod.connect(mg).connect(car.frequency);
  let chain: AudioNode = car;
  if (o.drive && o.drive > 1) chain = chain.connect(shaper(ctx, o.drive));
  if (o.lp) chain = chain.connect(filter(ctx, "lowpass", o.lp, 0.6));
  chain.connect(amp).connect(out);
  run([car, mod], when, stop);
  return stop;
}

/** The six square waves of the classic analog drum machine hi-hat, through a high band. */
export function metal(ctx: BaseAudioContext, out: AudioNode, when: number, level: number, decay: number, tm = 1,
  bp = 10000, hp = 7000): number {
  const sum = gain(ctx, 1 / 6);
  const nodes = [205.3, 304.4, 369.6, 522.7, 540, 800].map((fr) => {
    const s = osc(ctx, "square", fr * tm);
    s.connect(sum);
    return s;
  });
  const g = ctx.createGain();
  g.gain.setValueAtTime(0, when);
  g.gain.linearRampToValueAtTime(level, when + 0.001);
  g.gain.setTargetAtTime(0, when + 0.001, decay);
  sum.connect(filter(ctx, "bandpass", bp * tm, 0.8)).connect(filter(ctx, "highpass", hp * tm, 0.7)).connect(g).connect(out);
  const stop = when + decay * 7;
  run(nodes, when, stop);
  return stop;
}

/** A buffer of sparse clicks (vinyl crackle, rain, a rain stick), cached. */
const crackleCache = new WeakMap<BaseAudioContext, Map<string, AudioBuffer>>();
export function crackle(ctx: BaseAudioContext, perSecond: number, seed: number, seconds = 4): AudioBuffer {
  let m = crackleCache.get(ctx);
  if (!m) crackleCache.set(ctx, (m = new Map()));
  const key = `${perSecond}:${seed}:${seconds}`;
  let b = m.get(key);
  if (!b) {
    const sr = ctx.sampleRate;
    b = ctx.createBuffer(1, Math.round(sr * seconds), sr);
    const d = b.getChannelData(0);
    const r = rng(seed);
    const count = Math.round(perSecond * seconds);
    for (let k = 0; k < count; k++) {
      const at = Math.floor(r() * (d.length - 200));
      const a = (0.2 + 0.8 * r() * r()) * (r() < 0.5 ? -1 : 1);
      const len = 3 + Math.floor(r() * 40);
      for (let i = 0; i < len; i++) d[at + i] += a * Math.exp(-i / (len / 4)) * (r() * 2 - 1);
    }
    m.set(key, b);
  }
  return b;
}
