import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { albumApi, editorApi, type EditorPatch } from "../api";
import { cutSeconds, DEFAULT_STYLE, Engine, renderMix } from "../editor/engine";
import { DRUM_PATTERNS, PROGRESSIONS, drumPattern, groovable, progression, roleMap } from "../editor/patterns";
import { GROUPS, INST, INSTRUMENTS, isKit, kitRows, type Piece } from "../editor/synth";
import { usePlayer } from "../player";
import type { AlbumSource, EdInstrument, EdPart, EdSample, EdKey, EdNote, EdPlay, EdStyle, EdTrack, EditorListItem, EditorSession } from "../types";
import { fmtTime, trackColor } from "../util";
import { Overview, partColor } from "./editor/Overview";
import { newId, PianoRoll, type ChordKind, type RollHandle } from "./editor/PianoRoll";
import { SoundPicker, soundName } from "./editor/SoundPicker";
import { ROLES, auditionStart, defaultRole, gainForRole, makePart, rolesFor, styleForRole, type Feel, type HarmonyBar, type PartRole } from "../editor/autopart";

interface Audition { tid: string; role: PartRole; feel: Feel; seed: number; from: number }

const PITCHES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];

// ===================================================================== list page
export function EditorList({ go }: { go: (h: string) => void }) {
  const [items, setItems] = useState<EditorListItem[] | null>(null);
  const [beats, setBeats] = useState<AlbumSource[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = () => {
    editorApi.list().then((r) => setItems(r.sessions)).catch((e) => setErr(e.message));
    albumApi.sources().then(setBeats).catch(() => setBeats([]));
  };
  useEffect(load, []);

  const open = async (p: Promise<EditorSession>, what: string) => {
    setErr(null);
    setBusy(what);
    try {
      go(`#/editor/${(await p).id}`);
    } catch (e: any) {
      setErr(e.message);
      setBusy(null);
    }
  };
  const upload = (f: File | undefined) => f && open(editorApi.upload(f), `Reading ${f.name} and finding its tempo…`);

  return (
    <div className="stack">
      <div className="step-header">
        <div>
          <h1>Editor</h1>
          <p className="muted">
            Add your own instruments on top of a beat: piano, keys, strings, guitar, bass, 808, drums and more. Place
            notes where you want them, choose how each instrument is played (strummed, arpeggiated, rolled, swung,
            humanized), then export the whole song.
          </p>
        </div>
      </div>
      {err && <div className="banner error">{err}</div>}
      <div className="ed-start">
        <div className="card stack">
          <h3 style={{ margin: 0 }}>Start from a file</h3>
          <div
            className={`dropzone ${over ? "over" : ""}`}
            onClick={() => !busy && input.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setOver(false);
              if (!busy) upload(e.dataTransfer.files[0]);
            }}
          >
            {busy ? <span>{busy}</span> : (
              <>
                <strong>Drop a beat here</strong>
                <div className="muted small">or click to choose · MP3, WAV, FLAC, M4A… up to 20 minutes</div>
              </>
            )}
            <input ref={input} type="file" accept="audio/*,video/*" hidden onChange={(e) => upload(e.target.files?.[0])} />
          </div>
          <p className="muted small" style={{ margin: 0 }}>
            The Editor finds the tempo, where bar 1 starts and the key, so your notes line up with the beat.
          </p>
        </div>
        <div className="card stack">
          <h3 style={{ margin: 0 }}>Or a beat you made</h3>
          {beats === null && <div className="muted">Loading…</div>}
          {beats?.length === 0 && <div className="muted">No Beat Maker beats yet.</div>}
          <div className="ed-beats">
            {beats?.map((b) => (
              <div key={b.bid} className="ed-beat">
                <div className="ed-beat-name">{b.name}</div>
                <div className="chips">
                  {b.versions.map((v) => (
                    <button key={v.vid} className="chip" disabled={!!busy}
                      onClick={() => open(editorApi.fromBeat(b.bid, v.vid), `Opening ${b.name} v${v.number}…`)}>
                      v{v.number}{v.liked ? " ♥" : ""} · {fmtTime(v.duration)}{v.bpm ? ` · ${Math.round(v.bpm)} bpm` : ""}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
      {!!items?.length && (
        <div className="card stack">
          <h3 style={{ margin: 0 }}>Your edits</h3>
          <div className="ed-list">
            {items.map((s) => (
              <div key={s.id} className="ed-item">
                <button className="link ed-item-name" onClick={() => go(`#/editor/${s.id}`)}>{s.name}</button>
                <span className="muted small">
                  {fmtTime(s.duration)} · {Math.round(s.bpm)} bpm · {s.key.label} · {s.tracks} track{s.tracks === 1 ? "" : "s"},
                  {" "}{s.notes} note{s.notes === 1 ? "" : "s"}{s.mixed ? " · exported" : ""}
                </span>
                <span className="row tight" style={{ marginLeft: "auto" }}>
                  <button className="btn small" onClick={() => go(`#/editor/${s.id}`)}>Open</button>
                  <button className="btn small ghost" onClick={() => editorApi.duplicate(s.id).then(load)}>Duplicate</button>
                  <button className="btn small ghost danger" onClick={() => {
                    if (confirm(`Delete “${s.name}”?`)) editorApi.remove(s.id).then(load);
                  }}>Delete</button>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ===================================================================== the editor
interface Doc {
  name: string;
  bpm: number;
  offset: number;
  beats_per_bar: number;
  key: EdKey;
  beat_gain: number;
  tracks: EdTrack[];
  cuts: [number, number][];
}
const docOf = (s: EditorSession): Doc => ({
  name: s.name, bpm: s.bpm, offset: s.offset, beats_per_bar: s.beats_per_bar, key: s.key, beat_gain: s.beat_gain,
  tracks: s.tracks.map((t) => ({ ...t, style: { ...DEFAULT_STYLE, ...t.style } })), cuts: s.cuts ?? [],
});

// ---- cut-out ranges (beats): kept sorted and merged
type Range = [number, number];
function mergeRanges(rs: Range[]): Range[] {
  const out: Range[] = [];
  for (const [a, b] of [...rs].sort((x, y) => x[0] - y[0])) {
    if (b - a < 1e-6) continue;
    const last = out[out.length - 1];
    if (last && a <= last[1] + 1e-6) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}
function subtractRange(rs: Range[], [a, b]: Range): Range[] {
  return mergeRanges(rs.flatMap(([x, y]): Range[] => {
    if (y <= a || x >= b) return [[x, y]];
    const keep: Range[] = [];
    if (x < a) keep.push([x, a]);
    if (y > b) keep.push([b, y]);
    return keep;
  }));
}
const overlaps = (rs: Range[], [a, b]: Range) => rs.some(([x, y]) => x < b - 1e-6 && y > a + 1e-6);
const covers = (rs: Range[], [a, b]: Range) => rs.some(([x, y]) => x <= a + 1e-6 && y >= b - 1e-6);

const SNAPS: { v: number; label: string }[] = [
  { v: 4, label: "1 bar" }, { v: 2, label: "1/2" }, { v: 1, label: "1/4" }, { v: 0.5, label: "1/8" },
  { v: 0.25, label: "1/16" }, { v: 0.125, label: "1/32" }, { v: 1 / 3, label: "1/8 T" }, { v: 1 / 6, label: "1/16 T" },
];
const RATES: { v: number; label: string }[] = [
  { v: 1, label: "1/4" }, { v: 0.5, label: "1/8" }, { v: 1 / 3, label: "1/8 T" }, { v: 0.25, label: "1/16" },
  { v: 1 / 6, label: "1/16 T" }, { v: 0.125, label: "1/32" },
];
const PLAYS: { v: EdPlay; label: string; hint: string }[] = [
  { v: "written", label: "As written", hint: "Every note exactly where you put it" },
  { v: "strum", label: "Strum", hint: "Chords strummed like a guitar, down then up" },
  { v: "arp-up", label: "Arpeggio ↑", hint: "Chord notes one after another, going up" },
  { v: "arp-down", label: "Arpeggio ↓", hint: "Chord notes one after another, going down" },
  { v: "arp-updown", label: "Arpeggio ↕", hint: "Up then back down" },
  { v: "repeat", label: "Repeat / rolls", hint: "Each note retriggered at the rate below (hi-hat rolls, stabs)" },
];
const CHORDS: { v: ChordKind; label: string }[] = [
  { v: "note", label: "Single note" }, { v: "triad", label: "Chord" }, { v: "seventh", label: "7th chord" },
  { v: "power", label: "Power" }, { v: "octave", label: "Octave" },
];

const NO_SAMPLES: EdSample[] = [];

/** Sensible starting settings per instrument. */
function styleFor(i: EdInstrument): EdStyle {
  const s = { ...DEFAULT_STYLE };
  const g = INST[i]?.group;
  if (g === "Strings & orchestra" || g === "Voices" || /pad/.test(i)) s.reverb = 0.35;
  if (g === "Mallets & bells" || i === "pluck" || i === "music-box" || i === "celesta") Object.assign(s, { reverb: 0.25, echo: 0.15 });
  if (g === "Bass") s.reverb = 0;
  if (isKit(i)) s.reverb = 0.06;
  if (i === "kit-fx") s.reverb = 0.2;
  if (i === "glasses" || i === "wine-glass" || i === "cups" || i === "bottles") s.reverb = 0.2;
  if (["guitar", "steel-guitar", "ukulele"].includes(i)) Object.assign(s, { play: "strum", strum_ms: 28 });
  if (i === "harp") Object.assign(s, { play: "strum", strum_ms: 60 });
  return s;
}

export function EditorPage({ eid, go }: { eid: string; go: (h: string) => void }) {
  const player = usePlayer();
  const [sess, setSess] = useState<EditorSession | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [ready, setReady] = useState(false);
  const [sel, setSel] = useState<string | null>(null);
  const [snap, setSnap] = useState(0.25);
  const [zoom, setZoom] = useState(48);
  const [inKey, setInKey] = useState(true);
  const [chord, setChord] = useState<ChordKind>("note");
  const [playing, setPlaying] = useState(false);
  const [loopOn, setLoopOn] = useState(false);
  const [loop, setLoop] = useState<[number, number] | null>(null);
  const [metro, setMetro] = useState(false);
  const [view, setView] = useState<[number, number]>([0, 16]);
  const [saving, setSaving] = useState<"saved" | "saving" | "error">("saved");
  const [adding, setAdding] = useState(false);
  const [parts, setParts] = useState<EdPart[] | null>(null);
  const [aud, setAud] = useState<Audition | null>(null);
  const [writing, setWriting] = useState<string | null>(null);
  const [writeForMe, setWriteForMe] = useState(true);
  const harmony = useRef<{ grid: string; bars: Promise<HarmonyBar[]> } | null>(null);
  const [exp, setExp] = useState<{ busy: boolean; progress: number; err?: string }>({ busy: false, progress: 0 });
  const [, setTick] = useState(0);
  const lastEdit = useRef(0);

  const engine = useRef<Engine>(null as unknown as Engine);
  if (!engine.current) engine.current = new Engine();
  const roll = useRef<RollHandle>(null);
  const past = useRef<Doc[]>([]);
  const future = useRef<Doc[]>([]);
  const docRef = useRef<Doc | null>(null);
  docRef.current = doc;

  // ---------------------------------------------------------------- loading
  useEffect(() => {
    let dead = false;
    editorApi.get(eid).then((s) => {
      if (dead) return;
      setSess(s);
      const d = docOf(s);
      setDoc(d);
      setSel(d.tracks[0]?.id ?? null);
      if (s.settings?.snap) setSnap(s.settings.snap);
      if (s.settings?.zoom) setZoom(s.settings.zoom);
      if (s.settings?.in_key === false) setInKey(false);
      if (s.samples?.length) engine.current.samples(s.samples, (id) => editorApi.sampleUrl(eid, id)).catch(() => undefined);
      fetch(editorApi.fileUrl(eid, "beat.json")).then((r) => r.json()).then((p) => !dead && setPeaks(p)).catch(() => undefined);
      engine.current.load(editorApi.fileUrl(eid, "beat.flac")).then(() => !dead && setReady(true))
        .catch((e) => !dead && setErr(`The beat could not be loaded in the browser: ${e.message || e}`));
    }).catch((e) => setErr(e.message));
    const eng = engine.current;
    eng.onEnd = () => setPlaying(false);
    return () => {
      dead = true;
      eng.close();
    };
  }, [eid]);

  // the beat's parts, on the current grid (found again when the tempo or bar 1 changes)
  const grid = doc ? `${doc.bpm}|${doc.offset}|${doc.beats_per_bar}` : "";
  useEffect(() => {
    if (!grid) return;
    const [bpm, offset, bpb] = grid.split("|").map(Number);
    let dead = false;
    setParts(null);
    const t = window.setTimeout(() => {
      editorApi.parts(eid, bpm, offset, bpb).then((r) => !dead && setParts(r.parts)).catch(() => !dead && setParts([]));
    }, 600);
    return () => {
      dead = true;
      window.clearTimeout(t);
    };
  }, [eid, grid]);

  // the engine always plays the latest version
  useEffect(() => {
    if (doc && sess) engine.current.update({ ...doc, duration: sess.duration });
  }, [doc, sess]);

  // ---------------------------------------------------------------- saving
  const pending = useRef<EditorPatch | null>(null);
  const timer = useRef<number | null>(null);
  const settings = useMemo(() => ({ snap, zoom, in_key: inKey }), [snap, zoom, inKey]);
  const flush = useCallback(async () => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    const body = pending.current;
    if (!body) return;
    pending.current = null;
    setSaving("saving");
    try {
      await editorApi.patch(eid, body);
      setSaving(pending.current ? "saving" : "saved");
    } catch (e: any) {
      setSaving("error");
      setErr(`Not saved: ${e.message}`);
    }
  }, [eid]);
  const first = useRef(true);
  useEffect(() => {
    if (!doc) return;
    if (first.current) {
      first.current = false;
      return;
    }
    pending.current = { ...doc, key: { tonic: doc.key.tonic, mode: doc.key.mode }, settings };
    setSaving("saving");
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, 700);
  }, [doc, settings, flush]);
  useEffect(() => {
    const out = () => {
      const body = pending.current;
      if (!body) return;
      pending.current = null;
      editorApi.patchKeepalive(eid, body).catch(() => editorApi.patch(eid, body).catch(() => undefined));
    };
    window.addEventListener("beforeunload", out);
    return () => {
      window.removeEventListener("beforeunload", out);
      out();
    };
  }, [eid]);

  // ---------------------------------------------------------------- editing with undo
  const begin = useCallback(() => {
    const d = docRef.current;
    if (!d) return;
    past.current.push(d);
    if (past.current.length > 150) past.current.shift();
    future.current = [];
  }, []);
  const edit = useCallback((fn: (d: Doc) => Doc, undoable = true) => {
    const d = docRef.current;
    if (!d) return;
    if (undoable) begin();
    lastEdit.current = Date.now();
    setDoc(fn(d));
  }, [begin]);
  /** Live changes during a drag (the undo point was taken when it started). */
  const live = useCallback((fn: (d: Doc) => Doc) => {
    const d = docRef.current;
    if (!d) return;
    lastEdit.current = Date.now();
    setDoc(fn(d));
  }, []);
  const undo = useCallback(() => {
    const d = docRef.current;
    const prev = past.current.pop();
    if (!d || !prev) return;
    future.current.push(d);
    lastEdit.current = Date.now();
    setDoc(prev);
  }, []);
  const redo = useCallback(() => {
    const d = docRef.current;
    const next = future.current.pop();
    if (!d || !next) return;
    past.current.push(d);
    lastEdit.current = Date.now();
    setDoc(next);
  }, []);

  const track = doc?.tracks.find((t) => t.id === sel) ?? null;
  const samples: EdSample[] = sess?.samples ?? NO_SAMPLES;
  const setTrack = (id: string, fn: (t: EdTrack) => EdTrack, undoable = true) =>
    (undoable ? edit : live)((d) => ({ ...d, tracks: d.tracks.map((t) => (t.id === id ? fn(t) : t)) }));
  const setStyle = (patch: Partial<EdStyle>, undoable = true) =>
    track && setTrack(track.id, (t) => ({ ...t, style: { ...t.style, ...patch } }), undoable);

  const colors = useMemo(() => Object.fromEntries((doc?.tracks ?? []).map((t, i) => [t.id, trackColor(i)])), [doc?.tracks]);

  // ---------------------------------------------------------------- transport
  const spb = doc ? 60 / doc.bpm : 0.5;
  const getPos = useCallback(() => engine.current.position(), []);
  const loopSec = useCallback((l: [number, number] | null, d: Doc | null) =>
    l && d ? ([d.offset + l[0] * (60 / d.bpm), d.offset + l[1] * (60 / d.bpm)] as [number, number]) : null, []);

  const play = useCallback((from?: number) => {
    const e = engine.current;
    if (!ready) return;
    player.pause();
    e.loop = loopOn ? loopSec(loop, docRef.current) : null;
    e.metronome = metro;
    let at = from ?? e.pausedAt;
    if (e.loop && (at < e.loop[0] || at >= e.loop[1])) at = e.loop[0];
    e.play(at);
    setPlaying(true);
  }, [ready, loopOn, loop, metro, loopSec, player]);
  const stop = useCallback(() => {
    engine.current.stop();
    setPlaying(false);
    setTick((x) => x + 1);
  }, []);
  const toggle = useCallback(() => (engine.current.playing ? stop() : play()), [play, stop]);
  const seekBeat = useCallback((b: number) => {
    const d = docRef.current;
    if (!d) return;
    const sec = Math.max(0, d.offset + b * (60 / d.bpm));
    if (engine.current.playing) play(sec);
    else {
      engine.current.pausedAt = sec;
      setTick((x) => x + 1);
    }
  }, [play]);
  // loop, metronome changes while playing: carry on from here with the new setting
  useEffect(() => {
    if (engine.current.playing) play(engine.current.position());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loopOn, loop, metro]);
  // parts cut or brought back while playing: heard straight away
  const cutKey = JSON.stringify(doc?.cuts ?? []);
  useEffect(() => {
    if (engine.current.playing) play(engine.current.position());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cutKey]);

  // keyboard: space, undo, redo
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA")) return;
      const mod = e.metaKey || e.ctrlKey;
      if (e.code === "Space") {
        e.preventDefault();
        toggle();
      } else if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      } else if (mod && e.key.toLowerCase() === "y") {
        e.preventDefault();
        redo();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [toggle, undo, redo]);

  // a slow clock for the time readout
  useEffect(() => {
    if (!playing) return;
    const t = window.setInterval(() => setTick((x) => x + 1), 100);
    return () => window.clearInterval(t);
  }, [playing]);

  // ---------------------------------------------------------------- tracks
  const addTrack = (inst: EdInstrument) => {
    if (!doc) return;
    const n = doc.tracks.filter((t) => t.instrument === inst).length;
    const t: EdTrack = {
      id: newId(), name: soundName(inst, samples) + (n ? ` ${n + 1}` : ""), instrument: inst, notes: [], gain: 0.8, pan: 0,
      mute: false, solo: false, style: styleFor(inst),
    };
    edit((d) => ({ ...d, tracks: [...d.tracks, t] }));
    setSel(t.id);
    setAdding(false);
    engine.current.stopPreview();
    if (writeForMe) writeFor(t.id, inst, defaultRole(INST[inst], inst), "normal", Math.floor(Math.random() * 1e9), true);
  };

  // ---------------------------------------------------------------- "write a part for me"
  /** The beat's chords and loudness per bar, on the current grid and key (asked for once, then kept). */
  const chordsOfBeat = (d: Doc) => {
    const g = `${d.bpm}|${d.offset}|${d.beats_per_bar}|${d.key.tonic}|${d.key.mode}`;
    if (!harmony.current || harmony.current.grid !== g) {
      const bars = editorApi.harmony(eid, d.bpm, d.offset, d.beats_per_bar, d.key.tonic, d.key.mode).then((r) => r.bars);
      bars.catch(() => { if (harmony.current?.grid === g) harmony.current = null; });
      harmony.current = { grid: g, bars };
    }
    return harmony.current.bars;
  };
  /** Writes a whole-song part on a track and plays the song with it (from the hook, or from `from`). */
  const writeFor = async (tid: string, inst: string, role: PartRole, feel: Feel, seed: number, fresh = false, from?: number) => {
    const d0 = docRef.current;
    if (!d0) return;
    setWriting("Listening to the beat's chords…");
    try {
      const bars = await chordsOfBeat(d0);
      const d = docRef.current!;
      if (!d.tracks.some((t) => t.id === tid)) return;
      const info = INST[inst];
      const pieces = kitRows(inst, samples);
      const range: [number, number] = info?.range ?? [36, 88];
      const ctx = { bars, parts, key: d.key, bpm: d.bpm, beatsPerBar: d.beats_per_bar };
      const notes = makePart(role, ctx, range, seed, feel, pieces);
      const apply = (x: Doc) => ({ ...x, tracks: x.tracks.map((t) => t.id !== tid ? t : {
        ...t, notes, ...(fresh ? { gain: gainForRole(role), style: styleForRole(role, styleFor(inst)) } : { style: styleForRole(role, t.style) }),
      }) });
      if (fresh) live(apply); // the undo point is the track being added: one undo takes the whole thing away
      else edit(apply);
      const start = from ?? auditionStart(ctx);
      setAud({ tid, role, feel, seed, from: start });
      setLoopOn(false);
      if (ready) play(Math.max(0, d.offset + start * (60 / d.bpm)));
    } catch (e: any) {
      setErr(`Couldn't write a part: ${e.message || e}`);
    } finally {
      setWriting(null);
    }
  };
  /** New sounds from the server (recorded, renamed, deleted): keep the session and the player in step. */
  const gotSession = (s: EditorSession) => {
    setSess((old) => (old ? { ...old, samples: s.samples ?? [] } : s));
    engine.current.samples(s.samples ?? [], (id) => editorApi.sampleUrl(eid, id)).catch((e) => setErr(`A sound could not be loaded: ${e.message || e}`));
  };
  const removeTrack = (id: string) => {
    const t = doc?.tracks.find((x) => x.id === id);
    if (!t || (t.notes.length && !confirm(`Remove “${t.name}” and its ${t.notes.length} notes? (Undo brings it back.)`))) return;
    edit((d) => ({ ...d, tracks: d.tracks.filter((x) => x.id !== id) }));
    if (sel === id) setSel(doc!.tracks.find((x) => x.id !== id)?.id ?? null);
  };
  const dupTrack = (id: string) => {
    const t = doc?.tracks.find((x) => x.id === id);
    if (!t) return;
    const c: EdTrack = { ...t, id: newId(), name: `${t.name} copy`, notes: t.notes.map((n) => ({ ...n, id: newId() })) };
    edit((d) => {
      const i = d.tracks.findIndex((x) => x.id === id);
      const tr = [...d.tracks];
      tr.splice(i + 1, 0, c);
      return { ...d, tracks: tr };
    });
    setSel(c.id);
  };

  /** Another sound for a track. Kit to kit keeps the groove (kick stays kick); kit to melody can't carry notes over. */
  const switchSound = (t: EdTrack, inst: string) => {
    const was = isKit(t.instrument);
    const now = isKit(inst);
    let notes = t.notes;
    if (was !== now) {
      if (notes.length && !confirm("Drum hits and melody notes don't map onto each other. Switch and clear this track's notes?")) return;
      notes = [];
    } else if (was && now && inst !== t.instrument) {
      const from = kitRows(t.instrument, samples) ?? [];
      const to = kitRows(inst, samples) ?? [];
      const role = (p: number) => from.find((x) => x.p === p)?.role;
      const same = from.length === to.length && from.every((x, k) => x.p === to[k].p);
      notes = same ? notes : notes.flatMap((n) => {
        const r = role(n.p);
        const p = r ? to.find((x) => x.role === r)?.p : undefined;
        return p == null ? [] : [{ ...n, p }];
      });
      if (notes.length < t.notes.length &&
        !confirm(`${t.notes.length - notes.length} of the ${t.notes.length} hits have no matching sound in the new kit and will be dropped. Switch?`)) return;
    }
    const keepName = t.name === soundName(t.instrument, samples);
    setTrack(t.id, (x) => ({ ...x, instrument: inst, notes, name: keepName ? soundName(inst, samples) : x.name }));
  };

  // ---------------------------------------------------------------- export
  const exportMix = async () => {
    if (!doc || !sess || !engine.current.buffer) return;
    stop();
    setExp({ busy: true, progress: 0 });
    try {
      await flush();
      await engine.current.samples(samples, (id) => editorApi.sampleUrl(eid, id));
      const blob = await renderMix({ ...doc, duration: sess.duration }, engine.current.buffer,
        (p) => setExp({ busy: true, progress: p }));
      const s = await editorApi.mix(eid, blob);
      setSess((old) => (old ? { ...old, mixed: s.mixed } : s));
      setExp({ busy: false, progress: 1 });
    } catch (e: any) {
      setExp({ busy: false, progress: 0, err: e.message || String(e) });
    }
  };

  if (err && !doc) return <div className="stack"><div className="banner error">{err}</div><button className="btn" onClick={() => go("#/editor")}>Back</button></div>;
  if (!doc || !sess) return <div className="muted">Loading…</div>;

  const pos = engine.current.position();
  const posBeat = Math.max((pos - doc.offset) / spb, pos < doc.offset ? 0 : -Infinity);
  const barNo = Math.floor(posBeat / doc.beats_per_bar) + 1;
  const beatNo = Math.floor(((posBeat % doc.beats_per_bar) + doc.beats_per_bar) % doc.beats_per_bar) + 1;
  const totalBeats = Math.ceil((sess.duration - doc.offset) / spb) + doc.beats_per_bar;
  const loopBeats = loopOn ? loop : null;
  const ghosts = doc.tracks.filter((t) => t.id !== sel && !isKit(t.instrument)).flatMap((t) => t.notes);
  const kit = track ? kitRows(track.instrument, samples) : null;
  const pieces: Piece[] = track && isKit(track.instrument) && track.instrument !== "kit-custom" ? INST[track.instrument]?.pieces ?? [] : [];
  const canGroove = !!kit && groovable(pieces);
  const low = track ? INST[track.instrument]?.group === "Bass" : false;
  const outOfDate = sess.mixed && lastEdit.current > sess.mixed.at * 1000;
  const changeBpm = (b: number) => edit((d) => ({ ...d, bpm: Math.min(220, Math.max(40, Math.round(b * 100) / 100)) }));
  const setOffset = (o: number) => edit((d) => ({ ...d, offset: Math.min(60, Math.max(0, Math.round(o * 10000) / 10000)) }));
  const viewBars = Math.max(1, Math.round((view[1] - view[0]) / doc.beats_per_bar));
  const fillFrom = Math.max(0, Math.floor(view[0] / doc.beats_per_bar) * doc.beats_per_bar);

  return (
    <div className="stack editor">
      <div className="ed-head">
        <button className="btn ghost small" onClick={() => go("#/editor")}>← All edits</button>
        <input className="input ed-name" value={doc.name} onChange={(e) => live((d) => ({ ...d, name: e.target.value }))} />
        <span className={`small ${saving === "error" ? "err-text" : "muted"}`}>
          {saving === "saved" ? "Saved" : saving === "saving" ? "Saving…" : "Not saved"}
        </span>
        <span className="row tight" style={{ marginLeft: "auto" }}>
          <button className="btn small ghost" onClick={undo} disabled={!past.current.length} title="Undo (⌘Z)">Undo</button>
          <button className="btn small ghost" onClick={redo} disabled={!future.current.length} title="Redo (⇧⌘Z)">Redo</button>
        </span>
      </div>
      {err && <div className="banner error">{err}<button className="btn tiny ghost" onClick={() => setErr(null)}>×</button></div>}

      {/* transport and grid */}
      <div className="card ed-transport">
        <div className="row">
          <button className="btn primary ed-play" onClick={toggle} disabled={!ready} title="Play / stop (space)">
            {!ready ? "Loading beat…" : playing ? "■ Stop" : "▶ Play"}
          </button>
          <button className="btn small ghost" onClick={() => (playing ? play(loopOn && loop ? loopSec(loop, doc)![0] : 0) : seekBeat(-doc.offset / spb))}
            title="Back to the start">⏮</button>
          <span className="ed-clock">
            <strong>{barNo > 0 ? `${barNo}.${beatNo}` : "–"}</strong> <span className="muted">{fmtTime(pos)}</span>
          </span>
          <button className={`btn small ${loopOn ? "on-btn" : "ghost"}`} onClick={() => {
            if (!loopOn && !loop) {
              const a = Math.max(0, Math.floor(Math.max(0, posBeat) / doc.beats_per_bar) * doc.beats_per_bar);
              setLoop([a, a + 4 * doc.beats_per_bar]);
            }
            setLoopOn(!loopOn);
          }} title="Loop the chosen bars (drag along the bar numbers below to choose)">
            ⟲ Loop{loop ? ` ${loop[0] / doc.beats_per_bar + 1}–${loop[1] / doc.beats_per_bar}` : ""}
          </button>
          <button className={`btn small ${metro ? "on-btn" : "ghost"}`} onClick={() => setMetro(!metro)}>Click</button>
          <span className="ed-sep" />
          <label className="ed-field" title="Tempo in beats per minute">
            <span>Tempo</span>
            <input className="input" type="number" step={0.01} min={40} max={220} value={doc.bpm}
              onChange={(e) => changeBpm(Number(e.target.value) || doc.bpm)} />
            <button className="btn tiny ghost" onClick={() => changeBpm(doc.bpm * 2)} title="Double time">×2</button>
            <button className="btn tiny ghost" onClick={() => changeBpm(doc.bpm / 2)} title="Half time">÷2</button>
          </label>
          <label className="ed-field" title="Where bar 1 starts in the beat. Nudge it if your notes feel early or late.">
            <span>Bar 1 at</span>
            <button className="btn tiny ghost" onClick={() => setOffset(doc.offset - 0.01)}>−10ms</button>
            <span className="ed-mono">{doc.offset.toFixed(3)}s</span>
            <button className="btn tiny ghost" onClick={() => setOffset(doc.offset + 0.01)}>+10ms</button>
            <button className="btn tiny ghost" title="Move bar 1 one beat later"
              onClick={() => setOffset(doc.offset + spb > (doc.beats_per_bar * spb) ? doc.offset + spb - doc.beats_per_bar * spb : doc.offset + spb)}>beat →</button>
          </label>
          <label className="ed-field">
            <span>Key</span>
            <select className="select" value={doc.key.tonic ?? ""} onChange={(e) => {
              const v = e.target.value === "" ? null : Number(e.target.value);
              edit((d) => ({ ...d, key: { tonic: v, mode: v == null ? null : d.key.mode ?? "minor", label: v == null ? "None" : `${PITCHES[v]} ${d.key.mode ?? "minor"}` } }));
            }}>
              <option value="">Any</option>
              {PITCHES.map((n, i) => <option key={i} value={i}>{n}</option>)}
            </select>
            {doc.key.tonic != null && (
              <select className="select" value={doc.key.mode ?? "minor"} onChange={(e) => {
                const m = e.target.value as "major" | "minor";
                edit((d) => ({ ...d, key: { ...d.key, mode: m, label: `${PITCHES[d.key.tonic!]} ${m}` } }));
              }}>
                <option value="major">major</option>
                <option value="minor">minor</option>
              </select>
            )}
          </label>
          <label className="ed-field">
            <span>Beats per bar</span>
            <select className="select" value={doc.beats_per_bar}
              onChange={(e) => edit((d) => ({ ...d, beats_per_bar: Number(e.target.value) }))}>
              {[2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label className="ed-field" title="The beat's volume in the mix">
            <span>Beat</span>
            <input type="range" min={0} max={1.5} step={0.01} value={doc.beat_gain}
              onPointerDown={begin} onKeyDown={begin}
              onChange={(e) => live((d) => ({ ...d, beat_gain: Number(e.target.value) }))} />
          </label>
          {(Math.abs(doc.bpm - sess.detected.bpm) > 0.01 || Math.abs(doc.offset - sess.detected.offset) > 0.0005) && (
            <button className="btn tiny ghost" onClick={() => edit((d) => ({ ...d, bpm: sess.detected.bpm, offset: sess.detected.offset }))}>
              Reset to detected ({Math.round(sess.detected.bpm)} bpm)
            </button>
          )}
        </div>
      </div>

      {/* arrangement */}
      <div className="card ed-arrange">
        <div className="ed-lanes">
          <div className="ed-heads">
            <div className="ed-head-ruler muted small">Bars</div>
            <div className="ed-head-parts muted small" title="The beat's parts, found by listening. Click one to choose it.">Parts</div>
            <div className="ed-head-beat">
              <span>Beat</span>
              <span className="muted small">{sess.source.kind === "beat" ? "from Beat Maker" : sess.source.filename ?? ""}</span>
            </div>
            {doc.tracks.map((t) => (
              <div key={t.id} className={`ed-track-head ${t.id === sel ? "on" : ""}`} onClick={() => setSel(t.id)}>
                <span className="dot" style={{ background: colors[t.id] }} />
                <span className="ed-track-name" title={soundName(t.instrument, samples)}>{t.name}</span>
                <button className={`ms ${t.mute ? "on" : ""}`} title="Mute"
                  onClick={(e) => { e.stopPropagation(); setTrack(t.id, (x) => ({ ...x, mute: !x.mute })); }}>M</button>
                <button className={`ms solo ${t.solo ? "on" : ""}`} title="Solo"
                  onClick={(e) => { e.stopPropagation(); setTrack(t.id, (x) => ({ ...x, solo: !x.solo })); }}>S</button>
              </div>
            ))}
          </div>
          <Overview
            duration={sess.duration} bpm={doc.bpm} offset={doc.offset} beatsPerBar={doc.beats_per_bar} peaks={peaks}
            tracks={doc.tracks} colors={colors} selected={sel} view={view} loop={loopBeats}
            parts={parts} cuts={doc.cuts} sel={loop}
            playing={playing} getPos={getPos} onSeek={seekBeat}
            onLoop={(l) => { setLoop(l); setLoopOn(true); }}
            onPart={(pt) => setLoop([pt.a, pt.b])}
            onShow={(b, tid) => {
              if (tid) setSel(tid);
              roll.current?.scrollToBeat(Math.max(0, b - (view[1] - view[0]) / 3));
            }}
          />
        </div>
        <CutBar doc={doc} duration={sess.duration} sel={loop} parts={parts} totalBeats={totalBeats}
          onCuts={(cuts) => edit((d) => ({ ...d, cuts }))} onSelect={(l) => setLoop(l)} />
        <div className="row" style={{ marginTop: 10 }}>
          {!adding ? (
            <>
              <button className="btn small" onClick={() => setAdding(true)} disabled={doc.tracks.length >= 24}>+ Add instrument</button>
              <label className="row tight small" title="Pick a sound and it plays a part that follows the beat's chords and parts">
                <input type="checkbox" checked={writeForMe} onChange={(e) => setWriteForMe(e.target.checked)} /> Write a part for me
              </label>
            </>
          ) : (
            <SoundPicker eid={eid} engine={engine.current} samples={samples} onAdd={addTrack}
              onClose={() => setAdding(false)} onSession={gotSession} onError={setErr} />
          )}
          {!doc.tracks.length && !adding && <span className="muted small">{writeForMe
            ? "Pick an instrument: it gets a part that fits the song, and you hear it straight away."
            : "Add an instrument to start placing notes on the beat."}</span>}
        </div>
        {writing && <div className="banner info"><span className="spinner" /> {writing}</div>}
        {aud && !writing && (() => {
          const t = doc.tracks.find((x) => x.id === aud.tid);
          if (!t) return null;
          const roles = rolesFor(INST[t.instrument], t.instrument);
          const redo = (p: Partial<Audition>) => {
            const n = { ...aud, ...p };
            writeFor(t.id, t.instrument, n.role, n.feel, n.seed, false, playing ? Math.max(0, posBeat) : aud.from);
          };
          return (
            <div className="ed-aud">
              <div className="row">
                <span className="dot" style={{ background: colors[t.id] }} />
                <strong>{t.name}</strong>
                <span className="muted small">{ROLES.find((r) => r.v === aud.role)?.hint} (fitted to the beat's own chords and parts)</span>
              </div>
              <div className="row">
                <button className="btn small primary" onClick={() => (playing ? stop() : play(Math.max(0, doc.offset + aud.from * spb)))}>
                  {playing ? "■ Stop" : "▶ Hear it in the song"}</button>
                <button className="btn small ghost" onClick={() => play(0)}>From the start</button>
                <span className="ed-sep" />
                <div className="seg">
                  {ROLES.filter((r) => roles.includes(r.v)).map((r) => (
                    <button key={r.v} className={aud.role === r.v ? "on" : ""} title={r.hint} onClick={() => redo({ role: r.v })}>{r.label}</button>
                  ))}
                </div>
                <div className="seg">
                  {(["simple", "normal", "busy"] as Feel[]).map((f) => (
                    <button key={f} className={aud.feel === f ? "on" : ""} onClick={() => redo({ feel: f })}>
                      {f === "simple" ? "Simpler" : f === "busy" ? "Busier" : "Normal"}</button>
                  ))}
                </div>
                <button className="btn small" onClick={() => redo({ seed: Math.floor(Math.random() * 1e9) })} title="Another part, same idea">↻ Try another</button>
                <span className="ed-sep" />
                <button className="btn small ghost" onClick={() => setTrack(t.id, (x) => ({ ...x, gain: Math.max(0.05, x.gain * 0.75) }))}>Quieter</button>
                <button className="btn small ghost" onClick={() => setTrack(t.id, (x) => ({ ...x, gain: Math.min(1.5, x.gain * 1.3) }))}>Louder</button>
                <span className="ed-sep" />
                <button className="btn small primary" onClick={() => setAud(null)}>✓ Keep it</button>
                <button className="btn small ghost" onClick={() => {
                  stop();
                  edit((x) => ({ ...x, tracks: x.tracks.filter((y) => y.id !== t.id) }));
                  setSel(doc.tracks.find((y) => y.id !== t.id)?.id ?? null);
                  setAud(null);
                }}>✕ Remove</button>
              </div>
              <div className="muted small">You can still change any note below, or press Try another as often as you like.</div>
            </div>
          );
        })()}
      </div>

      {/* the selected track */}
      {track && (
        <div className="ed-work">
          <div className="card ed-panel">
            <div className="row">
              <span className="dot" style={{ background: colors[track.id] }} />
              <input className="input" style={{ flex: 1, minWidth: 0 }} value={track.name}
                onFocus={begin} onChange={(e) => setTrack(track.id, (t) => ({ ...t, name: e.target.value }), false)} />
            </div>
            <label className="ed-ctl">
              <span>Instrument</span>
              <select className="select" value={track.instrument} onChange={(e) => switchSound(track, e.target.value)}>
                {GROUPS.filter((g) => g !== "Your sounds").map((g) => (
                  <optgroup key={g} label={g}>
                    {INSTRUMENTS.filter((i) => i.group === g).map((i) => <option key={i.id} value={i.id}>{i.name}{i.kit ? " (kit)" : ""}</option>)}
                  </optgroup>
                ))}
                {(samples.length > 0 || track.instrument === "kit-custom" || track.instrument.startsWith("sample:")) && (
                  <optgroup label="Your sounds">
                    {(samples.length > 0 || track.instrument === "kit-custom") && <option value="kit-custom">Your kit (kit)</option>}
                    {samples.map((x) => <option key={x.id} value={`sample:${x.id}`}>{x.name}</option>)}
                    {track.instrument.startsWith("sample:") && !samples.some((x) => `sample:${x.id}` === track.instrument) &&
                      <option value={track.instrument}>Missing sound</option>}
                  </optgroup>
                )}
              </select>
            </label>
            <Slider label="Volume" min={0} max={1.5} step={0.01} value={track.gain} show={`${Math.round(track.gain * 100)}%`}
              begin={begin} onChange={(v) => setTrack(track.id, (t) => ({ ...t, gain: v }), false)} />
            <Slider label="Left / right" min={-1} max={1} step={0.01} value={track.pan}
              show={Math.abs(track.pan) < 0.02 ? "center" : track.pan < 0 ? `${Math.round(-track.pan * 100)}% left` : `${Math.round(track.pan * 100)}% right`}
              begin={begin} onChange={(v) => setTrack(track.id, (t) => ({ ...t, pan: v }), false)} />

            <div className="ed-sub">How it's played</div>
            <div className="seg ed-seg">
              {PLAYS.filter((p) => !kit || p.v === "written" || p.v === "repeat").map((p) => (
                <button key={p.v} className={track.style.play === p.v ? "on" : ""} title={p.hint} onClick={() => setStyle({ play: p.v })}>{p.label}</button>
              ))}
            </div>
            {(track.style.play.startsWith("arp") || track.style.play === "repeat") && (
              <label className="ed-ctl">
                <span>Speed</span>
                <div className="seg">
                  {RATES.map((r) => (
                    <button key={r.label} className={Math.abs(track.style.rate - r.v) < 1e-6 ? "on" : ""} onClick={() => setStyle({ rate: r.v })}>{r.label}</button>
                  ))}
                </div>
              </label>
            )}
            {track.style.play === "strum" && (
              <Slider label="Strum speed" min={5} max={150} step={1} value={track.style.strum_ms} show={`${track.style.strum_ms} ms`}
                begin={begin} onChange={(v) => setStyle({ strum_ms: v }, false)} />
            )}
            <Slider label="Swing" min={0} max={1} step={0.01} value={track.style.swing} show={`${Math.round(track.style.swing * 100)}%`}
              begin={begin} onChange={(v) => setStyle({ swing: v }, false)}
              extra={<div className="seg small-seg">{([8, 16] as const).map((g) => (
                <button key={g} className={track.style.swing_grid === g ? "on" : ""} onClick={() => setStyle({ swing_grid: g })}>{g}ths</button>
              ))}</div>} />
            <Slider label="Humanize" min={0} max={1} step={0.01} value={track.style.humanize}
              show={track.style.humanize ? `${Math.round(track.style.humanize * 100)}%` : "off"} hint="Tiny timing and loudness changes, like a real player"
              begin={begin} onChange={(v) => setStyle({ humanize: v }, false)} />
            <Slider label={kit ? "Pitch" : "Transpose"} min={-12} max={12} step={1} value={track.style.tune ?? 0}
              show={!track.style.tune ? "as is" : `${track.style.tune > 0 ? "+" : ""}${track.style.tune} semitone${Math.abs(track.style.tune) === 1 ? "" : "s"}`}
              hint={kit ? "Tune the whole kit up or down: a lower cup, a higher knock" : "Shift every note up or down in semitones"}
              begin={begin} onChange={(v) => setStyle({ tune: v }, false)} />
            {!kit && (
              <>
                <Slider label="Note length" min={0.2} max={2} step={0.05} value={track.style.length}
                  show={track.style.length < 0.6 ? "short (staccato)" : track.style.length > 1.3 ? "long (legato)" : `${Math.round(track.style.length * 100)}%`}
                  begin={begin} onChange={(v) => setStyle({ length: v }, false)} />
                <Slider label="Soft start" min={0} max={1} step={0.01} value={track.style.attack}
                  show={track.style.attack ? `${Math.round(track.style.attack * 100)}%` : "off"} hint="Fade notes in instead of hitting them"
                  begin={begin} onChange={(v) => setStyle({ attack: v }, false)} />
                <label className="ed-ctl">
                  <span>Octave</span>
                  <div className="seg">
                    {[-2, -1, 0, 1, 2].map((o) => (
                      <button key={o} className={track.style.octave === o ? "on" : ""} onClick={() => setStyle({ octave: o })}>{o > 0 ? `+${o}` : o}</button>
                    ))}
                  </div>
                </label>
              </>
            )}
            <Slider label="Tone" min={0} max={1} step={0.01} value={track.style.tone}
              show={track.style.tone < 0.4 ? "darker" : track.style.tone > 0.6 ? "brighter" : "normal"}
              begin={begin} onChange={(v) => setStyle({ tone: v }, false)} />
            <Slider label="Reverb" min={0} max={1} step={0.01} value={track.style.reverb} show={`${Math.round(track.style.reverb * 100)}%`}
              begin={begin} onChange={(v) => setStyle({ reverb: v }, false)} />
            <Slider label="Echo" min={0} max={1} step={0.01} value={track.style.echo} show={`${Math.round(track.style.echo * 100)}%`}
              begin={begin} onChange={(v) => setStyle({ echo: v }, false)} />
            <div className="row" style={{ marginTop: 6 }}>
              <button className="btn small ghost" onClick={() => dupTrack(track.id)}>Duplicate track</button>
              <button className="btn small ghost danger" onClick={() => removeTrack(track.id)}>Remove</button>
            </div>
          </div>

          <div className="card ed-rollcard">
            <div className="row ed-tools">
              <label className="ed-field">
                <span>Snap</span>
                <select className="select" value={snap} onChange={(e) => setSnap(Number(e.target.value))}>
                  {SNAPS.map((s) => <option key={s.label} value={s.v}>{s.label}</option>)}
                </select>
              </label>
              <span className="row tight">
                <button className="btn tiny ghost" onClick={() => setZoom((z) => Math.max(8, z / 1.4))} title="Zoom out (⌘ + scroll)">−</button>
                <span className="muted small">Zoom</span>
                <button className="btn tiny ghost" onClick={() => setZoom((z) => Math.min(320, z * 1.4))} title="Zoom in">+</button>
              </span>
              {!kit && (
                <>
                  <div className="seg">
                    {CHORDS.map((c) => (
                      <button key={c.v} className={chord === c.v ? "on" : ""} onClick={() => setChord(c.v)}
                        title={c.v === "triad" || c.v === "seventh" ? "Built from the key's notes" : undefined}>{c.label}</button>
                    ))}
                  </div>
                  <label className="row tight small" title="Notes you place or move land on the key's notes">
                    <input type="checkbox" checked={inKey && doc.key.tonic != null} disabled={doc.key.tonic == null}
                      onChange={(e) => setInKey(e.target.checked)} /> Keep in key
                  </label>
                </>
              )}
              <span style={{ marginLeft: "auto" }} />
              <button className="btn tiny" title="A whole-song part that follows the beat's chords and parts; you hear it straight away"
                onClick={() => {
                  if (track.notes.length && !confirm(`Replace this track's ${track.notes.length} notes with a part written for the whole song? (Undo brings them back.)`)) return;
                  writeFor(track.id, track.instrument, defaultRole(INST[track.instrument], track.instrument), "normal", Math.floor(Math.random() * 1e9));
                }}>✨ Write a part for me</button>
              {(!kit || canGroove) && <Fill drums={!!kit} bars={viewBars} onFill={(notes, replace) => setTrack(track.id, (t) => {
                const a = fillFrom;
                const b = fillFrom + viewBars * doc.beats_per_bar;
                const kept = replace ? t.notes.filter((n) => n.t < a || n.t >= b) : t.notes;
                return { ...t, notes: [...kept, ...notes] };
              })} make={(id, seventh) => kit
                ? drumPattern(id, fillFrom, viewBars, doc.beats_per_bar, roleMap(pieces))
                : progression(id, doc.key, fillFrom, viewBars, doc.beats_per_bar, seventh, low ? 40 : 60).filter((n, _, all) =>
                  low ? n.p === Math.min(...all.filter((m) => m.t === n.t).map((m) => m.p)) : true)} />}
              {track.notes.length > 0 && (
                <button className="btn tiny ghost danger" onClick={() => {
                  if (confirm(`Clear all ${track.notes.length} notes on ${track.name}?`)) setTrack(track.id, (t) => ({ ...t, notes: [] }));
                }}>Clear</button>
              )}
            </div>
            <PianoRoll
              ref={roll}
              track={track} kit={kit} color={colors[track.id]} ghosts={ghosts} bpm={doc.bpm} offset={doc.offset}
              beatsPerBar={doc.beats_per_bar} totalBeats={totalBeats} duration={sess.duration} peaks={peaks}
              keyInfo={doc.key} snap={snap} zoom={zoom} inKey={inKey && doc.key.tonic != null} chord={chord}
              playing={playing} getPos={getPos} loop={loopBeats} cuts={doc.cuts}
              onBegin={begin}
              onNotes={(notes: EdNote[]) => setTrack(track.id, (t) => ({ ...t, notes }), false)}
              onAudition={(pp, v) => engine.current.audition(track, pp, v ?? 0.8, Math.max(0.5, snap))}
              onSeek={seekBeat}
              onView={(a, b) => setView([a, b])}
              onZoom={setZoom}
            />
            <div className="muted small ed-hint">
              {kit && !kit.length
                ? "Your kit has no sounds yet: record or upload some under + Add instrument → Your sounds."
                : kit
                ? "Click a square to add a hit, click it again to remove it. Drag to move. The bottom strip sets how hard each hit is."
                : "Click to add a note · drag to move · drag its end to stretch · double-click or right-click to delete · drag on empty space to select several"}
              {" "}· ⌘D duplicates the selection · ⌘C / ⌘V copy and paste at the playhead · arrows move · space plays
            </div>
          </div>
        </div>
      )}

      {/* export */}
      <div className="card stack ed-export">
        <div className="row">
          <div>
            <h3 style={{ margin: 0 }}>Export</h3>
            <div className="muted small">The beat with every track mixed in, exactly as you hear it{doc.cuts.length ? ", without the parts you cut out" : ""}.</div>
          </div>
          <button className="btn primary" style={{ marginLeft: "auto" }} disabled={exp.busy || !ready} onClick={exportMix}>
            {exp.busy ? `Rendering… ${Math.round(exp.progress * 100)}%` : sess.mixed ? "Export again" : "Export song"}
          </button>
        </div>
        {exp.err && <div className="banner error">{exp.err}</div>}
        {sess.mixed && (
          <div className="row">
            <button className="btn small" onClick={() => player.toggle(editorApi.fileUrl(eid, "mix.mp3", sess.mixed!.at))}>
              {player.isCurrent(editorApi.fileUrl(eid, "mix.mp3", sess.mixed.at)) && player.playing ? "Pause" : "▶ Listen to the export"}
            </button>
            <a className="btn small" href={editorApi.downloadUrl(eid, "mp3")}>Download MP3</a>
            <a className="btn small" href={editorApi.downloadUrl(eid, "wav")}>WAV</a>
            <a className="btn small" href={editorApi.downloadUrl(eid, "flac")}>FLAC</a>
            <span className="muted small">{fmtTime(sess.mixed.duration)}{sess.mixed.note ? ` · ${sess.mixed.note}` : ""}</span>
            {outOfDate && <span className="small warn-text">You've changed things since this export.</span>}
          </div>
        )}
      </div>
    </div>
  );
}

function Slider(p: {
  label: string; min: number; max: number; step: number; value: number; show?: string; hint?: string;
  begin: () => void; onChange: (v: number) => void; extra?: React.ReactNode;
}) {
  return (
    <label className="ed-ctl" title={p.hint}>
      <span className="ed-ctl-top"><span>{p.label}</span><span className="muted small">{p.show}</span></span>
      <span className="row tight" style={{ flexWrap: "nowrap" }}>
        <input type="range" min={p.min} max={p.max} step={p.step} value={p.value}
          onPointerDown={p.begin} onKeyDown={p.begin} onChange={(e) => p.onChange(Number(e.target.value))} />
        {p.extra}
      </span>
    </label>
  );
}

/** Starting points: a drum groove or chords in key, over the bars in view. */
function Fill({ drums, bars, make, onFill }: {
  drums: boolean; bars: number; make: (id: string, seventh: boolean) => EdNote[]; onFill: (n: EdNote[], replace: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const [seventh, setSeventh] = useState(false);
  const list = drums ? DRUM_PATTERNS : PROGRESSIONS;
  if (!open) return <button className="btn tiny" onClick={() => setOpen(true)}>{drums ? "Add a groove…" : "Add chords…"}</button>;
  return (
    <span className="ed-fill">
      <span className="muted small">{bars} bar{bars === 1 ? "" : "s"} in view:</span>
      {list.map((x) => (
        <button key={x.id} className="chip" onClick={() => { onFill(make(x.id, seventh), true); setOpen(false); }}>{x.name}</button>
      ))}
      {!drums && (
        <label className="row tight small"><input type="checkbox" checked={seventh} onChange={(e) => setSeventh(e.target.checked)} /> 7ths</label>
      )}
      <button className="btn tiny ghost" onClick={() => setOpen(false)}>×</button>
    </span>
  );
}

/** Keep or remove parts of the beat: acts on the chosen bars (a part clicked in the strip, or bars dragged
 *  along the ruler). Cut parts are skipped when playing and left out of the export. */
function CutBar({ doc, duration, sel, parts, totalBeats, onCuts, onSelect }: {
  doc: Doc; duration: number; sel: [number, number] | null; parts: EdPart[] | null; totalBeats: number;
  onCuts: (c: Range[]) => void; onSelect: (l: [number, number] | null) => void;
}) {
  const bpb = doc.beats_per_bar;
  const spb = 60 / doc.bpm;
  const first = Math.min(0, -Math.ceil(doc.offset / spb / bpb) * bpb);
  const last = Math.ceil(totalBeats / bpb) * bpb;
  const end = Math.ceil(((duration - doc.offset) / spb) / bpb) * bpb; // the last bar's end
  const bars = ([a, b]: Range) => {
    const x = Math.floor(a / bpb) + 1;
    const y = Math.ceil(b / bpb);
    if (a <= Math.max(first, 0) + 1e-6 && x <= 1 && b >= end - 1e-6) return "the whole song";
    if (a <= first + 1e-6 && first < 0 && x <= 1) return y <= 0 ? "the lead-in" : `the start to bar ${y}`;
    if (b >= end - 1e-6) return x >= Math.ceil(end / bpb) ? `bar ${x} (the end)` : `bar ${x} to the end`;
    return x === y ? `bar ${x}` : `bars ${x}–${y}`;
  };
  const gone = cutSeconds({ ...doc, duration }).reduce((m, [a, b]) => m + b - a, 0);
  const part = sel && parts?.find((p) => Math.abs(p.a - sel[0]) < 1e-6 && Math.abs(p.b - sel[1]) < 1e-6);
  const name = sel ? `${part ? `${part.label === "Intro" || part.label === "Outro" ? "The " + part.label.toLowerCase() : "Part " + part.label} (${bars(sel)})` : bars(sel)}` : "";
  const lastPart = (!!sel && !covers(doc.cuts, sel) && mergeRanges([...doc.cuts, sel]).some(([a, b]) => a <= first + 1e-6 && b >= last - 1e-6));
  return (
    <div className="ed-cutbar">
      <div className="row">
        <strong>Song parts</strong>
        {sel ? (
          <>
            <span className="ed-cut-sel">{part && <span className="dot" style={{ background: partColor(part.label) }} />}{name}</span>
            {!covers(doc.cuts, sel) && (
              <button className="btn small danger" disabled={lastPart} title={lastPart ? "That would leave nothing of the song" : "Leave these bars out of the song"}
                onClick={() => onCuts(mergeRanges([...doc.cuts, sel]))}>✂ Remove</button>
            )}
            {overlaps(doc.cuts, sel) && (
              <button className="btn small" onClick={() => onCuts(subtractRange(doc.cuts, sel))}>↺ Bring back</button>
            )}
            <button className="btn small ghost" title="Remove everything before and after these bars"
              onClick={() => onCuts(mergeRanges([[first, sel[0]], [sel[1], last]]))}>Keep only these</button>
            <button className="btn tiny ghost" onClick={() => onSelect(null)} title="Clear the choice">×</button>
          </>
        ) : (
          <span className="muted small">Click a part in the coloured strip, or drag along the bar numbers, to choose bars to keep or remove.</span>
        )}
        <span className="muted small" style={{ marginLeft: "auto" }}>
          Song length {gone > 0.05 ? <><s>{fmtTime(duration)}</s> → <b>{fmtTime(duration - gone)}</b></> : fmtTime(duration)}
        </span>
      </div>
      {doc.cuts.length > 0 && (
        <div className="row tight ed-cuts">
          <span className="muted small">Removed:</span>
          {doc.cuts.map((c) => (
            <span key={`${c[0]}-${c[1]}`} className="chip ed-cut-chip">
              <button className="link" onClick={() => onSelect([Math.max(first, c[0]), Math.min(last, c[1])])} title="Choose these bars">
                {bars([Math.max(first, c[0]), Math.min(last, c[1])])}
              </button>
              <button className="link" title="Bring back" onClick={() => onCuts(subtractRange(doc.cuts, c))}>↺</button>
            </span>
          ))}
          <button className="btn tiny ghost" onClick={() => onCuts([])}>Bring everything back</button>
        </div>
      )}
    </div>
  );
}
