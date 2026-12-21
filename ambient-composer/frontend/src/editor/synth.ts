/**
 * Instruments, made in the browser with Web Audio. Every sound is built from oscillators, filters, noise and a
 * plucked-string model, so it works the same live (AudioContext) and when the song is rendered for export
 * (OfflineAudioContext): what you hear is what you get.
 */
import type { EdInstrument } from "../types";

export interface InstrumentInfo {
  id: EdInstrument;
  name: string;
  group: "Keys" | "Strings & winds" | "Synth" | "Bass" | "Percussion";
  range: [number, number]; // a comfortable range (MIDI) for the piano roll's start position
  hint: string;
}

export const INSTRUMENTS: InstrumentInfo[] = [
  { id: "piano", name: "Piano", group: "Keys", range: [48, 84], hint: "Grand piano, rings out" },
  { id: "keys", name: "Electric piano", group: "Keys", range: [48, 79], hint: "Soft bell-like keys, great for R&B and lo-fi" },
  { id: "organ", name: "Organ", group: "Keys", range: [48, 79], hint: "Holds as long as the note" },
  { id: "bell", name: "Bells", group: "Keys", range: [60, 96], hint: "Glassy, long ring" },
  { id: "marimba", name: "Marimba", group: "Keys", range: [55, 88], hint: "Short wooden mallet hits" },
  { id: "strings", name: "Strings", group: "Strings & winds", range: [43, 84], hint: "Section strings, slow swell" },
  { id: "guitar", name: "Guitar", group: "Strings & winds", range: [40, 76], hint: "Plucked nylon-style string" },
  { id: "brass", name: "Brass", group: "Strings & winds", range: [48, 79], hint: "Bright stabs and swells" },
  { id: "flute", name: "Flute", group: "Strings & winds", range: [60, 96], hint: "Breathy, with vibrato" },
  { id: "pad", name: "Pad", group: "Synth", range: [48, 79], hint: "Wide, slow, ambient chords" },
  { id: "lead", name: "Synth lead", group: "Synth", range: [55, 88], hint: "Cuts through for melodies" },
  { id: "pluck", name: "Synth pluck", group: "Synth", range: [55, 88], hint: "Short and bright, made for arpeggios" },
  { id: "bass", name: "Bass", group: "Bass", range: [28, 55], hint: "Round electric bass" },
  { id: "808", name: "808", group: "Bass", range: [24, 48], hint: "Long sub bass with a punchy start" },
  { id: "drums", name: "Drum kit", group: "Percussion", range: [36, 51], hint: "Kick, snare, claps, hats, toms, cymbals" },
];
export const INST = Object.fromEntries(INSTRUMENTS.map((i) => [i.id, i])) as Record<EdInstrument, InstrumentInfo>;

/** The drum kit's pieces (General MIDI numbers), top row first. */
export const DRUMS: { p: number; name: string }[] = [
  { p: 49, name: "Crash" },
  { p: 51, name: "Ride" },
  { p: 46, name: "Open hat" },
  { p: 42, name: "Closed hat" },
  { p: 70, name: "Shaker" },
  { p: 48, name: "High tom" },
  { p: 45, name: "Mid tom" },
  { p: 41, name: "Low tom" },
  { p: 37, name: "Rim" },
  { p: 39, name: "Clap" },
  { p: 38, name: "Snare" },
  { p: 36, name: "Kick" },
];

/** How a note is shaped at play time (from the track's settings). */
export interface Voice {
  tone: number; // 0–1, darker to brighter
  attack: number; // 0–1, softer start
}

const hz = (m: number) => 440 * Math.pow(2, (m - 69) / 12);
const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));

// ------------------------------------------------------------- shared buffers
const noiseCache = new WeakMap<BaseAudioContext, AudioBuffer>();
function noise(ctx: BaseAudioContext): AudioBuffer {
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
function wave(ctx: BaseAudioContext, name: string, amps: number[]): PeriodicWave {
  let m = waveCache.get(ctx);
  if (!m) waveCache.set(ctx, (m = new Map()));
  let w = m.get(name);
  if (!w) {
    const real = new Float32Array(amps.length + 1);
    const imag = new Float32Array(amps.length + 1);
    amps.forEach((a, i) => (imag[i + 1] = a));
    w = ctx.createPeriodicWave(real, imag);
    m.set(name, w);
  }
  return w;
}

/** Plucked string (Karplus–Strong), one buffer per pitch and brightness. */
const stringCache = new Map<string, AudioBuffer>();
function pluckedString(ctx: BaseAudioContext, midi: number, bright: number): AudioBuffer {
  const sr = ctx.sampleRate;
  const key = `${sr}:${midi}:${Math.round(bright * 4)}`;
  let b = stringCache.get(key);
  if (b) return b;
  const f = hz(midi);
  const n = Math.round(sr * clamp(3.2 - (midi - 40) * 0.035, 1.2, 3.2));
  b = new AudioBuffer({ length: n, numberOfChannels: 1, sampleRate: sr });
  const out = b.getChannelData(0);
  const period = sr / f;
  const L = Math.floor(period);
  const frac = period - L; // allpass-free fractional delay by linear interpolation keeps it in tune
  const buf = new Float32Array(L + 2);
  let s = midi * 7919;
  const pickPos = 0.18;
  for (let i = 0; i < buf.length; i++) {
    s = (s * 1103515245 + 12345) & 0x7fffffff;
    buf[i] = (s / 0x7fffffff) * 2 - 1;
  }
  // pluck position comb, and a softer pluck when darker
  const lp = 0.25 + 0.55 * bright;
  for (let k = 0; k < 2; k++) for (let i = 1; i < buf.length; i++) buf[i] = buf[i - 1] + lp * (buf[i] - buf[i - 1]);
  const pp = Math.max(1, Math.round(L * pickPos));
  for (let i = buf.length - 1; i >= pp; i--) buf[i] -= buf[i - pp];
  const decay = clamp(0.996 + bright * 0.0025 - (midi - 52) * 0.00004, 0.99, 0.9993);
  let idx = 0;
  let prev = 0;
  for (let i = 0; i < n; i++) {
    const a = buf[idx % buf.length];
    const nxt = buf[(idx + 1) % buf.length];
    const v = a + (nxt - a) * frac;
    out[i] = v;
    const y = decay * 0.5 * (v + prev);
    prev = v;
    buf[idx % buf.length] = y;
    idx++;
    if (idx >= L + 1) idx = 0;
  }
  let peak = 0;
  for (let i = 0; i < n; i++) peak = Math.max(peak, Math.abs(out[i]));
  if (peak > 0) for (let i = 0; i < n; i++) out[i] /= peak;
  stringCache.set(key, b);
  return b;
}

// ------------------------------------------------------------- building blocks
interface Env {
  a: number; // attack s
  d: number; // decay s (time constant)
  s: number; // sustain level 0–1
  r: number; // release s (time constant)
}

/** A gain envelope: rises, decays towards the sustain level, then releases after `end`. Returns when it's silent. */
function envelope(g: GainNode, when: number, end: number, peak: number, e: Env): number {
  const p = g.gain;
  p.setValueAtTime(0, when);
  const top = when + Math.max(0.002, e.a);
  p.linearRampToValueAtTime(peak, top);
  const holdEnd = Math.max(top, end);
  if (e.s < 1) p.setTargetAtTime(peak * e.s, top, e.d);
  // the level reached at note-off, then release
  const atEnd = e.s >= 1 ? peak : peak * (e.s + (1 - e.s) * Math.exp(-(holdEnd - top) / e.d));
  p.setValueAtTime(atEnd, holdEnd);
  p.setTargetAtTime(0, holdEnd, e.r);
  return holdEnd + e.r * 6;
}

function osc(ctx: BaseAudioContext, type: OscillatorType | PeriodicWave, f: number, detune = 0): OscillatorNode {
  const o = ctx.createOscillator();
  if (type instanceof PeriodicWave) o.setPeriodicWave(type);
  else o.type = type;
  o.frequency.value = f;
  o.detune.value = detune;
  return o;
}

function filter(ctx: BaseAudioContext, type: BiquadFilterType, f: number, q = 0.7): BiquadFilterNode {
  const b = ctx.createBiquadFilter();
  b.type = type;
  b.frequency.value = clamp(f, 20, ctx.sampleRate / 2 - 100);
  b.Q.value = q;
  return b;
}

function noiseSrc(ctx: BaseAudioContext): AudioBufferSourceNode {
  const s = ctx.createBufferSource();
  s.buffer = noise(ctx);
  s.loop = true;
  return s;
}

/** Start sources at `when` and stop them at `stop` (so nothing keeps running). */
function run(nodes: AudioScheduledSourceNode[], when: number, stop: number, offset?: number) {
  for (const n of nodes) {
    if (n instanceof AudioBufferSourceNode && offset !== undefined) n.start(when, offset);
    else n.start(when);
    n.stop(stop);
  }
}

// ------------------------------------------------------------- melodic voices
/**
 * Plays one note into `out`. `when` and `dur` are in seconds of the context's clock; `vel` is 0–1.
 * Returns the time the sound has fully died away.
 */
export function playNote(ctx: BaseAudioContext, out: AudioNode, inst: EdInstrument, midi: number, when: number,
  dur: number, vel: number, v: Voice): number {
  if (inst === "drums") return playDrum(ctx, out, midi, when, vel, v);
  const f = hz(midi);
  const end = when + Math.max(0.03, dur);
  const bright = Math.pow(2, (v.tone - 0.5) * 3); // 0.35x–2.8x filter
  const soft = v.attack * v.attack * 0.6; // extra attack time
  const level = 0.12 + 0.88 * Math.pow(vel, 1.4);
  const amp = ctx.createGain();
  amp.connect(out);
  let stop: number;

  switch (inst) {
    case "piano": {
      const w = wave(ctx, "piano", [1, 0.55, 0.32, 0.22, 0.12, 0.09, 0.05, 0.035, 0.02, 0.012]);
      const o1 = osc(ctx, w, f, -2);
      const o2 = osc(ctx, w, f, 2.5);
      const lp = filter(ctx, "lowpass", f * (3 + 9 * vel) * bright, 0.5);
      lp.frequency.setTargetAtTime(Math.max(f * 1.5, 300) * bright, when + 0.01, 0.35 + 30 / f);
      o1.connect(lp);
      o2.connect(lp);
      lp.connect(amp);
      const ring = clamp(3.5 - (midi - 48) * 0.06, 0.6, 4.5);
      stop = envelope(amp, when, end, level * 0.2, { a: 0.003 + soft, d: ring * 0.45, s: 0, r: 0.12 });
      // hammer
      const hn = noiseSrc(ctx);
      const hb = filter(ctx, "bandpass", Math.min(f * 6, 6000), 1.2);
      const hg = ctx.createGain();
      hg.gain.setValueAtTime(level * 0.05 * bright, when);
      hg.gain.exponentialRampToValueAtTime(0.0001, when + 0.03);
      hn.connect(hb).connect(hg).connect(out);
      run([hn], when, when + 0.05);
      run([o1, o2], when, stop);
      break;
    }
    case "keys": {
      // FM electric piano: a sine carrier, a decaying modulator, and a tine "ping"
      const car = osc(ctx, "sine", f);
      const mod = osc(ctx, "sine", f);
      const mg = ctx.createGain();
      const idx = f * (1.2 + 2.5 * vel) * bright;
      mg.gain.setValueAtTime(idx, when);
      mg.gain.setTargetAtTime(idx * 0.15, when, 0.35);
      mod.connect(mg).connect(car.frequency);
      const tine = osc(ctx, "sine", f * 14);
      const tg = ctx.createGain();
      tg.gain.setValueAtTime(level * 0.04 * bright, when);
      tg.gain.setTargetAtTime(0, when, 0.04);
      tine.connect(tg).connect(out);
      car.connect(amp);
      const ring = clamp(2.6 - (midi - 48) * 0.04, 0.8, 3);
      stop = envelope(amp, when, end, level * 0.34, { a: 0.004 + soft, d: ring, s: 0.05, r: 0.18 });
      // gentle tremolo
      const tr = osc(ctx, "sine", 4.6);
      const trg = ctx.createGain();
      trg.gain.value = level * 0.02;
      tr.connect(trg).connect(amp.gain);
      run([car, mod, tine, tr], when, stop);
      break;
    }
    case "organ": {
      const w = wave(ctx, "organ", [1, 0.8, 0.5, 0.45, 0, 0.3, 0, 0.25, 0, 0, 0, 0.12, 0, 0, 0, 0.08]);
      const o = osc(ctx, w, f);
      const lp = filter(ctx, "lowpass", 5000 * bright, 0.4);
      o.connect(lp).connect(amp);
      stop = envelope(amp, when, end, level * 0.16, { a: 0.008 + soft, d: 1, s: 1, r: 0.05 });
      const lfo = osc(ctx, "sine", 6.2);
      const lg = ctx.createGain();
      lg.gain.value = 6;
      lfo.connect(lg).connect(o.detune);
      run([o, lfo], when, stop);
      break;
    }
    case "strings":
    case "pad": {
      const pad = inst === "pad";
      const lp = filter(ctx, "lowpass", (pad ? 1400 : 2600) * bright, pad ? 1.2 : 0.6);
      const voices = [-11, -4, 4, 11].map((dt) => osc(ctx, "sawtooth", f, dt));
      if (pad) voices.push(osc(ctx, "sawtooth", f / 2, 3));
      voices.forEach((o) => o.connect(lp));
      lp.connect(amp);
      const lfo = osc(ctx, "sine", pad ? 0.18 : 5.2);
      const lg = ctx.createGain();
      if (pad) {
        lg.gain.value = 500 * bright;
        lfo.connect(lg).connect(lp.frequency);
      } else {
        lg.gain.setValueAtTime(0, when);
        lg.gain.linearRampToValueAtTime(9, when + 0.5);
        voices.forEach((o) => lg.connect(o.detune));
        lfo.connect(lg);
      }
      stop = envelope(amp, when, end, level * (pad ? 0.07 : 0.075),
        { a: (pad ? 0.5 : 0.18) + soft, d: 1, s: 1, r: pad ? 0.6 : 0.25 });
      run([...voices, lfo], when, stop);
      break;
    }
    case "brass": {
      const o1 = osc(ctx, "sawtooth", f, -5);
      const o2 = osc(ctx, "sawtooth", f, 5);
      const lp = filter(ctx, "lowpass", f, 1.5);
      const peakF = Math.min(f * (4 + 6 * vel) * bright, 9000);
      lp.frequency.setValueAtTime(f, when);
      lp.frequency.linearRampToValueAtTime(peakF, when + 0.06 + soft);
      lp.frequency.setTargetAtTime(peakF * 0.55, when + 0.08 + soft, 0.3);
      o1.connect(lp);
      o2.connect(lp);
      lp.connect(amp);
      stop = envelope(amp, when, end, level * 0.12, { a: 0.03 + soft, d: 0.4, s: 0.8, r: 0.12 });
      run([o1, o2], when, stop);
      break;
    }
    case "flute": {
      const o = osc(ctx, "sine", f);
      const o2 = osc(ctx, "triangle", f * 2);
      const g2 = ctx.createGain();
      g2.gain.value = 0.12 * bright;
      o2.connect(g2).connect(amp);
      o.connect(amp);
      const br = noiseSrc(ctx);
      const bp = filter(ctx, "bandpass", f * 2, 2);
      const bg = ctx.createGain();
      bg.gain.value = 0.18 * bright;
      br.connect(bp).connect(bg).connect(amp);
      const vib = osc(ctx, "sine", 5);
      const vg = ctx.createGain();
      vg.gain.setValueAtTime(0, when);
      vg.gain.linearRampToValueAtTime(14, when + 0.45);
      vib.connect(vg);
      vg.connect(o.detune);
      vg.connect(o2.detune);
      stop = envelope(amp, when, end, level * 0.22, { a: 0.07 + soft, d: 1, s: 1, r: 0.1 });
      run([o, o2, vib], when, stop);
      run([br], when, stop, (midi % 7) * 0.1);
      break;
    }
    case "lead": {
      const o1 = osc(ctx, "sawtooth", f, -7);
      const o2 = osc(ctx, "square", f, 7);
      const lp = filter(ctx, "lowpass", Math.min(f * 8 * bright, 12000), 2);
      o1.connect(lp);
      o2.connect(lp);
      lp.connect(amp);
      const vib = osc(ctx, "sine", 5.5);
      const vg = ctx.createGain();
      vg.gain.setValueAtTime(0, when);
      vg.gain.linearRampToValueAtTime(12, when + 0.35);
      vib.connect(vg);
      vg.connect(o1.detune);
      vg.connect(o2.detune);
      stop = envelope(amp, when, end, level * 0.09, { a: 0.006 + soft, d: 0.5, s: 0.85, r: 0.08 });
      run([o1, o2, vib], when, stop);
      break;
    }
    case "pluck": {
      const o1 = osc(ctx, "sawtooth", f, -6);
      const o2 = osc(ctx, "sawtooth", f, 6);
      const lp = filter(ctx, "lowpass", 200, 3);
      const top = Math.min(f * (8 + 10 * vel) * bright, 14000);
      lp.frequency.setValueAtTime(top, when);
      lp.frequency.setTargetAtTime(Math.max(f, 200), when, 0.06 + soft * 0.2);
      o1.connect(lp);
      o2.connect(lp);
      lp.connect(amp);
      stop = envelope(amp, when, end, level * 0.13, { a: 0.002 + soft, d: 0.25, s: 0, r: 0.08 });
      run([o1, o2], when, stop);
      break;
    }
    case "guitar": {
      const s = ctx.createBufferSource();
      s.buffer = pluckedString(ctx, midi, clamp(v.tone, 0, 1));
      const lp = filter(ctx, "lowpass", 7000 * bright, 0.5);
      s.connect(lp).connect(amp);
      stop = envelope(amp, when, Math.min(end, when + s.buffer.duration), level * 0.4,
        { a: 0.001 + soft, d: 1, s: 1, r: 0.07 });
      run([s], when, Math.min(stop, when + s.buffer.duration));
      break;
    }
    case "bell": {
      // FM with an inharmonic ratio
      const car = osc(ctx, "sine", f);
      const mod = osc(ctx, "sine", f * 3.5);
      const mg = ctx.createGain();
      mg.gain.setValueAtTime(f * 3 * bright * (0.5 + vel), when);
      mg.gain.setTargetAtTime(f * 0.3, when, 0.6);
      mod.connect(mg).connect(car.frequency);
      car.connect(amp);
      stop = envelope(amp, when, end, level * 0.22, { a: 0.002 + soft, d: 1.6, s: 0, r: 1.2 });
      run([car, mod], when, stop);
      break;
    }
    case "marimba": {
      const parts: [number, number, number][] = [[1, 1, 0.5], [3.93, 0.25 * bright, 0.08], [9.2, 0.08 * bright, 0.03]];
      for (const [ratio, a, tau] of parts) {
        if (f * ratio > ctx.sampleRate / 2.2) continue;
        const o = osc(ctx, "sine", f * ratio);
        const g = ctx.createGain();
        const t = tau * clamp(1.6 - (midi - 60) * 0.02, 0.5, 2);
        g.gain.setValueAtTime(0, when);
        g.gain.linearRampToValueAtTime(a * level * 0.38, when + 0.002 + soft * 0.1);
        g.gain.setTargetAtTime(0, when + 0.003, t);
        o.connect(g).connect(out);
        run([o], when, when + t * 8);
      }
      stop = when + 0.5 * 8;
      amp.disconnect();
      break;
    }
    case "bass": {
      const o1 = osc(ctx, "sawtooth", f);
      const sub = osc(ctx, "sine", f);
      const lp = filter(ctx, "lowpass", 200, 1);
      const top = Math.min(f * (6 + 6 * vel) * bright, 5000);
      lp.frequency.setValueAtTime(top, when);
      lp.frequency.setTargetAtTime(Math.max(f * 2.5, 150) * bright, when, 0.08);
      o1.connect(lp).connect(amp);
      const sg = ctx.createGain();
      sg.gain.value = 0.9;
      sub.connect(sg).connect(amp);
      stop = envelope(amp, when, end, level * 0.2, { a: 0.004 + soft, d: 0.8, s: 0.55, r: 0.06 });
      run([o1, sub], when, stop);
      break;
    }
    case "808": {
      const o = osc(ctx, "sine", f);
      o.frequency.setValueAtTime(f * 2.4, when);
      o.frequency.exponentialRampToValueAtTime(f, when + 0.045);
      const sh = ctx.createWaveShaper();
      const drive = 1 + 5 * v.tone;
      const curve = new Float32Array(1024);
      for (let i = 0; i < curve.length; i++) {
        const x = (i / (curve.length - 1)) * 2 - 1;
        curve[i] = Math.tanh(x * drive) / Math.tanh(drive);
      }
      sh.curve = curve;
      o.connect(sh).connect(amp);
      const tail = clamp(1.8 - (midi - 30) * 0.03, 0.6, 2.2);
      stop = envelope(amp, when, end, level * 0.42, { a: 0.002 + soft * 0.3, d: tail, s: 0.4, r: 0.12 });
      run([o], when, stop);
      break;
    }
    default:
      stop = when;
  }
  return stop;
}

// ------------------------------------------------------------- drum kit
function playDrum(ctx: BaseAudioContext, out: AudioNode, p: number, when: number, vel: number, v: Voice): number {
  const level = 0.15 + 0.85 * Math.pow(vel, 1.3);
  const bright = Math.pow(2, (v.tone - 0.5) * 2);
  const g = ctx.createGain();
  g.connect(out);
  const hit = (src: AudioScheduledSourceNode, node: AudioNode, peak: number, tau: number, a = 0.001) => {
    const e = ctx.createGain();
    e.gain.setValueAtTime(0, when);
    e.gain.linearRampToValueAtTime(peak * level, when + a);
    e.gain.setTargetAtTime(0, when + a, tau);
    src.connect(node);
    node.connect(e).connect(g);
    run([src], when, when + a + tau * 7, src instanceof AudioBufferSourceNode ? (p % 5) * 0.27 : undefined);
    return when + a + tau * 7;
  };
  const tom = (f: number) => {
    const o = osc(ctx, "sine", f);
    o.frequency.setValueAtTime(f * 1.6, when);
    o.frequency.exponentialRampToValueAtTime(f, when + 0.06);
    return hit(o, ctx.createGain(), 0.55, 0.16);
  };
  switch (p) {
    case 36: {
      const o = osc(ctx, "sine", 52);
      o.frequency.setValueAtTime(160 * Math.sqrt(bright), when);
      o.frequency.exponentialRampToValueAtTime(50, when + 0.07);
      const end = hit(o, ctx.createGain(), 0.95, 0.12);
      const c = noiseSrc(ctx);
      hit(c, filter(ctx, "highpass", 2500, 0.7), 0.12 * bright, 0.006);
      return end;
    }
    case 38: {
      const o = osc(ctx, "triangle", 190);
      o.frequency.setValueAtTime(260, when);
      o.frequency.exponentialRampToValueAtTime(180, when + 0.04);
      hit(o, ctx.createGain(), 0.45, 0.06);
      return hit(noiseSrc(ctx), filter(ctx, "bandpass", 3200 * bright, 0.6), 0.75, 0.09);
    }
    case 39: {
      // three quick bursts and a tail
      const bp = filter(ctx, "bandpass", 1300 * bright, 1.2);
      const n = noiseSrc(ctx);
      const e = ctx.createGain();
      e.gain.setValueAtTime(0, when);
      for (let k = 0; k < 3; k++) {
        e.gain.setValueAtTime(level * 0.9, when + k * 0.011);
        e.gain.setTargetAtTime(0.05, when + k * 0.011 + 0.001, 0.003);
      }
      e.gain.setValueAtTime(level * 0.8, when + 0.034);
      e.gain.setTargetAtTime(0, when + 0.035, 0.07);
      n.connect(bp).connect(e).connect(g);
      run([n], when, when + 0.6, 0.31);
      return when + 0.6;
    }
    case 37: {
      const o = osc(ctx, "triangle", 420);
      hit(o, filter(ctx, "highpass", 300), 0.5, 0.012);
      return hit(noiseSrc(ctx), filter(ctx, "bandpass", 2400 * bright, 2), 0.4, 0.015);
    }
    case 42:
      return hit(noiseSrc(ctx), filter(ctx, "highpass", 7000 * bright, 0.8), 0.32, 0.028);
    case 46:
      return hit(noiseSrc(ctx), filter(ctx, "highpass", 6500 * bright, 0.8), 0.28, 0.22);
    case 70:
      return hit(noiseSrc(ctx), filter(ctx, "bandpass", 6000 * bright, 1.5), 0.3, 0.035, 0.012);
    case 41:
      return tom(90);
    case 45:
      return tom(130);
    case 48:
      return tom(180);
    case 49: {
      hit(noiseSrc(ctx), filter(ctx, "bandpass", 5000 * bright, 0.5), 0.25, 0.12);
      return hit(noiseSrc(ctx), filter(ctx, "highpass", 4500 * bright, 0.6), 0.32, 0.75);
    }
    case 51: {
      const o = osc(ctx, "square", 5200 * bright);
      hit(o, filter(ctx, "highpass", 4000), 0.04, 0.4);
      return hit(noiseSrc(ctx), filter(ctx, "highpass", 8000 * bright, 0.8), 0.16, 0.45);
    }
    default:
      return tom(110);
  }
}

/** The metronome's click (not part of the export). */
export function click(ctx: BaseAudioContext, out: AudioNode, when: number, accent: boolean) {
  const o = osc(ctx, "sine", accent ? 1760 : 1320);
  const g = ctx.createGain();
  g.gain.setValueAtTime(0, when);
  g.gain.linearRampToValueAtTime(accent ? 0.35 : 0.22, when + 0.001);
  g.gain.setTargetAtTime(0, when + 0.001, 0.012);
  o.connect(g).connect(out);
  o.start(when);
  o.stop(when + 0.1);
}

/** A generated reverb tail (stereo, decaying noise): no files to download. */
export function reverbImpulse(ctx: BaseAudioContext, seconds = 2.4): AudioBuffer {
  const sr = ctx.sampleRate;
  const n = Math.round(sr * seconds);
  const b = ctx.createBuffer(2, n, sr);
  for (let c = 0; c < 2; c++) {
    const d = b.getChannelData(c);
    let s = 777 + c * 991;
    let lp = 0;
    for (let i = 0; i < n; i++) {
      s = (s * 1103515245 + 12345) & 0x7fffffff;
      const w = (s / 0x7fffffff) * 2 - 1;
      const t = i / sr;
      const damp = 0.55 - 0.35 * Math.min(1, t / seconds); // darker as it fades
      lp += damp * (w - lp);
      const pre = t < 0.012 ? 0 : 1;
      d[i] = pre * lp * Math.exp(-t * 3.1) * 0.6;
    }
  }
  return b;
}
