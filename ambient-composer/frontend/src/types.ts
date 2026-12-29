export type Conf = number; // 0..1

export interface KeyEst {
  tonic: number | null;
  mode: "major" | "minor" | null;
  label: string;
  confidence: Conf;
  alternatives: string[];
  method: string;
}

export interface Tempo {
  bpm: number | null;
  confidence: Conf;
  pulsed: boolean;
  label: string;
  octave_alternatives: string[];
  method: string;
}

export interface Mood {
  label: string;
  arousal: number;
  valence: number;
  confidence: Conf;
  method: string;
}

export interface Timbre {
  tags: string[];
  primary: string;
  confidence: Conf;
  method: string;
}

export interface Section {
  id: string;
  track_id: string;
  index: number;
  start: number;
  end: number;
  duration: number;
  loudness_db: number;
  brightness_hz: number;
  onset_density: number;
  melodic: number;
  key: KeyEst;
  energy: number;
  role: string;
  role_confidence: Conf;
  mood: Mood;
  timbre: Timbre;
  theme_id?: string;
  theme_similarity?: number;
  description: string;
  loop?: { a: number; b: number; similarity: number; usable: boolean; gain_s: number } | null;
  starts_quiet: boolean;
  ends_decaying: boolean;
}

export interface AiListening {
  instrumentation?: { name: string; confidence: number }[];
  ensemble?: string;
  mood?: string[];
  energy?: string;
  texture?: string;
  melody?: string;
  model?: string;
  method?: string;
  error?: string;
}

export interface TrackAnalysis {
  duration: number;
  tempo: Tempo;
  key: KeyEst;
  chords: { summary: { chord: string; numeral: string | null; share: number }[]; confidence: Conf; method: string };
  harmony: { description: string };
  timbre: Timbre;
  loudness_db: number;
  dynamics: number;
  melodic: number;
  sections: Section[];
  ai_listening?: AiListening;
  melody_notes: number;
}

export interface Track {
  id: string;
  filename: string;
  ext: string;
  size: number;
  duration: number;
  format: string;
  sample_rate: number;
  channels: number;
  status: string;
  analysis_status: "pending" | "running" | "done" | "error";
  analysis_error?: string | null;
  clipped_samples: number;
  peak_db: number;
  from_video?: boolean;
  stored_as?: string;
  analysis?: TrackAnalysis;
}

export interface Theme {
  id: string;
  name: string;
  tracks: string[];
  confidence: Conf;
  importance: number;
  occurrences: { track_id: string; start: number; end: number; score: number; sections: string[] }[];
  reference: { track_id: string; start: number; end: number };
  method: string;
}

export interface Transition {
  technique: string;
  duration: number;
  score: number | null;
  reason: string;
  notes: string[];
  description: string;
}

export interface Block {
  id: string;
  kind: "original" | "extended" | "variation" | "texture" | "bridge" | "ai_extension";
  track_id: string;
  section_id: string;
  section_ids?: string[];
  passage_id?: string;
  to_section_id?: string;
  src_start: number;
  src_end: number;
  duration: number;
  start: number;
  act: string;
  role: string;
  theme_id?: string | null;
  energy: number;
  target_energy: number;
  stretch?: number;
  treatment?: string;
  coda?: boolean;
  full_song?: boolean;
  round?: number;
  song_start?: number;
  song_end?: number;
  label: string;
  description: string;
  transition_in: Transition;
  transition_out?: { technique: string; duration: number };
  processing: Record<string, number | null>;
  loop?: { a: number; b: number; reps: number };
}

export interface Act {
  kind: string;
  name: string;
  start: number;
  end: number;
  energy: [number, number];
}

export interface Settings {
  mode: "remix" | "ambient";
  duration_min: number;
  intensity: "subtle" | "moderate" | "strong";
  melodic_preservation: "low" | "medium" | "high";
  variation: "low" | "medium" | "high";
  transition_style: "smooth" | "atmospheric" | "blend";
  effects: { reverb: boolean; delay: boolean; spatial: boolean; textures: boolean };
  excluded_tracks: string[];
  respect_track_order: boolean;
  full_songs?: boolean;
  use_ai_extension: boolean;
  seed: number;
}

export interface PlanSummary {
  minutes_by_kind: Record<string, number>;
  minutes_by_track: Record<string, number>;
  original_share: number;
  transitions: Record<string, number>;
  mean_transition_score: number | null;
  min_transition_score: number | null;
  theme_appearances: { theme_id: string; theme: string; time: number; block_id: string; kind: string; track_id: string }[];
  max_section_repeats: number;
  block_count: number;
  warnings: string[];
  source_seconds: number;
}

export interface Plan {
  id: string;
  blocks: Block[];
  total_duration: number;
  target_duration: number;
  acts: Act[];
  settings: Settings;
  summary: PlanSummary;
  edited?: boolean;
}

export interface Job {
  id: string;
  type: string;
  status: "queued" | "running" | "done" | "error";
  progress: number;
  message: string;
  error: string | null;
  started?: number;
}

export interface RenderInfo {
  id: string;
  status: "queued" | "running" | "done" | "error";
  created: number;
  duration: number;
  error?: string;
  files?: Record<string, number>;
  qa?: {
    integrated_lufs: number;
    true_peak_dbtp: number;
    clipped_samples: number;
    duration_s: number;
    issues: string[];
    passed: boolean;
    silence_gaps: number;
  };
}

export interface ProviderInfo {
  name: string;
  kind: string;
  available: boolean;
  reason: string | null;
  env_vars: string[];
  cost: string;
  license: string;
  tested: boolean;
  quality_note: string;
}

export interface Project {
  id: string;
  name: string;
  created: number;
  updated: number;
  tracks: Track[];
  settings: Settings;
  plan: Plan | null;
  plan_approved: boolean;
  renders: RenderInfo[];
  jobs: Record<string, Job>;
  themes: Theme[];
  providers: ProviderInfo[];
  ai_listening: boolean;
  cover?: { width: number; height: number; square: boolean; updated: number } | null;
  tags?: { title?: string; artist?: string; album?: string; comment?: string };
  limits: { min_tracks: number; max_tracks: number };
}

export interface ProjectListItem {
  id: string;
  name: string;
  created: number;
  updated: number;
  tracks: number;
  renders: number;
  duration_min: number;
}

export interface Compatibility {
  tracks: {
    tracks: string[];
    matrix: { score: number; best?: number; harmonic?: number; rhythmic?: number; timbral?: number; atmospheric?: number; key_relation?: string }[][];
    method: string;
  };
  section_pairs: {
    from: string;
    to: string;
    score: number;
    harmonic: number;
    rhythmic: number;
    timbral: number;
    atmospheric: number;
    beat_sync: boolean;
    notes: string[];
    avoid?: boolean;
  }[];
}

export interface BeatSpec {
  genres: string[];
  moods: string[];
  bpm: number | null;
  key: string;
  duration: number;
  instruments: string;
  description: string;
  variations: number;
  takes?: number;
  use_reference_audio?: boolean;
  use_model_caption?: boolean;
}

export interface BeatVersion {
  id: string;
  number: number;
  created: number;
  caption: string;
  seed: number | null;
  bpm: number | null;
  key: string | null;
  duration: number;
  liked: boolean;
  feedback: string | null;
  engine: string;
  used_reference?: boolean;
  arrangement?: string | null;
  hook?: string | null;
  score?: number | null;
  takes?: number[] | null;
  master?: { gain_db: number; lufs: number; top_cut_db: number } | null;
}

export interface Beat {
  id: string;
  name: string;
  created: number;
  updated: number;
  spec: BeatSpec;
  feedback: { time: number; text: string; chips: string[]; version: string | null }[];
  versions: BeatVersion[];
  reference: null | BeatReference;
  job?: Job;
  understand_job?: Job;
  last_job?: { id: string; caption?: string; log?: string };
  caption_preview: string;
  in_run_list: boolean;
  live_active: boolean;
  live_host?: "Kaggle" | "Colab";
  options: { genres: string[]; moods: string[]; quick_feedback: string[] };
}

export interface ReferenceProfile {
  bpm: number | null;
  bpm_alternatives: string[];
  key: string;
  mode: string | null;
  key_confidence: number;
  chord_loop: string[];
  harmony: string;
  brightness_hz: number;
  percussive: number;
  energy: number;
  arc: string | null;
  melody_register: string | null;
  drums: {
    kick_per_beat?: number; snare_per_beat?: number; hats_per_beat?: number; kick_on_beats?: number; hat_roll?: boolean;
    swing?: { level: string; ratio: number; swung: boolean }; snare_spacing_beats?: number;
  };
  tone: { sub_share: number; low_share: number; rolloff_hz: number; stereo_width: number };
  vocal_share: number | null;
  excerpt: [number, number];
  duration: number;
  genres: { genre: string; score: number; why: string }[];
  genre_confident: boolean;
  moods: string[];
  suggested: { instruments: string; description: string };
}

export interface BeatReference {
  filename: string;
  added: number;
  bpm: number | null;
  key: string;
  vocals_removed: boolean;
  filled?: string[];
  profile?: ReferenceProfile;
  model: null | { caption: string; bpm: number | null; keyscale: string; timesignature: string; time: number };
}

export interface BeatListItem {
  id: string;
  name: string;
  created: number;
  updated: number;
  versions: number;
  genres: string[];
}

export interface AppSettings {
  kaggle: { username: string; has_token: boolean; token_source: string | null };
}

export interface LiveSession {
  configured: boolean;
  active: boolean;
  session?: string;
  started?: number;
  stage?: string;
  ready?: boolean;
  error?: string | null;
  hint?: string | null;
  url?: string;
  pending?: number;
  idle_left?: number | null;
  sent?: number;
  started_now?: boolean;
  where?: "kaggle" | "colab";
  queue?: LiveQueueItem[];
}

export interface LiveQueueItem {
  job_id: string;
  bid: string | null;
  name: string;
  state: "generating" | "listening" | "waiting" | "downloading";
  position: number;
  type: "generate" | "understand";
  variations?: number;
  duration?: number;
}

export interface RunListItem {
  bid: string;
  name: string;
  added: number;
  genres: string[];
  moods: string[];
  variations: number;
  duration: number;
  minutes: number;
  reference: boolean;
}

export interface RunList {
  items: RunListItem[];
  minutes: number;
  max: number;
}

export type SongStem = "original" | "instrumental" | "vocals";

export interface Song {
  id: string;
  name: string;
  filename: string;
  created: number;
  updated: number;
  duration: number;
  from_video: boolean;
  status: "queued" | "processing" | "done" | "error";
  quality: "best" | "fast" | null;
  requested_quality?: "best" | "fast";
  error: string | null;
  stems: SongStem[];
  seconds: number | null;
  separated?: number;
  has_cover: boolean;
  tags: { artist: string; album: string };
  job?: Job;
}

export interface SeparationEngine {
  label: string;
  installed: boolean;
  downloaded: boolean;
  size_mb: number;
  credit: string;
}

export interface VocalsList {
  songs: Song[];
  engines: { best: SeparationEngine; fast: SeparationEngine };
  default_quality: "best" | "fast";
  speed: Record<"best" | "fast", { ratio: number; measured: boolean }>;
}

export interface AlbumOption {
  kind: "full" | "edit" | "fade" | "asis";
  length: number;
  score: number;
  why: string;
}

export interface AlbumTrack {
  id: string;
  bid?: string;
  vid?: string;
  sid?: string;
  title: string;
  source: string;
  source_len: number | null;
  missing?: boolean;
  trim?: boolean;
  vocals?: boolean;
  outdated?: boolean;
}

export interface AlbumSongSource {
  sid: string;
  name: string;
  duration: number;
  made: number;
  bpm: number | null;
  key: string | null;
  stale: boolean;
}

export interface SingTrimOptions {
  full: number;
  options: AlbumOption[];
  current: SingInput["trim"] | null;
  locked: boolean;
  tempo: number;
  abrupt_end: boolean;
}

export interface AlbumDetails {
  title: string;
  artist: string;
  real_name: string;
  genre: string;
  genre2: string;
  release_date: string;
  label: string;
  year: number;
  language: string;
  ai_note: string;
}

export interface Album {
  id: string;
  created: number;
  updated: number;
  tracks: AlbumTrack[];
  favorite: string | null;
  keep_order: boolean;
  plan: null | {
    seed: number;
    order: string[];
    tracks: Record<string, { choice: AlbumOption | null; options: AlbumOption[]; tempo: number; key: string; lufs: number }>;
    flow: { from: string; to: string; score: number; text: string }[];
    problems: string[];
  };
  rendered: null | { time: number; files: { id: string; num: string; length: number; lufs: number }[] };
  has_cover: boolean;
  cover_source: { width: number; height: number } | null;
  details: AlbumDetails;
  job?: Job;
  total: number;
  release_type: string;
  checks: { ok: boolean; text: string; level: "ok" | "warn" | "error" }[];
  ai_note_default: string;
}

export interface AlbumListItem {
  id: string;
  title: string;
  artist: string;
  tracks: number;
  updated: number;
  has_cover: boolean;
}

export interface AlbumSource {
  bid: string;
  name: string;
  genres: string[];
  versions: { vid: string; number: number; duration: number; liked: boolean; bpm: number | null; key: string | null }[];
}

// ------------------------------------------------------------ singing studio
export type SingSlot = "inst" | "lead" | "bv1" | "bv2" | "bv3";
export interface SingInput {
  name: string;
  duration: number;
  token: string;
  clipped: number;
  from_video?: boolean;
  bid?: string;
  vid?: string;
  bpm?: number | null;
  recorded?: { offset: number };
  trim?: { length: number; kind: string; why: string; full: number };
}
export interface SingSettings {
  style: "natural" | "medium" | "hard";
  strictness: "off" | "gentle" | "strict";
  tighten: boolean;
  vocal_db: number;
  bv_db: number;
  reverb: number;
}
export interface SingVocalReport {
  offset: number;
  auto_offset: number;
  bleed: boolean;
  cleaned: boolean;
  how: string;
  sure: boolean;
  alternatives: number[];
  phrases: number;
  tightened: number;
  notes: number;
  cut_notes: number;
  median_cents_off: number;
  lost_end: number;
  lost_start: number;
}
export interface SingCut { slot: SingSlot; start: number; end: number; why: string; n: number }
export interface SingResult {
  made: number;
  key: { label: string; tonic: number | null; mode: string | null; confidence: number };
  tempo: number;
  vocals: Partial<Record<SingSlot, SingVocalReport>>;
  cuts: SingCut[];
  lufs: number;
  duration: number;
  settings: SingSettings;
}
export interface SingSession {
  id: string;
  name: string;
  inputs: Partial<Record<SingSlot, SingInput>>;
  settings: SingSettings;
  nudge: Partial<Record<SingSlot, number>>;
  result: SingResult | null;
  stale: boolean;
  updated: number;
  job?: Job;
  separation: { installed: boolean };
  instrumental?: { tempo: number; key: string; beat: number };
}
export interface SingListItem { id: string; name: string; updated: number; inputs: SingSlot[]; done: boolean }

export type CleanStrength = "light" | "medium" | "strong";
export type CleanKind = "song" | "vocals";

export interface CleanFix {
  time: number;
  end: number;
  kind: "crack" | "chop" | "dropout" | "click";
  detail: string;
}

export interface CleanReport {
  strength: CleanStrength;
  events: CleanFix[];
  counts: { crack: number; chop?: number; dropout: number; click: number };
  smoothed_s: number;
  deessed_s: number;
  changed_db?: number | null;
  level_note?: string;
}

export interface CleanSong {
  id: string;
  name: string;
  filename: string;
  created: number;
  updated: number;
  duration: number;
  from_video: boolean;
  kind: CleanKind;
  strength: CleanStrength;
  status: "queued" | "processing" | "done" | "error";
  error: string | null;
  report: CleanReport | null;
  seconds: number | null;
  cleaned: number | null;
  job?: Job;
}

// ------------------------------------------------------------ editor
export type EdInstrument = string; // an id from the sound library, or "sample:<id>" for a sound you recorded
export type EdPlay = "written" | "strum" | "arp-up" | "arp-down" | "arp-updown" | "repeat";
export interface EdNote {
  id: string;
  t: number; // start, in beats from bar 1
  d: number; // length, in beats
  p: number; // MIDI pitch (drums: the drum piece)
  v: number; // velocity 0.05–1
}
export interface EdStyle {
  play: EdPlay;
  rate: number; // beats per step for arpeggios and repeats
  strum_ms: number;
  swing: number; // 0–1
  swing_grid: 8 | 16;
  humanize: number; // 0–1
  length: number; // note length multiplier
  attack: number; // 0–1, softer start
  tone: number; // 0–1, darker to brighter
  octave: number;
  tune?: number; // semitones (kits: the whole kit up or down)
  reverb: number; // 0–1
  echo: number; // 0–1
}
export interface EdTrack {
  id: string;
  name: string;
  instrument: EdInstrument;
  notes: EdNote[];
  gain: number;
  pan: number;
  mute: boolean;
  solo: boolean;
  style: EdStyle;
}
export interface EdSample {
  id: string;
  n: number; // its row in "Your kit"
  name: string;
  duration: number;
  root: number; // the MIDI note it sounds at
  pitched: boolean;
}
export interface EdKey { tonic: number | null; mode: "major" | "minor" | null; label: string }
export interface EditorSession {
  id: string;
  name: string;
  created: number;
  updated?: number;
  source: { kind?: string; filename?: string; beat_id?: string; version_id?: string };
  duration: number;
  bpm: number;
  offset: number;
  detected: { bpm: number; offset: number; key: EdKey };
  beats_per_bar: number;
  key: EdKey;
  beat_gain: number;
  tracks: EdTrack[];
  /** Stretches of the beat left out of the song: [from, to) in beats from bar 1. */
  cuts?: [number, number][];
  mixed: { at: number; duration: number; note: string | null } | null;
  settings?: { snap?: number; zoom?: number; in_key?: boolean };
  samples?: EdSample[];
}
/** A part of the beat found by listening (on bar lines; beats from bar 1). */
export interface EdPart {
  a: number;
  b: number;
  label: string;
}
export interface EditorListItem {
  id: string;
  name: string;
  created: number;
  updated?: number;
  duration: number;
  bpm: number;
  key: EdKey;
  tracks: number;
  notes: number;
  mixed: EditorSession["mixed"];
}
