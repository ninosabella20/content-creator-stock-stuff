/**
 * The Editor's sound library: every instrument and kit, each one a recipe made from the building blocks in
 * dsp.ts. Nothing is downloaded; it is all synthesized, the same way in the preview and in the export.
 */
import {
  VOWELS, clamp, crackle, filter, fm, gain, hz, metal, modal, noiseHit, noiseSrc, osc, pluckedString, pulse, rng,
  run, shaper, synth, toneHit, wave, type Env, type Mode, type ModalOpts, type NoiseOpts, type PluckOpts,
  type SynthOpts, type ToneOpts,
} from "./dsp";

export type Group =
  | "Keys" | "Mallets & bells" | "Guitars & plucked" | "Strings & orchestra" | "Winds & brass" | "Voices"
  | "Synth" | "Bass" | "Drum kits" | "Found sounds" | "World percussion" | "FX" | "Your sounds";
export const GROUPS: Group[] = [
  "Keys", "Mallets & bells", "Guitars & plucked", "Strings & orchestra", "Winds & brass", "Voices", "Synth", "Bass",
  "Drum kits", "Found sounds", "World percussion", "FX", "Your sounds",
];

export type Role = "kick" | "snare" | "clap" | "hat" | "open" | "perc";

/** Everything a recipe needs to make one note. */
export interface Note {
  ctx: BaseAudioContext;
  out: AudioNode;
  midi: number;
  f: number; // Hz
  when: number;
  end: number; // when the note is let go
  dur: number;
  vel: number;
  level: number; // loudness from the velocity
  bright: number; // the Tone control as a multiplier: 0.35 (dark) – 2.8 (bright)
  soft: number; // extra attack time from Soft start
  tm: number; // a kit's tuning as a frequency multiplier
  bpm: number;
}

export interface Piece {
  p: number;
  name: string;
  role?: Role;
  play?: (n: Note) => number;
  gain?: number; // level trim
}

export interface InstrumentInfo {
  id: string;
  name: string;
  group: Group;
  range: [number, number];
  hint: string;
  kit?: boolean;
  pieces?: Piece[];
  play?: (n: Note) => number;
  gain?: number; // level trim, set by measuring every sound
}

// ------------------------------------------------------------- shorthands
const at = (n: Note, dt: number): Note => ({ ...n, when: n.when + dt });
const M = (n: Note, f: number, modes: Mode[], o?: ModalOpts, amp = 1) => modal(n.ctx, n.out, f, n.when, n.end, n.level * amp, modes, o);
const N = (n: Note, o: NoiseOpts, amp = 1) => noiseHit(n.ctx, n.out, n.when, n.level * amp, o);
const T = (n: Note, o: ToneOpts, amp = 1) => toneHit(n.ctx, n.out, n.when, n.level * amp, o);
const S = (n: Note, o: SynthOpts, f = n.f) => synth(n.ctx, n.out, f, n.when, n.end, n.level, o);
const env = (a: number, d: number, s: number, r: number): Env => ({ a, d, s, r });
const mx = (...xs: number[]) => Math.max(...xs);
/** Higher notes ring shorter. */
const ring = (n: Note, base: number, perOct = 0.7) => base * Math.pow(perOct, (n.midi - 60) / 12);

interface PluckRecipe extends PluckOpts {
  amp: number;
  lp?: number; // Hz, scaled by Tone
  hp?: number;
  drive?: number;
  double?: { cents: number; delay: number; gain: number }; // a second string (mandolin, 12-string)
  octave?: number; // level of a string an octave up (harpsichord's 4-foot)
  body?: [number, number, number][]; // resonances of the instrument's body, added to the string
  bend?: { from: number; time: number };
  gate?: number; // how fast it stops when let go
  sweep?: { from: number; to: number; time: number; q: number; gain: number }; // a sitar's buzzing bridge
}

function pluck(n: Note, o: PluckRecipe): number {
  const { ctx } = n;
  const strings: { midi: number; rate: number; delay: number; g: number }[] = [{ midi: n.midi, rate: 1, delay: 0, g: 1 }];
  if (o.double) strings.push({ midi: n.midi, rate: Math.pow(2, o.double.cents / 1200), delay: o.double.delay, g: o.double.gain });
  if (o.octave) strings.push({ midi: n.midi + 12, rate: 1, delay: 0, g: o.octave });
  const amp = ctx.createGain();
  const mixIn = gain(ctx, 1);
  let stop = n.when;
  for (const s of strings) {
    if (s.midi > 120) continue;
    const src = ctx.createBufferSource();
    src.buffer = pluckedString(ctx, s.midi, { bright: clamp(o.bright * Math.sqrt(n.bright), 0, 1), pick: o.pick, sustain: o.sustain });
    src.playbackRate.value = s.rate;
    if (o.bend) {
      src.playbackRate.setValueAtTime(s.rate * o.bend.from, n.when + s.delay);
      src.playbackRate.exponentialRampToValueAtTime(s.rate, n.when + s.delay + o.bend.time);
    }
    src.connect(gain(ctx, s.g)).connect(mixIn);
    const len = src.buffer.duration / s.rate;
    const st = Math.min(n.end + (o.gate ?? 0.07) * 6, n.when + s.delay + len);
    run([src], n.when + s.delay, st);
    stop = mx(stop, st);
  }
  let chain: AudioNode = mixIn;
  if (o.drive && o.drive > 1) chain = chain.connect(shaper(ctx, o.drive)).connect(gain(ctx, 1 / Math.sqrt(o.drive)));
  if (o.body) {
    const sum = gain(ctx, 1);
    chain.connect(sum);
    for (const [f, q, g] of o.body) chain.connect(filter(ctx, "bandpass", f, q)).connect(gain(ctx, g)).connect(sum);
    chain = sum;
  }
  if (o.sweep) {
    const w = o.sweep;
    const bp = filter(ctx, "bandpass", w.from, w.q);
    bp.frequency.exponentialRampToValueAtTime(w.to, n.when + w.time);
    const sum = gain(ctx, 1);
    chain.connect(sum);
    chain.connect(shaper(ctx, 4)).connect(bp).connect(gain(ctx, w.gain)).connect(sum);
    chain = sum;
  }
  if (o.hp) chain = chain.connect(filter(ctx, "highpass", o.hp, 0.7));
  if (o.lp) chain = chain.connect(filter(ctx, "lowpass", o.lp * n.bright, 0.6));
  chain.connect(amp).connect(n.out);
  amp.gain.setValueAtTime(0, n.when);
  amp.gain.linearRampToValueAtTime(o.amp * n.level, n.when + 0.001 + n.soft);
  amp.gain.setValueAtTime(o.amp * n.level, mx(n.end, n.when + 0.002 + n.soft));
  amp.gain.setTargetAtTime(0, mx(n.end, n.when + 0.002 + n.soft), o.gate ?? 0.07);
  return stop;
}

/** A sung voice (or a choir of them) shaped into a vowel. */
function voice(n: Note, vowel: string, o: { voices: number; amp: number; env: Env; vib?: number; to?: string; time?: number;
  glide?: { from: number; time: number }; breath?: number }): number {
  const shift = clamp(1 + (n.midi - 57) * 0.008, 0.9, 1.25); // higher voices have higher formants
  // a formant narrower than the gap between harmonics would miss them all on high notes: widen it as the note rises
  const fm = (v: string) => VOWELS[v].map(([f, q, g]) => [f * shift, Math.min(q, (f * shift) / Math.max(90, 0.9 * n.f)), g] as [number, number, number]);
  const det = [0, -11, 12, -6, 7].slice(0, o.voices);
  return S(n, {
    oscs: det.map((d, i) => ({ type: i % 2 ? "sawtooth" : pulse(n.ctx, 0.35), detune: d, gain: 1 / o.voices })),
    amp: o.amp, env: o.env, formants: fm(vowel), formantsTo: o.to ? fm(o.to) : undefined, formantTime: o.time,
    vib: { rate: 5.2, depth: o.vib ?? 22, delay: 0.3 }, glide: o.glide,
    noise: o.breath ? { gain: o.breath, type: "bandpass", f: 2500, q: 0.8 } : undefined, lp: 6000 * n.bright,
  });
}

// ------------------------------------------------------------- melodic instruments
const melodic: InstrumentInfo[] = [
  // ----- keys (piano, electric piano and organ are the original voices in synth.ts)
  { id: "piano", name: "Piano", group: "Keys", range: [48, 84], hint: "Grand piano, rings out" },
  { id: "keys", name: "Electric piano", group: "Keys", range: [48, 79], hint: "Soft bell-like keys, great for R&B and lo-fi" },
  { id: "organ", name: "Organ", group: "Keys", range: [48, 79], hint: "Holds as long as the note" },
  {
    id: "lofi-keys", name: "Lo-fi keys", group: "Keys", range: [48, 79], hint: "Warbly, dusty electric piano off an old tape",
    play: (n) => {
      // a slowly wobbling short delay bends the pitch like a stretched tape
      const into = gain(n.ctx, 1);
      const dl = n.ctx.createDelay(0.05);
      dl.delayTime.value = 0.004;
      const wow = osc(n.ctx, "sine", 0.9);
      wow.connect(gain(n.ctx, 0.0015)).connect(dl.delayTime);
      into.connect(dl).connect(filter(n.ctx, "lowpass", 2600 * n.bright, 0.5)).connect(n.out);
      const stop = fm(n.ctx, into, n.f, n.when, n.end, n.level, { ratio: 1, index: 1.6, indexTo: 0.3, indexTau: 0.4, env: env(0.004 + n.soft, 1.6, 0.08, 0.2), amp: 0.42 });
      run([wow], n.when, stop + 0.05);
      return stop + 0.05;
    },
  },
  {
    id: "wurli", name: "Wurly", group: "Keys", range: [48, 79], hint: "Reedy electric piano that barks when played hard",
    play: (n) => fm(n.ctx, n.out, n.f, n.when, n.end, n.level, { ratio: 1, index: 1.2 + 2.5 * n.vel, indexTo: 0.5, indexTau: 0.25, drive: 1 + 4 * n.vel, env: env(0.003 + n.soft, 1.4, 0.15, 0.12), amp: 0.3, lp: 5000 * n.bright }),
  },
  {
    id: "harpsichord", name: "Harpsichord", group: "Keys", range: [41, 84], hint: "Baroque plucked keys, bright and buzzy",
    play: (n) => pluck(n, { bright: 0.95, pick: 0.07, sustain: 0.8, amp: 0.36, octave: 0.35, lp: 9000, hp: 120, gate: 0.05 }),
  },
  {
    id: "clav", name: "Clavinet", group: "Keys", range: [43, 79], hint: "Funky, snappy, percussive keys",
    play: (n) => S(n, { oscs: [{ type: pulse(n.ctx, 0.22) }], amp: 0.2, env: env(0.002 + n.soft, 0.5, 0.25, 0.03),
      filter: { type: "lowpass", f: 3, q: 4, env: { peak: 5 * n.bright, tau: 0.08 } }, hp: 200, drive: 1.6 }),
  },
  {
    id: "toy-piano", name: "Toy piano", group: "Keys", range: [60, 96], hint: "Plinky metal rods in a tiny box",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 0.6)], [3.9, 0.3 * n.bright, 0.15], [9.1, 0.12 * n.bright, 0.04]], { click: { f: 3000, amp: 0.1, decay: 0.004 }, damp: 0.25 }, 0.4),
  },
  {
    id: "music-box", name: "Music box", group: "Keys", range: [64, 100], hint: "Tiny steel comb, sweet and fragile",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 1.6)], [1.003, 0.5, ring(n, 1.6)], [6.27, 0.15 * n.bright, 0.25], [17.55, 0.04 * n.bright, 0.06]], { click: { f: 6000, amp: 0.06, decay: 0.002 } }, 0.38),
  },
  {
    id: "celesta", name: "Celesta", group: "Keys", range: [60, 96], hint: "Soft heavenly bells played from a keyboard",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 1.4)], [2, 0.15, 0.5], [2.76, 0.12 * n.bright, 0.3], [5.4, 0.04 * n.bright, 0.1]], { attack: 0.003 + n.soft, damp: 0.3 }, 0.42),
  },
  {
    id: "accordion", name: "Accordion", group: "Keys", range: [48, 84], hint: "Wheezy musette reeds, a little out of tune on purpose",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -12 }, { type: "sawtooth", detune: 11 }, { type: pulse(n.ctx, 0.3), ratio: 0.5, gain: 0.5 }],
      amp: 0.07, env: env(0.04 + n.soft, 1, 1, 0.08), filter: { f: 6 * n.bright, q: 1.2 }, formants: [[900, 2, 1], [2200, 3, 0.5]], trem: { rate: 5.5, depth: 0.12 } }),
  },
  // ----- mallets & bells
  { id: "bell", name: "Bells", group: "Mallets & bells", range: [60, 96], hint: "Glassy FM bells, long ring" },
  { id: "marimba", name: "Marimba", group: "Mallets & bells", range: [55, 88], hint: "Short wooden mallet hits" },
  {
    id: "vibes", name: "Vibraphone", group: "Mallets & bells", range: [53, 89], hint: "Jazzy metal bars with a slow shimmer",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 2.2, 0.8)], [4, 0.22 * n.bright, 0.5], [10, 0.05 * n.bright, 0.12]], { attack: 0.002 + n.soft, trem: { rate: 5.2, depth: 0.45 }, damp: 0.5, click: { f: 2500, amp: 0.05, decay: 0.003 } }, 0.42),
  },
  {
    id: "xylophone", name: "Xylophone", group: "Mallets & bells", range: [65, 101], hint: "Hard, bright, short wooden bars",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 0.32)], [3, 0.35 * n.bright, 0.09], [6.2, 0.12 * n.bright, 0.03]], { click: { f: 4000, amp: 0.25, decay: 0.003 } }, 0.42),
  },
  {
    id: "glock", name: "Glockenspiel", group: "Mallets & bells", range: [79, 108], hint: "Tiny bright steel bars, cuts through anything",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 1.4)], [2.71, 0.3 * n.bright, 0.5], [5.15, 0.14 * n.bright, 0.2]], { click: { f: 7000, amp: 0.1, decay: 0.002 } }, 0.3),
  },
  {
    id: "kalimba", name: "Kalimba", group: "Mallets & bells", range: [60, 91], hint: "Thumb piano: soft plucked metal tines",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 0.9)], [5.95, 0.12 * n.bright, 0.09], [1.002, 0.4, ring(n, 0.9)]], { attack: 0.002 + n.soft, click: { f: 900, q: 0.8, amp: 0.3, decay: 0.006 } }, 0.45),
  },
  {
    id: "steel-drum", name: "Steel drum", group: "Mallets & bells", range: [55, 88], hint: "Caribbean steel pan, sunny and ringing",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 0.7)], [2, 0.55, 0.45], [3, 0.25 * n.bright, 0.25], [4.02, 0.1 * n.bright, 0.15]], { bend: { from: 0.985, time: 0.025 }, click: { f: 2000, amp: 0.08, decay: 0.004 } }, 0.38),
  },
  {
    id: "handpan", name: "Handpan", group: "Mallets & bells", range: [50, 79], hint: "Hand-played steel dome, warm and dreamy",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 1.8, 0.8)], [2, 0.5, 1.1], [3, 0.14 * n.bright, 0.5], [0.5, 0.06, 1]], { attack: 0.004 + n.soft, click: { f: 700, q: 0.7, amp: 0.15, decay: 0.01 }, beat: 1.5 }, 0.4),
  },
  {
    id: "tubular", name: "Tubular bells", group: "Mallets & bells", range: [60, 79], hint: "Church-like chimes",
    play: (n) => M(n, n.f, [[1, 0.6, 3], [2, 1, 2.6], [3, 0.5, 1.7], [4.2, 0.35 * n.bright, 1], [5.4, 0.2 * n.bright, 0.6], [6.8, 0.1 * n.bright, 0.35]], { click: { f: 3000, amp: 0.1, decay: 0.004 }, beat: 1.2 }, 0.28),
  },
  {
    id: "gamelan", name: "Gamelan", group: "Mallets & bells", range: [55, 84], hint: "Javanese bronze bars with a shimmering beat",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 2.4)], [2.39, 0.35 * n.bright, 1.1], [4.2, 0.15 * n.bright, 0.5]], { beat: 5, click: { f: 1800, amp: 0.1, decay: 0.004 } }, 0.38),
  },
  // ----- guitars & plucked
  { id: "guitar", name: "Nylon guitar", group: "Guitars & plucked", range: [40, 76], hint: "Warm classical guitar" },
  {
    id: "steel-guitar", name: "Acoustic guitar", group: "Guitars & plucked", range: [40, 79], hint: "Steel strings: bright and ringing, great strummed",
    play: (n) => pluck(n, { bright: 0.8, pick: 0.13, sustain: 1.4, amp: 0.4, double: { cents: 3, delay: 0, gain: 0.25 }, body: [[110, 2, 0.6], [220, 3, 0.3]], lp: 8000 }),
  },
  {
    id: "electric", name: "Electric guitar", group: "Guitars & plucked", range: [40, 84], hint: "Clean electric, a little chime",
    play: (n) => pluck(n, { bright: 0.6, pick: 0.22, sustain: 2.2, amp: 0.4, drive: 1.6, lp: 4500, hp: 90, gate: 0.06 }),
  },
  {
    id: "dist-guitar", name: "Distorted guitar", group: "Guitars & plucked", range: [40, 79], hint: "Crunchy rock guitar. Power chords!",
    play: (n) => pluck(n, { bright: 0.75, pick: 0.15, sustain: 3, amp: 0.3, drive: 14, lp: 3400, hp: 120, gate: 0.05, double: { cents: 6, delay: 0.003, gain: 0.6 } }),
  },
  {
    id: "banjo", name: "Banjo", group: "Guitars & plucked", range: [48, 84], hint: "Twangy, short, bluegrass",
    play: (n) => pluck(n, { bright: 1, pick: 0.07, sustain: 0.55, amp: 0.4, body: [[1000, 1.5, 0.8], [2400, 2, 0.4]], hp: 150 }),
  },
  {
    id: "mandolin", name: "Mandolin", group: "Guitars & plucked", range: [55, 88], hint: "Paired steel strings, bright (try Repeat for tremolo)",
    play: (n) => pluck(n, { bright: 0.9, pick: 0.12, sustain: 0.8, amp: 0.34, double: { cents: 5, delay: 0.004, gain: 0.9 }, lp: 7000, hp: 160 }),
  },
  {
    id: "harp", name: "Harp", group: "Guitars & plucked", range: [36, 96], hint: "Round plucked strings that ring on (try an arpeggio)",
    play: (n) => pluck(n, { bright: 0.45, pick: 0.45, sustain: 2.4, amp: 0.45, gate: 0.9, lp: 6000 }),
  },
  {
    id: "koto", name: "Koto", group: "Guitars & plucked", range: [50, 86], hint: "Japanese zither with a pressed bend",
    play: (n) => pluck(n, { bright: 0.75, pick: 0.09, sustain: 1.2, amp: 0.42, bend: { from: 0.985, time: 0.07 }, body: [[700, 2, 0.4]], lp: 7000 }),
  },
  {
    id: "sitar", name: "Sitar", group: "Guitars & plucked", range: [48, 79], hint: "Buzzing Indian strings with that sweeping twang",
    play: (n) => pluck(n, { bright: 0.9, pick: 0.09, sustain: 2.2, amp: 0.34, sweep: { from: 3600, to: 1100, time: 0.45, q: 5, gain: 0.35 }, bend: { from: 0.995, time: 0.1 }, lp: 8000 }),
  },
  {
    id: "ukulele", name: "Ukulele", group: "Guitars & plucked", range: [60, 81], hint: "Small, bright and happy",
    play: (n) => pluck(n, { bright: 0.6, pick: 0.2, sustain: 0.7, amp: 0.42, body: [[380, 2, 0.5]], lp: 5500, hp: 150 }),
  },
  {
    id: "pizzicato", name: "Pizzicato strings", group: "Guitars & plucked", range: [43, 84], hint: "Plucked violins: playful, short",
    play: (n) => pluck(n, { bright: 0.35, pick: 0.3, sustain: 0.35, amp: 0.5, body: [[300, 2, 0.6], [1000, 3, 0.3]], lp: 3500, double: { cents: 7, delay: 0.006, gain: 0.6 } }),
  },
  // ----- strings & orchestra
  { id: "strings", name: "String section", group: "Strings & orchestra", range: [43, 84], hint: "Section strings, slow swell" },
  {
    id: "violin", name: "Violin", group: "Strings & orchestra", range: [55, 96], hint: "Solo violin with expressive vibrato",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -3 }, { type: "sawtooth", detune: 4, gain: 0.6 }], amp: 0.14,
      env: env(0.07 + n.soft, 0.6, 0.85, 0.15), formants: [[300, 3, 0.8], [1000, 3, 0.7], [2600, 4, 0.6], [4200, 5, 0.25]],
      vib: { rate: 5.6, depth: 18, delay: 0.25 }, noise: { gain: 0.02, type: "highpass", f: 3500 }, lp: 7000 * n.bright, hp: 180 }),
  },
  {
    id: "cello", name: "Cello", group: "Strings & orchestra", range: [36, 72], hint: "Deep, warm, singing bowed strings",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -3 }, { type: "sawtooth", detune: 4, gain: 0.6 }], amp: 0.16,
      env: env(0.09 + n.soft, 0.6, 0.85, 0.2), formants: [[200, 2.5, 1], [550, 3, 0.7], [1300, 3, 0.4], [2500, 4, 0.15]],
      vib: { rate: 5, depth: 14, delay: 0.3 }, noise: { gain: 0.015, type: "bandpass", f: 2500, q: 0.6 }, lp: 4500 * n.bright }),
  },
  {
    id: "string-stabs", name: "String stabs", group: "Strings & orchestra", range: [43, 84], hint: "Short, punchy orchestral strings",
    play: (n) => S(n, { oscs: [-10, -3, 4, 11].map((d) => ({ type: "sawtooth" as const, detune: d })), amp: 0.08,
      env: env(0.01 + n.soft, 0.18, 0.25, 0.12), filter: { f: 7 * n.bright, q: 0.7, env: { peak: 1.6, tau: 0.1 }, max: 9000 }, hp: 120 }),
  },
  {
    id: "timpani", name: "Timpani", group: "Strings & orchestra", range: [38, 57], hint: "Tuned orchestral kettle drums",
    play: (n) => mx(
      M(n, n.f, [[1, 1, 1.4], [1.5, 0.6, 0.9], [1.98, 0.35, 0.6], [2.44, 0.2 * n.bright, 0.4]], { bend: { from: 1.03, time: 0.05 }, damp: 0.6 }, 0.5),
      N(n, { type: "lowpass", f: 500, decay: 0.08, amp: 0.4 })),
  },
  {
    id: "orch-hit", name: "Orchestra hit", group: "Strings & orchestra", range: [48, 72], hint: "The giant all-instruments stab of 80s and 90s hip-hop",
    play: (n) => mx(
      S(n, { oscs: [0, 7, 12, 16, 19, 24].map((st, i) => ({ type: (i % 2 ? "square" : "sawtooth") as OscillatorType, ratio: Math.pow(2, st / 12), gain: 1 / (1 + i * 0.3) })),
        amp: 0.07, env: env(0.003, 0.18, 0.05, 0.15), filter: { f: 10 * n.bright, q: 0.8, env: { peak: 2, tau: 0.06 }, max: 10000 } }),
      N(n, { type: "bandpass", f: 1200, q: 0.5, decay: 0.07, amp: 0.25 }),
      T(n, { f: n.f / 2, decay: 0.2, amp: 0.3 })),
  },
  // ----- winds & brass
  { id: "flute", name: "Flute", group: "Winds & brass", range: [60, 96], hint: "Breathy, with vibrato" },
  { id: "brass", name: "Brass section", group: "Winds & brass", range: [48, 79], hint: "Bright stabs and swells" },
  {
    id: "trumpet", name: "Trumpet", group: "Winds & brass", range: [54, 84], hint: "Solo trumpet, bright and brassy",
    play: (n) => S(n, { oscs: [{ type: "sawtooth" }], amp: 0.16, env: env(0.025 + n.soft, 0.4, 0.8, 0.08), glide: { from: 0.985, time: 0.04 },
      filter: { f: 2.5, q: 1.4, env: { peak: 4 * n.bright * (0.6 + n.vel), tau: 0.25, a: 0.04 }, max: 9000 }, formants: [[1200, 2, 1], [2500, 3, 0.6]],
      vib: { rate: 5.5, depth: 10, delay: 0.3 } }),
  },
  {
    id: "horn", name: "French horn", group: "Winds & brass", range: [41, 77], hint: "Round, noble, cinematic brass",
    play: (n) => S(n, { oscs: [{ type: "sawtooth" }, { type: "triangle", gain: 0.8 }], amp: 0.2, env: env(0.07 + n.soft, 0.5, 0.85, 0.15),
      filter: { f: 2.2 * n.bright, q: 0.8, env: { peak: 1.6, tau: 0.3, a: 0.07 }, max: 4000 }, vib: { rate: 5, depth: 6, delay: 0.4 } }),
  },
  {
    id: "sax", name: "Saxophone", group: "Winds & brass", range: [49, 84], hint: "Smoky tenor sax with breath",
    play: (n) => S(n, { oscs: [{ type: "sawtooth" }, { type: pulse(n.ctx, 0.4), gain: 0.4 }], amp: 0.13, env: env(0.035 + n.soft, 0.5, 0.85, 0.08),
      glide: { from: 0.98, time: 0.05 }, formants: [[550, 4, 1], [1400, 5, 0.7], [2700, 6, 0.35]], drive: 1.5 + n.vel,
      noise: { gain: 0.03, type: "bandpass", f: 2500, q: 1 }, vib: { rate: 5, depth: 16, delay: 0.25 }, lp: 6000 * n.bright }),
  },
  {
    id: "clarinet", name: "Clarinet", group: "Winds & brass", range: [50, 89], hint: "Hollow, woody reed",
    play: (n) => S(n, { oscs: [{ type: "square" }], amp: 0.13, env: env(0.04 + n.soft, 0.5, 0.9, 0.06),
      filter: { f: 4 * n.bright, q: 0.8, max: 7000 }, noise: { gain: 0.012, type: "bandpass", f: 2000, q: 1 }, vib: { rate: 5, depth: 6, delay: 0.4 } }),
  },
  {
    id: "pan-flute", name: "Pan flute", group: "Winds & brass", range: [60, 91], hint: "Airy blown pipes with a chiff",
    play: (n) => mx(
      S(n, { oscs: [{ type: "sine" }, { type: "triangle", ratio: 2, gain: 0.05 }], amp: 0.22, env: env(0.05 + n.soft, 1, 1, 0.12),
        noise: { gain: 0.6 * n.bright, type: "bandpass", f: 1, q: 6, rel: true }, vib: { rate: 4.5, depth: 8, delay: 0.3 } }),
      N(n, { type: "highpass", f: 3000, decay: 0.02, amp: 0.15 })),
  },
  {
    id: "ocarina", name: "Ocarina", group: "Winds & brass", range: [65, 93], hint: "Pure, round clay flute",
    play: (n) => S(n, { oscs: [{ type: "sine" }, { type: "sine", ratio: 2, gain: 0.08 }], amp: 0.26, env: env(0.04 + n.soft, 1, 1, 0.08),
      noise: { gain: 0.08, type: "bandpass", f: 1, q: 10, rel: true }, vib: { rate: 5, depth: 12, delay: 0.25 } }),
  },
  {
    id: "whistle", name: "Whistle", group: "Winds & brass", range: [72, 96], hint: "Someone whistling the tune",
    play: (n) => S(n, { oscs: [{ type: "sine" }], amp: 0.22, env: env(0.03 + n.soft, 1, 1, 0.06), glide: { from: 0.96, time: 0.06 },
      noise: { gain: 0.04, type: "bandpass", f: 1, q: 4, rel: true }, vib: { rate: 6, depth: 22, delay: 0.15 } }),
  },
  {
    id: "harmonica", name: "Harmonica", group: "Winds & brass", range: [60, 88], hint: "Bluesy reeds with a bend",
    play: (n) => S(n, { oscs: [{ type: pulse(n.ctx, 0.3) }, { type: pulse(n.ctx, 0.3), detune: 7, gain: 0.7 }], amp: 0.1,
      env: env(0.03 + n.soft, 0.4, 0.85, 0.06), glide: { from: 0.97, time: 0.08 }, formants: [[1300, 1.5, 1], [2600, 3, 0.4]],
      noise: { gain: 0.02, type: "bandpass", f: 3000, q: 1 }, trem: { rate: 6, depth: 0.15 }, lp: 5000 * n.bright }),
  },
  // ----- voices
  {
    id: "choir-aah", name: "Choir “aah”", group: "Voices", range: [48, 79], hint: "A choir singing “aah”",
    play: (n) => voice(n, "a", { voices: 4, amp: 0.1, env: env(0.25 + n.soft, 1, 1, 0.35), vib: 20 }),
  },
  {
    id: "choir-ooh", name: "Choir “ooh”", group: "Voices", range: [48, 79], hint: "Soft, round “ooh” voices",
    play: (n) => voice(n, "u", { voices: 4, amp: 0.14, env: env(0.3 + n.soft, 1, 1, 0.4), vib: 18 }),
  },
  {
    id: "voice-ah", name: "Solo voice", group: "Voices", range: [52, 81], hint: "One singer on “ah”, with vibrato",
    play: (n) => voice(n, "a", { voices: 1, amp: 0.2, env: env(0.08 + n.soft, 1, 1, 0.15), vib: 30, glide: { from: 0.98, time: 0.08 }, breath: 0.01 }),
  },
  {
    id: "hum", name: "Hum", group: "Voices", range: [43, 72], hint: "Humming “mmm”, mellow",
    play: (n) => voice(n, "m", { voices: 2, amp: 0.3, env: env(0.12 + n.soft, 1, 1, 0.2), vib: 12 }),
  },
  {
    id: "vocal-chop", name: "Vocal chops", group: "Voices", range: [55, 84], hint: "Short pitched “hey-ah” slices, the house and future-bass staple",
    play: (n) => voice(n, "e", { voices: 1, amp: 0.25, env: env(0.005, 0.18, 0.3, 0.06), vib: 0, to: "a", time: 0.08, glide: { from: 1.04, time: 0.03 } }),
  },
  {
    id: "talkbox", name: "Talk box", group: "Voices", range: [48, 79], hint: "Funky “wow” synth-voice",
    play: (n) => voice(n, "u", { voices: 2, amp: 0.2, env: env(0.01 + n.soft, 0.5, 0.8, 0.1), vib: 8, to: "a", time: 0.14 }),
  },
  // ----- synth
  { id: "pad", name: "Pad", group: "Synth", range: [48, 79], hint: "Wide, slow, ambient chords" },
  { id: "lead", name: "Synth lead", group: "Synth", range: [55, 88], hint: "Cuts through for melodies" },
  { id: "pluck", name: "Synth pluck", group: "Synth", range: [55, 88], hint: "Short and bright, made for arpeggios" },
  {
    id: "supersaw", name: "Supersaw", group: "Synth", range: [48, 84], hint: "Huge stacked saws: trance and EDM chords",
    play: (n) => S(n, { oscs: [-24, -15, -7, 0, 7, 15, 24].map((d) => ({ type: "sawtooth" as const, detune: d, gain: 1 / 7 })), amp: 0.2,
      env: env(0.008 + n.soft, 0.6, 0.85, 0.25), filter: { f: 12 * n.bright, q: 0.6, max: 12000 }, hp: 150 }),
  },
  {
    id: "warm-pad", name: "Warm pad", group: "Synth", range: [43, 79], hint: "Soft, dark, cozy background",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -7 }, { type: "triangle", detune: 6 }, { type: "sine", ratio: 0.5, gain: 0.5 }], amp: 0.1,
      env: env(0.7 + n.soft, 1, 1, 1.4), filter: { f: 900 * n.bright, abs: true, q: 0.6, lfo: { rate: 0.15, depth: 0.25 } } }),
  },
  {
    id: "glass-pad", name: "Glass pad", group: "Synth", range: [55, 88], hint: "Crystalline, airy, shimmering",
    play: (n) => S(n, { oscs: [{ type: "sine" }, { type: "triangle", ratio: 2, gain: 0.35, detune: 5 }, { type: "sine", ratio: 3.01, gain: 0.12 }, { type: "sine", ratio: 4.02, gain: 0.08 }],
      amp: 0.18, env: env(0.4 + n.soft, 1, 1, 1.2), trem: { rate: 3.5, depth: 0.2 } }),
  },
  {
    id: "sweep-pad", name: "Sweep pad", group: "Synth", range: [43, 79], hint: "A pad with a slow resonant filter sweep",
    play: (n) => S(n, { oscs: [-9, 0, 9].map((d) => ({ type: "sawtooth" as const, detune: d })), amp: 0.06, env: env(0.5 + n.soft, 1, 1, 1),
      filter: { f: 1200 * n.bright, abs: true, q: 7, lfo: { rate: 0.1, depth: 0.8 } } }),
  },
  {
    id: "chip-square", name: "8-bit square", group: "Synth", range: [55, 96], hint: "Retro game-console lead",
    play: (n) => S(n, { oscs: [{ type: pulse(n.ctx, 0.5) }], amp: 0.11, env: env(0.001 + n.soft, 0.3, 0.75, 0.01), vib: { rate: 6, depth: 15, delay: 0.3 } }),
  },
  {
    id: "chip-pulse", name: "8-bit pulse", group: "Synth", range: [55, 96], hint: "Thin, nasal 12.5% pulse, very retro",
    play: (n) => S(n, { oscs: [{ type: pulse(n.ctx, 0.125) }], amp: 0.15, env: env(0.001 + n.soft, 0.25, 0.6, 0.01) }),
  },
  {
    id: "sine-lead", name: "Sine lead", group: "Synth", range: [60, 96], hint: "Pure, soft, gliding lead",
    play: (n) => S(n, { oscs: [{ type: "sine" }, { type: "triangle", gain: 0.15 }], amp: 0.26, env: env(0.01 + n.soft, 0.5, 0.9, 0.08), glide: { from: 0.97, time: 0.05 }, vib: { rate: 5.5, depth: 15, delay: 0.3 } }),
  },
  {
    id: "house-organ", name: "House organ", group: "Synth", range: [48, 79], hint: "The bouncy 90s house organ stab",
    play: (n) => S(n, { oscs: [{ type: wave(n.ctx, "house", [1, 0.7, 0, 0.5, 0, 0.3, 0, 0.15]) }], amp: 0.16, env: env(0.002 + n.soft, 0.2, 0.2, 0.06), filter: { f: 9 * n.bright, q: 0.5 } }),
  },
  {
    id: "brass-synth", name: "Synth brass", group: "Synth", range: [48, 79], hint: "Big 80s brass stabs",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -8 }, { type: "sawtooth", detune: 8 }], amp: 0.1, env: env(0.03 + n.soft, 0.4, 0.7, 0.15),
      filter: { f: 1.5, q: 2, env: { peak: 7 * n.bright, tau: 0.2, a: 0.04 }, max: 9000 } }),
  },
  // ----- bass
  { id: "bass", name: "Bass", group: "Bass", range: [28, 55], hint: "Round electric bass" },
  { id: "808", name: "808", group: "Bass", range: [24, 48], hint: "Long sub bass with a punchy start" },
  {
    id: "sub", name: "Sub bass", group: "Bass", range: [24, 48], hint: "Pure deep sine: felt more than heard",
    play: (n) => S(n, { oscs: [{ type: "sine" }], amp: 0.45, env: env(0.006 + n.soft, 1, 1, 0.06) }),
  },
  {
    id: "upright", name: "Upright bass", group: "Bass", range: [28, 55], hint: "Woody jazz double bass",
    play: (n) => mx(pluck(n, { bright: 0.3, pick: 0.25, sustain: 1, amp: 0.55, lp: 1600, gate: 0.08 }), T(n, { f: n.f, decay: 0.12, amp: 0.3 })),
  },
  {
    id: "slap", name: "Slap bass", group: "Bass", range: [28, 55], hint: "Funky popped bass",
    play: (n) => mx(pluck(n, { bright: 0.85, pick: 0.08, sustain: 0.7, amp: 0.45, lp: 5000, gate: 0.05 }), N(n, { type: "bandpass", f: 2200, q: 1.5, decay: 0.008, amp: 0.25 }), T(n, { f: n.f, decay: 0.15, amp: 0.3 })),
  },
  {
    id: "reese", name: "Reese bass", group: "Bass", range: [24, 52], hint: "Dark, growling, detuned drum & bass bass",
    play: (n) => S(n, { oscs: [{ type: "sawtooth", detune: -14 }, { type: "sawtooth", detune: 14 }, { type: "sine", gain: 0.6 }], amp: 0.2,
      env: env(0.01 + n.soft, 1, 1, 0.08), filter: { f: 450 * n.bright, abs: true, q: 1.2 }, drive: 2 }),
  },
  {
    id: "acid", name: "Acid bass", group: "Bass", range: [31, 60], hint: "Squelchy resonant 303-style line",
    play: (n) => S(n, { oscs: [{ type: "sawtooth" }], amp: 0.16, env: env(0.003 + n.soft, 0.3, 0.7, 0.03),
      filter: { f: 1.5, q: 14, env: { peak: 10 * n.bright * (0.4 + n.vel), tau: 0.12 }, max: 7000 }, drive: 2.5 }),
  },
  {
    id: "wobble", name: "Wobble bass", group: "Bass", range: [24, 52], hint: "Dubstep wub-wub, in time with the song",
    play: (n) => S(n, { oscs: [{ type: "sawtooth" }, { type: "square", detune: 7, gain: 0.6 }, { type: "sine", gain: 0.7 }], amp: 0.18,
      env: env(0.01 + n.soft, 1, 1, 0.06), filter: { f: 600 * n.bright, abs: true, q: 6, lfo: { rate: (n.bpm / 60) * 2, depth: 0.95 } }, drive: 3 }),
  },
  {
    id: "synth-bass", name: "Synth bass", group: "Bass", range: [28, 55], hint: "Punchy analog bass for pop and funk",
    play: (n) => S(n, { oscs: [{ type: "square" }, { type: "sawtooth", detune: 6 }], amp: 0.14, env: env(0.003 + n.soft, 0.35, 0.6, 0.04),
      filter: { f: 2, q: 3, env: { peak: 6 * n.bright, tau: 0.1 }, max: 5000 } }),
  },
  {
    id: "fm-bass", name: "FM bass", group: "Bass", range: [28, 55], hint: "Hard, bouncy, metallic-edged bass",
    play: (n) => fm(n.ctx, n.out, n.f, n.when, n.end, n.level, { ratio: 1, index: 3 * n.bright, indexTo: 0.6, indexTau: 0.12, env: env(0.002 + n.soft, 0.6, 0.6, 0.05), amp: 0.3 }),
  },
  {
    id: "chip-bass", name: "8-bit bass", group: "Bass", range: [28, 60], hint: "The triangle bass of old game consoles",
    play: (n) => S(n, { oscs: [{ type: "triangle" }], amp: 0.32, env: env(0.002 + n.soft, 1, 1, 0.01) }),
  },
  // ----- found sounds you can play as melodies
  {
    id: "glasses", name: "Tapped glasses", group: "Found sounds", range: [64, 96], hint: "Drinking glasses filled to different levels, tapped with a spoon",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 1.2)], [2.32, 0.35 * n.bright, 0.5], [4.25, 0.12 * n.bright, 0.2]], { click: { f: 6000, amp: 0.12, decay: 0.002 }, beat: 1.1 }, 0.4),
  },
  {
    id: "cups", name: "Tapped cups", group: "Found sounds", range: [60, 91], hint: "Ceramic mugs tapped with a spoon: short and earthy",
    play: (n) => M(n, n.f, [[1, 1, ring(n, 0.22)], [2.2, 0.45 * n.bright, 0.1], [3.9, 0.22 * n.bright, 0.05], [5.8, 0.1 * n.bright, 0.03]], { click: { f: 3500, q: 1.5, amp: 0.3, decay: 0.003 } }, 0.42),
  },
  {
    id: "bottles", name: "Blown bottles", group: "Found sounds", range: [48, 79], hint: "Blowing across the top of glass bottles",
    play: (n) => mx(
      S(n, { oscs: [{ type: "sine" }, { type: "sine", ratio: 2.9, gain: 0.04 }], amp: 0.22, env: env(0.08 + n.soft, 1, 1, 0.1),
        noise: { gain: 0.9, type: "bandpass", f: 1, q: 14, rel: true }, vib: { rate: 4, depth: 6, delay: 0.3 } }),
      N(n, { type: "bandpass", f: 2500, q: 0.7, decay: 0.03, amp: 0.05, a: 0.02 })),
  },
  {
    id: "wine-glass", name: "Singing wine glass", group: "Found sounds", range: [67, 91], hint: "A wet finger circling a wine glass: eerie and pure",
    play: (n) => S(n, { oscs: [{ type: "sine" }, { type: "sine", detune: 4, gain: 0.7 }, { type: "sine", ratio: 2.32, gain: 0.05 }], amp: 0.2, env: env(0.35 + n.soft, 1, 1, 0.6), trem: { rate: 2.8, depth: 0.25 } }),
  },
  {
    id: "pans", name: "Pots & pans", group: "Found sounds", range: [55, 84], hint: "Kitchen metal, tuned: clangy and fun",
    play: (n) => M(n, n.f, [[1, 1, 0.5], [1.59, 0.6, 0.4], [2.14, 0.5 * n.bright, 0.3], [2.65, 0.35 * n.bright, 0.25], [3.5, 0.25 * n.bright, 0.18]], { click: { f: 5000, amp: 0.15, decay: 0.003 }, beat: 3 }, 0.3),
  },
];

// ------------------------------------------------------------- kits
const P = (p: number, name: string, play: (n: Note) => number, role?: Role): Piece => ({ p, name, play, role });

/** A hand clap: a few fast bursts and a short room tail. */
function clap(n: Note, f = 1200, spread = 0.011, tail = 0.08, amp = 1): number {
  for (let k = 0; k < 3; k++) N(at(n, k * spread), { type: "bandpass", f: f * n.tm * (1 + k * 0.05), q: 1.3, decay: 0.006, amp: 0.9 * amp });
  return N(at(n, 3 * spread), { type: "bandpass", f: f * n.tm, q: 1, decay: tail, amp: 0.8 * amp });
}
function snap(n: Note): number {
  N(n, { type: "bandpass", f: 2400 * n.tm, q: 1.6, decay: 0.018, amp: 0.9 });
  return N(n, { type: "highpass", f: 5000 * n.tm, decay: 0.006, amp: 0.5 });
}
function membrane(n: Note, f: number, decay: number, bend = 1.06, slap = 0.15): number {
  const t = f * n.tm;
  M(n, t, [[1, 1, decay], [1.59, 0.45, decay * 0.6], [2.14, 0.28 * n.bright, decay * 0.4], [2.3, 0.15 * n.bright, decay * 0.3]], { bend: { from: bend, time: 0.02 } }, 0.6);
  return mx(n.when + decay * 7, N(n, { type: "bandpass", f: 1800 * n.tm, q: 0.8, decay: 0.01, amp: slap }));
}
const wood = (n: Note, f: number, decay: number, click = 0.3) =>
  M(n, f * n.tm, [[1, 1, decay], [2.7, 0.4 * n.bright, decay * 0.45], [4.9, 0.15 * n.bright, decay * 0.2]], { click: { f: 3000 * n.tm, amp: click, decay: 0.003 } }, 0.7);
/** For sounds that last as long as the note (risers, sweeps). */
const len = (n: Note, min = 0.25) => Math.max(min, n.dur);

const STUDIO: Piece[] = [
  { p: 49, name: "Crash" }, { p: 51, name: "Ride" }, { p: 46, name: "Open hat", role: "open" }, { p: 42, name: "Closed hat", role: "hat" },
  { p: 70, name: "Shaker" }, { p: 48, name: "High tom" }, { p: 45, name: "Mid tom" }, { p: 41, name: "Low tom" }, { p: 37, name: "Rim" },
  { p: 39, name: "Clap", role: "clap" }, { p: 38, name: "Snare", role: "snare" }, { p: 36, name: "Kick", role: "kick" },
];

const K808: Piece[] = [
  P(0, "Cymbal", (n) => metal(n.ctx, n.out, n.when, n.level * 0.8, 0.5, n.tm, 8000, 5000)),
  P(1, "Open hat", (n) => metal(n.ctx, n.out, n.when, n.level * 0.9, 0.16, n.tm), "open"),
  P(2, "Closed hat", (n) => metal(n.ctx, n.out, n.when, n.level * 0.9, 0.025, n.tm), "hat"),
  P(3, "Cowbell", (n) => {
    const g = gain(n.ctx, 1);
    const a = osc(n.ctx, "square", 540 * n.tm);
    const b = osc(n.ctx, "square", 800 * n.tm);
    a.connect(g);
    b.connect(g);
    const e = n.ctx.createGain();
    e.gain.setValueAtTime(0, n.when);
    e.gain.linearRampToValueAtTime(n.level * 0.25, n.when + 0.001);
    e.gain.setTargetAtTime(n.level * 0.08, n.when + 0.001, 0.015);
    e.gain.setTargetAtTime(0, n.when + 0.04, 0.09);
    g.connect(filter(n.ctx, "bandpass", 2600 * n.tm, 1.2)).connect(e).connect(n.out);
    run([a, b], n.when, n.when + 0.7);
    return n.when + 0.7;
  }),
  P(4, "Conga", (n) => T(n, { f: 400 * n.tm, to: 330 * n.tm, sweep: 0.03, decay: 0.08, amp: 0.8 })),
  P(5, "Maracas", (n) => N(n, { type: "highpass", f: 7000 * n.tm, decay: 0.012, amp: 0.6 })),
  P(6, "High tom", (n) => T(n, { f: 260 * n.tm, to: 200 * n.tm, sweep: 0.06, decay: 0.12, amp: 0.9 })),
  P(7, "Mid tom", (n) => T(n, { f: 180 * n.tm, to: 140 * n.tm, sweep: 0.06, decay: 0.14, amp: 0.9 })),
  P(8, "Low tom", (n) => T(n, { f: 130 * n.tm, to: 95 * n.tm, sweep: 0.07, decay: 0.16, amp: 0.95 })),
  P(9, "Rimshot", (n) => mx(T(n, { type: "triangle", f: 1700 * n.tm, decay: 0.008, amp: 0.6 }), N(n, { type: "bandpass", f: 2500 * n.tm, q: 2, decay: 0.006, amp: 0.4 }))),
  P(10, "Clap", (n) => clap(n, 1100, 0.01, 0.1), "clap"),
  P(11, "Snare", (n) => mx(T(n, { type: "triangle", f: 180 * n.tm, decay: 0.05, amp: 0.5 }), T(n, { type: "triangle", f: 330 * n.tm, decay: 0.04, amp: 0.35 }),
    N(n, { type: "highpass", f: 1800 * n.tm, decay: 0.09, amp: 0.55 })), "snare"),
  P(12, "Kick", (n) => mx(T(n, { f: 150 * n.tm, to: 48 * n.tm, sweep: 0.07, decay: 0.32, amp: 1, drive: 1.3 }), N(n, { type: "highpass", f: 3000, decay: 0.003, amp: 0.1 })), "kick"),
];

const K909: Piece[] = [
  P(0, "Crash", (n) => mx(N(n, { type: "bandpass", f: 6000 * n.tm, q: 0.5, decay: 0.5, amp: 0.45 }), metal(n.ctx, n.out, n.when, n.level * 0.5, 0.45, n.tm * 1.4, 9000, 5000))),
  P(1, "Ride", (n) => mx(metal(n.ctx, n.out, n.when, n.level * 0.5, 0.35, n.tm * 1.7, 5000, 3500), N(n, { type: "highpass", f: 8000 * n.tm, decay: 0.3, amp: 0.15 }))),
  P(2, "Open hat", (n) => mx(N(n, { type: "highpass", f: 8000 * n.tm, decay: 0.12, amp: 0.5 }), metal(n.ctx, n.out, n.when, n.level * 0.4, 0.12, n.tm * 1.3)), "open"),
  P(3, "Closed hat", (n) => mx(N(n, { type: "highpass", f: 8500 * n.tm, decay: 0.022, amp: 0.55 }), metal(n.ctx, n.out, n.when, n.level * 0.35, 0.02, n.tm * 1.3)), "hat"),
  P(4, "High tom", (n) => mx(T(n, { f: 300 * n.tm, to: 220 * n.tm, sweep: 0.05, decay: 0.1, amp: 0.85 }), N(n, { type: "bandpass", f: 2000 * n.tm, decay: 0.02, amp: 0.15 }))),
  P(5, "Mid tom", (n) => mx(T(n, { f: 210 * n.tm, to: 150 * n.tm, sweep: 0.05, decay: 0.12, amp: 0.85 }), N(n, { type: "bandpass", f: 1500 * n.tm, decay: 0.02, amp: 0.15 }))),
  P(6, "Low tom", (n) => mx(T(n, { f: 150 * n.tm, to: 100 * n.tm, sweep: 0.06, decay: 0.15, amp: 0.9 }), N(n, { type: "bandpass", f: 1000 * n.tm, decay: 0.02, amp: 0.15 }))),
  P(7, "Rim", (n) => mx(T(n, { type: "triangle", f: 1300 * n.tm, decay: 0.01, amp: 0.6 }), N(n, { type: "highpass", f: 2000 * n.tm, decay: 0.005, amp: 0.5 }))),
  P(8, "Clap", (n) => clap(n, 1300, 0.009, 0.12), "clap"),
  P(9, "Snare", (n) => mx(T(n, { f: 200 * n.tm, to: 170 * n.tm, sweep: 0.03, decay: 0.05, amp: 0.55 }), N(n, { type: "lowpass", f: 9000 * n.tm, decay: 0.12, amp: 0.6, lp: 9000 }),
    N(n, { type: "highpass", f: 3000 * n.tm, decay: 0.05, amp: 0.3 })), "snare"),
  P(10, "Kick", (n) => mx(T(n, { f: 260 * n.tm, to: 52 * n.tm, sweep: 0.035, decay: 0.2, amp: 1, drive: 2.2 }), N(n, { type: "highpass", f: 2500, decay: 0.004, amp: 0.35 })), "kick"),
];

const LOFI: Piece[] = [
  P(0, "Vinyl crackle", (n) => {
    const s = n.ctx.createBufferSource();
    s.buffer = crackle(n.ctx, 25, 3);
    s.loop = true;
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0, n.when);
    g.gain.linearRampToValueAtTime(n.level * 0.6, n.when + 0.01);
    g.gain.setValueAtTime(n.level * 0.6, n.when + len(n, 0.5));
    g.gain.setTargetAtTime(0, n.when + len(n, 0.5), 0.05);
    s.connect(filter(n.ctx, "bandpass", 3000, 0.5)).connect(g).connect(n.out);
    run([s], n.when, n.when + len(n, 0.5) + 0.3);
    return n.when + len(n, 0.5) + 0.3;
  }),
  P(1, "Open hat", (n) => N(n, { type: "bandpass", f: 6500 * n.tm, q: 0.8, decay: 0.12, amp: 0.4, lp: 9000 }), "open"),
  P(2, "Hat", (n) => N(n, { type: "bandpass", f: 6500 * n.tm, q: 0.8, decay: 0.022, amp: 0.45, lp: 9000 }), "hat"),
  P(3, "Shaker", (n) => N(n, { type: "bandpass", f: 5000 * n.tm, q: 1, a: 0.012, decay: 0.035, amp: 0.4 })),
  P(4, "Snap", (n) => snap(n)),
  P(5, "Rim", (n) => wood(n, 900, 0.04, 0.2)),
  P(6, "Brush snare", (n) => mx(N(n, { type: "bandpass", f: 3000 * n.tm, q: 0.6, a: 0.02, decay: 0.1, amp: 0.5 }), T(n, { f: 210 * n.tm, decay: 0.05, amp: 0.25 }))),
  P(7, "Snare", (n) => mx(N(n, { type: "bandpass", f: 1600 * n.tm, q: 0.7, decay: 0.12, amp: 0.7, lp: 4500 }), T(n, { f: 200 * n.tm, decay: 0.05, amp: 0.35 })), "snare"),
  P(8, "Kick", (n) => T(n, { f: 120 * n.tm, to: 50 * n.tm, sweep: 0.06, decay: 0.22, amp: 1, drive: 2.5, lp: 900 }), "kick"),
];

const FOUND: Piece[] = [
  P(0, "Cup tap", (n) => M(n, 1250 * n.tm, [[1, 1, 0.12], [2.2, 0.45 * n.bright, 0.07], [3.9, 0.25 * n.bright, 0.04], [5.8, 0.12 * n.bright, 0.025]], { click: { f: 3500 * n.tm, q: 1.5, amp: 0.5, decay: 0.003 } }, 0.55), "hat"),
  P(1, "Mug knock", (n) => mx(M(n, 620 * n.tm, [[1, 1, 0.08], [2.6, 0.35 * n.bright, 0.05], [4.4, 0.12, 0.02]], {}, 0.6), N(n, { type: "lowpass", f: 500, decay: 0.015, amp: 0.4 }))),
  P(2, "Glass clink", (n) => M(n, 2600 * n.tm, [[1, 1, 0.6], [2.32, 0.5 * n.bright, 0.35], [4.25, 0.3 * n.bright, 0.2], [6.6, 0.1 * n.bright, 0.1]], { click: { f: 7000, amp: 0.3, decay: 0.0015 }, beat: 2 }, 0.4), "open"),
  P(3, "Bottle tap", (n) => M(n, 900 * n.tm, [[1, 1, 0.35], [2.4, 0.4 * n.bright, 0.18], [5.1, 0.15 * n.bright, 0.06]], { click: { f: 4000, amp: 0.35, decay: 0.002 } }, 0.5)),
  P(4, "Cork pop", (n) => mx(T(n, { f: 320 * n.tm, to: 950 * n.tm, sweep: 0.03, decay: 0.035, amp: 0.8 }), N(n, { type: "bandpass", f: 2000 * n.tm, decay: 0.006, amp: 0.4 }))),
  P(5, "Spoon on pan", (n) => M(n, 380 * n.tm, [[1, 1, 0.8], [1.59, 0.6, 0.6], [2.14, 0.5, 0.5], [2.65, 0.35 * n.bright, 0.4], [3.5, 0.3 * n.bright, 0.3], [5.1, 0.2 * n.bright, 0.2]], { click: { f: 5000, amp: 0.3, decay: 0.002 }, beat: 3 }, 0.4)),
  P(6, "Pot lid", (n) => mx(M(n, 520 * n.tm, [[1, 1, 1.5], [1.73, 0.7, 1.2], [2.43, 0.6, 1], [3.26, 0.4 * n.bright, 0.7], [4.7, 0.25 * n.bright, 0.5]], { beat: 4 }, 0.3),
    N(n, { type: "highpass", f: 6000, decay: 0.4, amp: 0.12 }))),
  P(7, "Tin can", (n) => mx(M(n, 700 * n.tm, [[1, 1, 0.15], [1.47, 0.6, 0.1], [2.1, 0.5 * n.bright, 0.08], [3.3, 0.3 * n.bright, 0.05]], {}, 0.5),
    N(n, { type: "bandpass", f: 3000 * n.tm, q: 2, decay: 0.035, amp: 0.3 }))),
  P(8, "Table knock", (n) => mx(wood(n, 180, 0.06, 0.15), N(n, { type: "lowpass", f: 1200, decay: 0.02, amp: 0.5 })), "kick"),
  P(9, "Desk slap", (n) => mx(N(n, { type: "lowpass", f: 2500 * n.tm, decay: 0.05, amp: 0.7 }), T(n, { f: 120 * n.tm, to: 90 * n.tm, decay: 0.05, amp: 0.5 }),
    N(n, { type: "bandpass", f: 1500 * n.tm, q: 1, decay: 0.012, amp: 0.6 })), "snare"),
  P(10, "Cardboard box", (n) => mx(N(n, { type: "bandpass", f: 250 * n.tm, q: 2, decay: 0.07, amp: 0.9 }), T(n, { f: 95 * n.tm, to: 75 * n.tm, decay: 0.09, amp: 0.8 }))),
  P(11, "Pencil tap", (n) => M(n, 2100 * n.tm, [[1, 1, 0.02], [2.7, 0.5, 0.012]], { click: { f: 4000, amp: 0.6, decay: 0.0015 } }, 0.6)),
  P(12, "Keys jingle", (n) => {
    const r = rng(17);
    let stop = n.when;
    for (let k = 0; k < 9; k++) {
      const dt = r() * 0.22 * r();
      const f = (3000 + r() * 4500) * n.tm;
      stop = mx(stop, M(at(n, dt), f, [[1, 1, 0.12], [2.7, 0.3, 0.05]], {}, 0.28 * (1 - k * 0.07)));
    }
    return mx(stop, N(n, { type: "highpass", f: 7000, decay: 0.12, amp: 0.15 }));
  }),
  P(13, "Coin", (n) => {
    let stop = n.when;
    let t = 0;
    let gap = 0.13;
    for (let k = 0; k < 8; k++) { // dropped: it bounces faster and faster
      stop = mx(stop, M(at(n, t), 4200 * n.tm, [[1, 1, 0.3], [1.6, 0.5, 0.25], [2.5, 0.3, 0.15]], { click: { f: 8000, amp: 0.2, decay: 0.001 } }, 0.3 * Math.pow(0.78, k)));
      t += gap;
      gap *= 0.72;
    }
    return stop;
  }),
  P(14, "Water drop", (n) => mx(T(n, { f: 650 * n.tm, to: 1700 * n.tm, sweep: 0.05, decay: 0.035, amp: 0.8, a: 0.002 }), T(at(n, 0.06), { f: 1400 * n.tm, to: 2200 * n.tm, sweep: 0.02, decay: 0.012, amp: 0.15 }))),
  P(15, "Paper rustle", (n) => {
    const r = rng(29);
    let stop = n.when;
    for (let k = 0; k < 12; k++) stop = mx(stop, N(at(n, r() * 0.3), { type: "bandpass", f: (2000 + r() * 4000) * n.tm, q: 1.5, decay: 0.004 + r() * 0.01, amp: 0.4 + r() * 0.5 }));
    return mx(stop, N(n, { type: "bandpass", f: 3000, q: 0.5, a: 0.05, decay: 0.1, amp: 0.15 }));
  }),
];

const BODY: Piece[] = [
  P(0, "“Hey!”", (n) => mx(n.when + 0.5, voice({ ...n, f: 220 * n.tm, midi: 57, end: n.when + 0.18 }, "e",
    { voices: 3, amp: 0.3, env: env(0.01, 0.12, 0.4, 0.06), vib: 0, to: "a", time: 0.15, glide: { from: 1.08, time: 0.12 }, breath: 0.04 }))),
  P(1, "Beatbox hat “ts”", (n) => N(n, { type: "highpass", f: 6000 * n.tm, decay: 0.025, amp: 0.6, a: 0.002 }), "hat"),
  P(2, "Beatbox open “tss”", (n) => N(n, { type: "highpass", f: 5500 * n.tm, decay: 0.12, amp: 0.5, a: 0.004 }), "open"),
  P(3, "Beatbox “k”", (n) => mx(N(n, { type: "bandpass", f: 3000 * n.tm, q: 3, decay: 0.008, amp: 0.8 }), N(n, { type: "bandpass", f: 1500 * n.tm, q: 2, decay: 0.006, amp: 0.4 }))),
  P(4, "Beatbox snare “pff”", (n) => mx(N(n, { type: "bandpass", f: 1800 * n.tm, q: 0.6, decay: 0.08, amp: 0.8, a: 0.003 }), N(n, { type: "highpass", f: 3500 * n.tm, decay: 0.04, amp: 0.4 }), T(n, { f: 220 * n.tm, decay: 0.03, amp: 0.3 })), "snare"),
  P(5, "Beatbox kick “b”", (n) => mx(T(n, { f: 140 * n.tm, to: 55 * n.tm, sweep: 0.05, decay: 0.11, amp: 1, drive: 1.8 }), N(n, { type: "lowpass", f: 400, decay: 0.012, amp: 0.6 })), "kick"),
  P(6, "Cheek pop", (n) => T(n, { f: 500 * n.tm, to: 1100 * n.tm, sweep: 0.015, decay: 0.03, amp: 0.8 })),
  P(7, "Tongue click", (n) => M(n, 1800 * n.tm, [[1, 1, 0.015], [1.6, 0.5, 0.01]], { click: { f: 2500, q: 2, amp: 0.6, decay: 0.002 } }, 0.7)),
  P(8, "Finger snap", (n) => snap(n)),
  P(9, "Hand clap", (n) => mx(N(n, { type: "bandpass", f: 1200 * n.tm, q: 0.9, decay: 0.035, amp: 0.9 }), N(n, { type: "bandpass", f: 600 * n.tm, q: 2, decay: 0.02, amp: 0.3 })), "clap"),
  P(10, "Group claps", (n) => {
    let stop = n.when;
    [0, 0.007, 0.013, 0.019, 0.026].forEach((dt, k) => (stop = mx(stop, N(at(n, dt), { type: "bandpass", f: (1000 + k * 170) * n.tm, q: 1, decay: 0.035, amp: 0.45 }))));
    return stop;
  }),
  P(11, "Thigh slap", (n) => mx(N(n, { type: "lowpass", f: 900 * n.tm, decay: 0.045, amp: 0.7 }), T(n, { f: 180 * n.tm, to: 140 * n.tm, decay: 0.04, amp: 0.5 }), N(n, { type: "bandpass", f: 1500, q: 1, decay: 0.012, amp: 0.4 }))),
  P(12, "Knuckle knock", (n) => mx(wood(n, 250, 0.05, 0.2), N(n, { type: "bandpass", f: 1200, decay: 0.01, amp: 0.3 }))),
  P(13, "Chest thump", (n) => mx(T(n, { f: 90 * n.tm, to: 60 * n.tm, decay: 0.12, amp: 1 }), N(n, { type: "lowpass", f: 300, decay: 0.05, amp: 0.5 }))),
  P(14, "Stomp", (n) => mx(T(n, { f: 75 * n.tm, to: 45 * n.tm, sweep: 0.08, decay: 0.16, amp: 1 }), N(n, { type: "lowpass", f: 400, decay: 0.06, amp: 0.7 }), N(n, { type: "bandpass", f: 1800, q: 1, decay: 0.01, amp: 0.15 }))),
];

const WORLD: Piece[] = [
  P(0, "Triangle", (n) => M(n, 1250 * n.tm, [[1, 0.4, 1.8], [2.76, 0.6, 1.5], [4.1, 0.8 * n.bright, 1.2], [5.4, 0.5 * n.bright, 1], [7.2, 0.3 * n.bright, 0.8]], { click: { f: 6000, amp: 0.2, decay: 0.002 } }, 0.2)),
  P(1, "Tambourine", (n) => {
    let stop = n.when;
    [0, 0.004, 0.009].forEach((dt, k) => (stop = mx(stop, M(at(n, dt), 4800 * n.tm * (1 + k * 0.13), [[1, 1, 0.18], [1.29, 0.7, 0.15], [1.54, 0.5, 0.12], [1.87, 0.4, 0.1]], {}, 0.12))));
    return mx(stop, N(n, { type: "highpass", f: 7000 * n.tm, decay: 0.12, amp: 0.4 }));
  }, "open"),
  P(2, "Shaker", (n) => N(n, { type: "bandpass", f: 6500 * n.tm, q: 1, a: 0.015, decay: 0.04, amp: 0.55 }), "hat"),
  P(3, "Cabasa", (n) => N(n, { type: "highpass", f: 5000 * n.tm, a: 0.006, decay: 0.05, amp: 0.5 })),
  P(4, "Guiro", (n) => {
    let stop = n.when;
    for (let k = 0; k < 14; k++) stop = mx(stop, N(at(n, k * 0.018), { type: "bandpass", f: 3200 * n.tm, q: 3, decay: 0.004, amp: 0.4 + 0.4 * (k / 14) }));
    return stop;
  }),
  P(5, "Cowbell", (n) => M(n, 560 * n.tm, [[1, 1, 0.25], [1.5, 0.6, 0.2], [2.37, 0.4 * n.bright, 0.15], [3.3, 0.2 * n.bright, 0.1]], { click: { f: 3000, amp: 0.2, decay: 0.002 } }, 0.45)),
  P(6, "Agogo high", (n) => M(n, 900 * n.tm, [[1, 1, 0.4], [2.6, 0.3 * n.bright, 0.2], [4.2, 0.1, 0.1]], { click: { f: 4000, amp: 0.15, decay: 0.002 } }, 0.45)),
  P(7, "Agogo low", (n) => M(n, 650 * n.tm, [[1, 1, 0.45], [2.6, 0.3 * n.bright, 0.22], [4.2, 0.1, 0.1]], { click: { f: 4000, amp: 0.15, decay: 0.002 } }, 0.45)),
  P(8, "Woodblock", (n) => wood(n, 950, 0.06)),
  P(9, "Claves", (n) => wood(n, 2500, 0.08, 0.4)),
  P(10, "Timbale", (n) => mx(M(n, 600 * n.tm, [[1, 1, 0.25], [1.59, 0.4, 0.15], [2.14, 0.3 * n.bright, 0.1]], {}, 0.5), M(n, 3000 * n.tm, [[1, 1, 0.3], [1.5, 0.5, 0.2]], {}, 0.08), N(n, { type: "highpass", f: 2000, decay: 0.006, amp: 0.4 }))),
  P(11, "Bongo high", (n) => membrane(n, 480, 0.11, 1.08, 0.2)),
  P(12, "Bongo low", (n) => membrane(n, 360, 0.14, 1.08, 0.2)),
  P(13, "Conga high", (n) => membrane(n, 330, 0.2), "perc"),
  P(14, "Conga low", (n) => membrane(n, 220, 0.28)),
  P(15, "Tabla “na”", (n) => M(n, 520 * n.tm, [[1, 1, 0.35], [2, 0.6, 0.25], [3, 0.35 * n.bright, 0.15], [4, 0.15 * n.bright, 0.1]], { click: { f: 3000, amp: 0.25, decay: 0.002 } }, 0.5)),
  P(16, "Tabla “ge”", (n) => mx(T(n, { f: 92 * n.tm, to: 140 * n.tm, sweep: 0.25, linear: true, decay: 0.3, amp: 0.9 }), N(n, { type: "lowpass", f: 250, decay: 0.03, amp: 0.4 }))),
  P(17, "Djembe slap", (n) => mx(N(n, { type: "bandpass", f: 2500 * n.tm, q: 0.8, decay: 0.035, amp: 0.8 }), membrane(n, 420, 0.06, 1.05, 0.3)), "snare"),
  P(18, "Djembe bass", (n) => mx(T(n, { f: 80 * n.tm, to: 65 * n.tm, decay: 0.18, amp: 1 }), N(n, { type: "lowpass", f: 400, decay: 0.04, amp: 0.4 })), "kick"),
  P(19, "Cajón slap", (n) => mx(N(n, { type: "bandpass", f: 2200 * n.tm, q: 0.9, decay: 0.05, amp: 0.7 }), N(n, { type: "highpass", f: 4000, decay: 0.08, amp: 0.3 }), wood(n, 600, 0.03, 0.1)), "clap"),
  P(20, "Cajón bass", (n) => mx(T(n, { f: 85 * n.tm, to: 70 * n.tm, decay: 0.14, amp: 1 }), N(n, { type: "bandpass", f: 140 * n.tm, q: 3, decay: 0.06, amp: 0.6 }))),
  P(21, "Taiko", (n) => mx(T(n, { f: 72 * n.tm, to: 50 * n.tm, sweep: 0.1, decay: 0.45, amp: 1 }), M(n, 130 * n.tm, [[1, 1, 0.3], [1.59, 0.5, 0.2]], {}, 0.4), N(n, { type: "lowpass", f: 600, decay: 0.12, amp: 0.5 }))),
];

const FX: Piece[] = [
  P(0, "Riser (as long as the note)", (n) => {
    const L = len(n, 0.5);
    const src = noiseSrc(n.ctx);
    const bp = filter(n.ctx, "bandpass", 400, 3);
    bp.frequency.exponentialRampToValueAtTime(9000 * n.tm, n.when + L);
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0.0001, n.when);
    g.gain.exponentialRampToValueAtTime(n.level * 0.9, n.when + L);
    g.gain.setTargetAtTime(0, n.when + L, 0.02);
    src.connect(bp).connect(g).connect(n.out);
    const t = toneHit(n.ctx, n.out, n.when, n.level * 0.15, { type: "sawtooth", f: 200 * n.tm, to: 1600 * n.tm, sweep: L, hold: L, decay: 0.02, a: L * 0.8, lp: 4000 });
    run([src], n.when, n.when + L + 0.2);
    return mx(t, n.when + L + 0.2);
  }),
  P(1, "Downlifter", (n) => N(n, { type: "bandpass", f: 7000 * n.tm, to: 250 * n.tm, sweep: len(n, 1), q: 2.5, decay: len(n, 1) / 3, amp: 0.9 })),
  P(2, "Reverse cymbal (to the note's end)", (n) => {
    const L = len(n, 0.5);
    const src = noiseSrc(n.ctx);
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0.0001, n.when);
    g.gain.exponentialRampToValueAtTime(n.level * 0.7, n.when + L);
    g.gain.setTargetAtTime(0, n.when + L, 0.01);
    src.connect(filter(n.ctx, "highpass", 4000 * n.tm, 0.7)).connect(filter(n.ctx, "peaking", 8000, 1)).connect(g).connect(n.out);
    run([src], n.when, n.when + L + 0.1);
    return n.when + L + 0.1;
  }),
  P(3, "Impact", (n) => mx(T(n, { f: 70 * n.tm, to: 32 * n.tm, sweep: 0.6, decay: 0.7, amp: 1, drive: 1.5 }), N(n, { type: "lowpass", f: 2500, to: 200, sweep: 0.5, decay: 0.3, amp: 0.7 }))),
  P(4, "Sub drop", (n) => T(n, { f: 120 * n.tm, to: 28 * n.tm, sweep: len(n, 0.8), hold: len(n, 0.8) * 0.7, decay: len(n, 0.8) * 0.2, amp: 1 })),
  P(5, "Whoosh", (n) => {
    const L = len(n, 0.6);
    const src = noiseSrc(n.ctx);
    const bp = filter(n.ctx, "bandpass", 300, 2);
    bp.frequency.exponentialRampToValueAtTime(3500 * n.tm, n.when + L * 0.6);
    bp.frequency.exponentialRampToValueAtTime(400, n.when + L);
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0, n.when);
    g.gain.linearRampToValueAtTime(n.level * 0.8, n.when + L * 0.6);
    g.gain.linearRampToValueAtTime(0, n.when + L);
    src.connect(bp).connect(g).connect(n.out);
    run([src], n.when, n.when + L + 0.05);
    return n.when + L + 0.05;
  }),
  P(6, "Laser", (n) => T(n, { type: "square", f: 2600 * n.tm, to: 140 * n.tm, sweep: 0.16, decay: 0.07, hold: 0.06, amp: 0.3, lp: 6000 })),
  P(7, "Scratch", (n) => {
    // a record pushed forward and pulled back: the pitch swings up and down
    const s = osc(n.ctx, "sawtooth", 300);
    const curve = new Float32Array(64).map((_, i) => 300 * n.tm * (0.5 + 1.5 * Math.abs(Math.sin((i / 63) * Math.PI * 2))));
    s.frequency.setValueCurveAtTime(curve, n.when, 0.26);
    const nz = noiseSrc(n.ctx);
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0, n.when);
    [0, 0.065, 0.13, 0.195].forEach((t) => {
      g.gain.linearRampToValueAtTime(n.level * 0.35, n.when + t + 0.01);
      g.gain.linearRampToValueAtTime(n.level * 0.02, n.when + t + 0.06);
    });
    g.gain.linearRampToValueAtTime(0, n.when + 0.27);
    const bp = filter(n.ctx, "bandpass", 1200, 1);
    s.connect(bp);
    nz.connect(gain(n.ctx, 0.3)).connect(bp);
    bp.connect(g).connect(n.out);
    run([s, nz], n.when, n.when + 0.3);
    return n.when + 0.3;
  }),
  P(8, "Air horn", (n) => S({ ...n, end: n.when + Math.max(0.3, n.dur) }, {
    oscs: [{ type: "sawtooth" }, { type: "sawtooth", detune: 12 }, { type: "square", ratio: 1.5, gain: 0.5 }, { type: "sawtooth", ratio: 2, gain: 0.4 }],
    amp: 0.12, env: env(0.01, 1, 1, 0.06), glide: { from: 0.94, time: 0.06 }, formants: [[1100, 1.5, 1], [2400, 2, 0.5]], drive: 4,
  }, 466 * n.tm)),
  P(9, "Siren", (n) => {
    const L = len(n, 1);
    const s = osc(n.ctx, "triangle", 900 * n.tm);
    const l = osc(n.ctx, "sine", 0.9);
    l.connect(gain(n.ctx, 350 * n.tm)).connect(s.frequency);
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0, n.when);
    g.gain.linearRampToValueAtTime(n.level * 0.25, n.when + 0.05);
    g.gain.setValueAtTime(n.level * 0.25, n.when + L);
    g.gain.setTargetAtTime(0, n.when + L, 0.05);
    s.connect(g).connect(n.out);
    run([s, l], n.when, n.when + L + 0.3);
    return n.when + L + 0.3;
  }),
  P(10, "Glitch", (n) => {
    const r = rng(41);
    let stop = n.when;
    for (let k = 0; k < 7; k++) {
      const dt = k * 0.028 + r() * 0.01;
      stop = mx(stop, r() < 0.6 ? T(at(n, dt), { type: "square", f: (200 + r() * 2800) * n.tm, decay: 0.008, hold: 0.012, amp: 0.25 })
        : N(at(n, dt), { type: "bandpass", f: (1000 + r() * 6000) * n.tm, q: 4, decay: 0.006, amp: 0.6 }));
    }
    return stop;
  }),
  P(11, "Power down", (n) => T(n, { type: "sawtooth", f: 420 * n.tm, to: 25 * n.tm, sweep: len(n, 0.6), hold: len(n, 0.6) * 0.8, decay: 0.08, amp: 0.3, lp: 2500 })),
  P(12, "8-bit jump", (n) => T(n, { type: pulse(n.ctx, 0.5), f: 300 * n.tm, to: 950 * n.tm, sweep: 0.12, hold: 0.1, decay: 0.03, amp: 0.25 })),
  P(13, "8-bit pickup", (n) => mx(...[0, 4, 7, 12].map((st, k) => T(at(n, k * 0.045), { type: pulse(n.ctx, 0.5), f: hz(84 + st) * n.tm, hold: 0.035, decay: k === 3 ? 0.08 : 0.005, amp: 0.2 })))),
  P(14, "Heartbeat", (n) => mx(T(n, { f: 60 * n.tm, to: 45 * n.tm, decay: 0.07, amp: 1, lp: 200 }), T(at(n, 0.2), { f: 55 * n.tm, to: 42 * n.tm, decay: 0.08, amp: 0.75, lp: 200 }))),
  P(15, "Rain stick (as long as the note)", (n) => {
    const L = len(n, 1);
    const s = n.ctx.createBufferSource();
    s.buffer = crackle(n.ctx, 220, 9);
    s.loop = true;
    const g = n.ctx.createGain();
    g.gain.setValueAtTime(0, n.when);
    g.gain.linearRampToValueAtTime(n.level, n.when + L * 0.3);
    g.gain.linearRampToValueAtTime(0, n.when + L);
    s.connect(filter(n.ctx, "highpass", 4000 * n.tm, 0.7)).connect(g).connect(n.out);
    run([s], n.when, n.when + L + 0.05);
    return n.when + L + 0.05;
  }),
];

const kits: InstrumentInfo[] = [
  { id: "drums", name: "Studio kit", group: "Drum kits", range: [0, 0], hint: "Kick, snare, clap, hats, toms, cymbals", kit: true, pieces: STUDIO },
  { id: "kit-808", name: "808 kit", group: "Drum kits", range: [0, 0], hint: "The classic analog drum machine: boomy kick, tight hats, cowbell", kit: true, pieces: K808 },
  { id: "kit-909", name: "909 kit", group: "Drum kits", range: [0, 0], hint: "Punchy house and techno drums", kit: true, pieces: K909 },
  { id: "kit-lofi", name: "Lo-fi kit", group: "Drum kits", range: [0, 0], hint: "Dusty, soft drums with brushes and vinyl crackle", kit: true, pieces: LOFI },
  { id: "kit-body", name: "Body & beatbox", group: "Drum kits", range: [0, 0], hint: "Mouth drums, claps, snaps, slaps, stomps", kit: true, pieces: BODY },
  { id: "kit-found", name: "Kitchen & desk", group: "Found sounds", range: [0, 0], hint: "Cup taps, glass clinks, spoons on pans, table knocks, coins, water drops", kit: true, pieces: FOUND },
  { id: "kit-world", name: "World percussion", group: "World percussion", range: [0, 0], hint: "Congas, bongos, djembe, cajón, tabla, taiko, shakers, bells", kit: true, pieces: WORLD },
  { id: "kit-fx", name: "FX", group: "FX", range: [0, 0], hint: "Risers, impacts, sweeps, scratches, air horn, lasers", kit: true, pieces: FX },
];

export const LIBRARY: InstrumentInfo[] = [...melodic, ...kits];
export const BY_ID: Record<string, InstrumentInfo> = Object.fromEntries(LIBRARY.map((i) => [i.id, i]));

/**
 * Level trims, from rendering every sound offline and comparing its loudness over the first half second with the
 * original instrument of its family (pads with the pad, winds with the flute and brass…), so a new track sits at a
 * sensible level next to the others. The original instruments are left as they were.
 */
const TRIM: Record<string, number> = {
  "lofi-keys": 0.55, wurli: 0.65, celesta: 0.65, "music-box": 0.6, "toy-piano": 0.8, harpsichord: 1.6, clav: 1.2, accordion: 3,
  vibes: 0.75, kalimba: 0.65, handpan: 0.55, tubular: 0.6, gamelan: 0.55, "steel-drum": 0.8, glock: 0.85,
  electric: 0.8, mandolin: 1.3, koto: 1.15, sitar: 1.5,
  violin: 1.4, timpani: 0.45, "orch-hit": 1.2,
  trumpet: 1.5, sax: 1.2, harmonica: 1.6, horn: 0.6, ocarina: 0.75, whistle: 0.8,
  "choir-aah": 4, "choir-ooh": 2.2, "vocal-chop": 1.2, talkbox: 2,
  "sweep-pad": 1.6, "glass-pad": 0.6, supersaw: 1.5, "chip-pulse": 2, "sine-lead": 0.6, "house-organ": 1.5, "brass-synth": 1.4,
  glasses: 0.6, pans: 0.75,
};
const PIECE_TRIM: Record<string, Record<string, number>> = {
  "kit-808": { Cymbal: 2.2, "Open hat": 2.2, "Closed hat": 2.2, Cowbell: 1.6, Snare: 0.85 },
  "kit-909": { Snare: 0.65, Kick: 0.85 },
  "kit-body": { "“Hey!”": 2.5, "Beatbox “k”": 2.5 },
  "kit-found": { "Spoon on pan": 0.85 },
  "kit-world": { Guiro: 2.5, "Cajón slap": 0.85, Timbale: 0.85 },
  "kit-fx": { Impact: 0.75, "Air horn": 1.8 },
};
for (const i of LIBRARY) {
  if (TRIM[i.id]) i.gain = TRIM[i.id];
  const pt = PIECE_TRIM[i.id];
  if (pt) for (const p of i.pieces ?? []) if (pt[p.name]) p.gain = pt[p.name];
}

/** A sound you recorded or uploaded, played at the pitch it was made (as an instrument) or as it is (in a kit). */
export interface Sample {
  id: string;
  n: number;
  name: string;
  duration: number;
  root: number; // the MIDI note it sounds at
  pitched: boolean;
}

const sampleBuffers = new Map<string, AudioBuffer>();
const sampleInfo = new Map<string, Sample>();
export function registerSample(s: Sample, b: AudioBuffer) {
  sampleBuffers.set(s.id, b);
  sampleInfo.set(s.id, s);
}
export const hasSample = (id: string) => sampleBuffers.has(id);
export const sampleById = (id: string) => sampleInfo.get(id);
export const sampleByNumber = (n: number) => [...sampleInfo.values()].find((s) => s.n === n);

/** Plays a recorded sound: `rate` 1 is as recorded. It plays to its end, or stops soon after the note if `gate`. */
export function playSample(n: Note, id: string, rate: number, gate: boolean): number {
  const b = sampleBuffers.get(id);
  if (!b) return n.when;
  const s = n.ctx.createBufferSource();
  s.buffer = b;
  s.playbackRate.value = rate;
  const g = n.ctx.createGain();
  g.gain.setValueAtTime(0, n.when);
  g.gain.linearRampToValueAtTime(n.level * 0.9, n.when + 0.002 + n.soft);
  let stop = n.when + b.duration / rate;
  if (gate && n.end < stop) {
    g.gain.setValueAtTime(n.level * 0.9, n.end);
    g.gain.setTargetAtTime(0, n.end, 0.06);
    stop = n.end + 0.4;
  }
  let chain: AudioNode = s;
  if (n.bright < 0.95) chain = chain.connect(filter(n.ctx, "lowpass", 16000 * n.bright * n.bright, 0.7));
  else if (n.bright > 1.05) {
    const shelf = filter(n.ctx, "highshelf", 4000, 0.7);
    shelf.gain.value = 6 * Math.log2(n.bright);
    chain = chain.connect(shelf);
  }
  chain.connect(g).connect(n.out);
  run([s], n.when, stop);
  return stop;
}
