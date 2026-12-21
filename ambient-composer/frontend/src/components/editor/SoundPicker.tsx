/** Choosing a sound: every instrument and kit by group, a search, a ▶ to hear each one first, and your own recorded sounds. */
import { useEffect, useMemo, useRef, useState } from "react";
import { editorApi } from "../../api";
import type { Engine } from "../../editor/engine";
import { GROUPS, INSTRUMENTS, type InstrumentInfo, type Piece } from "../../editor/synth";
import type { EdSample, EditorSession } from "../../types";

const PITCHES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
export const noteName = (m: number) => `${PITCHES[((m % 12) + 12) % 12]}${Math.floor(m / 12) - 1}`;

/** The name a track's sound goes by (built-in, one of your sounds, or your kit). */
export function soundName(inst: string, samples: EdSample[]): string {
  if (inst === "kit-custom") return "Your kit";
  if (inst.startsWith("sample:")) return samples.find((s) => `sample:${s.id}` === inst)?.name ?? "Missing sound";
  return INSTRUMENTS.find((i) => i.id === inst)?.name ?? inst;
}

/** A comfortable C to play an instrument's demo phrase from. */
function demoRoot(i: InstrumentInfo): number {
  const [lo, hi] = i.range;
  let r = Math.round(((lo + hi) / 2 - 6) / 12) * 12;
  while (r + 12 > hi && r - 12 >= lo) r -= 12;
  while (r < lo) r += 12;
  return r;
}

const ORDER = ["kick", "hat", "snare", "clap", "open", "perc"];
/** A kit's demo: the groove parts first (kick, hat, snare…), then the rest. */
function demoPieces(ps: Piece[]): number[] {
  const rank = (x: Piece) => (x.role ? ORDER.indexOf(x.role) : 9);
  return [...ps].sort((a, b) => rank(a) - rank(b)).map((x) => x.p);
}

export function preview(engine: Engine, inst: string, samples: EdSample[]) {
  if (inst === "kit-custom") return engine.preview(inst, { pieces: [...samples].sort((a, b) => a.n - b.n).map((s) => s.n) });
  if (inst.startsWith("sample:")) {
    const s = samples.find((x) => `sample:${x.id}` === inst);
    return s && engine.preview(inst, s.pitched ? { root: s.root } : { pieces: [s.root], dur: s.duration });
  }
  const i = INSTRUMENTS.find((x) => x.id === inst);
  if (!i) return;
  if (i.kit) return engine.preview(inst, { pieces: demoPieces(i.pieces ?? []), gap: i.group === "FX" ? 0.7 : 0.3 });
  engine.preview(inst, { root: demoRoot(i) });
}

export function SoundPicker({ eid, engine, samples, onAdd, onClose, onSession, onError }: {
  eid: string; engine: Engine; samples: EdSample[];
  onAdd: (inst: string) => void; onClose: () => void;
  onSession: (s: EditorSession) => void; onError: (m: string) => void;
}) {
  const [group, setGroup] = useState<string>("Found sounds");
  const [q, setQ] = useState("");
  const [playingId, setPlayingId] = useState<string | null>(null);
  useEffect(() => () => engine.stopPreview(), [engine]);

  const list = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return INSTRUMENTS.filter((i) => i.group === group);
    const text = (i: InstrumentInfo) => [i.name, i.group, i.hint, ...(i.pieces ?? []).map((p) => p.name)].join(" ").toLowerCase();
    return INSTRUMENTS.filter((i) => words.every((w) => text(i).includes(w)));
  }, [q, group]);
  // a search that matches a kit's piece names says which ones
  const matched = (i: InstrumentInfo) => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length || !i.pieces) return null;
    const hits = i.pieces.filter((p) => words.some((w) => p.name.toLowerCase().includes(w))).map((p) => p.name);
    return hits.length && hits.length < i.pieces.length ? hits.slice(0, 4).join(", ") : null;
  };
  const hear = (id: string) => {
    preview(engine, id, samples);
    setPlayingId(id);
    window.setTimeout(() => setPlayingId((x) => (x === id ? null : x)), 1600);
  };
  const count = (g: string) => (g === "Your sounds" ? samples.length : INSTRUMENTS.filter((i) => i.group === g).length);

  return (
    <div className="ed-picker">
      <div className="row">
        <input className="input" style={{ flex: 1, minWidth: 160 }} placeholder="Search sounds: cup, glass, conga, choir, riser…"
          value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
        <button className="btn tiny ghost" onClick={onClose}>Close</button>
      </div>
      {!q && (
        <div className="chips ed-groups">
          {GROUPS.map((g) => (
            <button key={g} className={`chip ${group === g ? "on" : ""}`} onClick={() => setGroup(g)}>
              {g} <span className="muted">{count(g)}</span>
            </button>
          ))}
        </div>
      )}
      {!q && group === "Your sounds" ? (
        <YourSounds eid={eid} samples={samples} onAdd={onAdd} onSession={onSession} onError={onError} hear={hear} playingId={playingId} />
      ) : (
        <div className="ed-sounds">
          {list.map((i) => (
            <div key={i.id} className="ed-sound" onClick={() => onAdd(i.id)} title="Add as a new track">
              <button className={`ed-hear ${playingId === i.id ? "on" : ""}`} title="Hear it"
                onClick={(e) => { e.stopPropagation(); hear(i.id); }}>▶</button>
              <div className="ed-sound-text">
                <div className="ed-sound-name">{i.name}{i.kit && <span className="muted small"> · kit of {i.pieces?.length}</span>}</div>
                <div className="muted small">{matched(i) ?? i.hint}{q ? ` · ${i.group}` : ""}</div>
              </div>
              <span className="ed-add">Add</span>
            </div>
          ))}
          {!list.length && <div className="muted small">Nothing matches “{q}”. Try another word, or record the sound yourself under Your sounds.</div>}
        </div>
      )}
    </div>
  );
}

const MAX_REC = 12;

function YourSounds({ eid, samples, onAdd, onSession, onError, hear, playingId }: {
  eid: string; samples: EdSample[]; onAdd: (inst: string) => void;
  onSession: (s: EditorSession) => void; onError: (m: string) => void; hear: (id: string) => void; playingId: string | null;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [rec, setRec] = useState<{ start: number } | null>(null);
  const [, setTick] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!rec) return;
    const t = window.setInterval(() => {
      setTick((x) => x + 1);
      if (Date.now() - rec.start > MAX_REC * 1000) recorder.current?.stop();
    }, 200);
    return () => window.clearInterval(t);
  }, [rec]);
  useEffect(() => () => recorder.current?.stop(), []);

  const send = async (blob: Blob, name: string) => {
    setBusy(`Cleaning up ${name}…`);
    try {
      onSession(await editorApi.addSample(eid, blob, name));
    } catch (e: any) {
      onError(e.message || String(e));
    } finally {
      setBusy(null);
    }
  };
  const record = async () => {
    if (recorder.current) return recorder.current.stop();
    let stream: MediaStream;
    try {
      // no voice processing: it would gate and squash short taps and knocks
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    } catch {
      return onError("The microphone isn't available. Allow it for this page in the browser (the icon in the address bar), then try again.");
    }
    const mr = new MediaRecorder(stream);
    const chunks: Blob[] = [];
    mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    mr.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      recorder.current = null;
      setRec(null);
      const n = samples.filter((s) => s.name.startsWith("Recording")).length + 1;
      const type = mr.mimeType || "audio/webm";
      send(new Blob(chunks, { type }), `Recording ${n}.${type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm"}`);
    };
    recorder.current = mr;
    mr.start();
    setRec({ start: Date.now() });
  };
  const change = async (s: EdSample, patch: { name?: string; root?: number }) => {
    try {
      onSession(await editorApi.patch(eid, { samples: [{ id: s.id, ...patch }] }));
    } catch (e: any) {
      onError(e.message || String(e));
    }
  };
  const remove = async (s: EdSample) => {
    if (!confirm(`Delete “${s.name}”? Tracks that use it go quiet.`)) return;
    try {
      onSession(await editorApi.removeSample(eid, s.id));
    } catch (e: any) {
      onError(e.message || String(e));
    }
  };

  const secs = rec ? (Date.now() - rec.start) / 1000 : 0;
  return (
    <div className="stack ed-yours">
      <div className="muted small">
        Tap a cup, knock on the table, snap, hum a note: record it (or upload a file) and it becomes an instrument.
        Silence is trimmed and the level evened out; a sound with a clear note is tuned so it plays in key.
      </div>
      <div className="row">
        <button className={`btn small ${rec ? "danger" : "primary"}`} onClick={record} disabled={!!busy}>
          {rec ? `■ Stop (${secs.toFixed(1)} s)` : "● Record a sound"}
        </button>
        <button className="btn small" onClick={() => file.current?.click()} disabled={!!busy || !!rec}>Upload sound files</button>
        <input ref={file} type="file" accept="audio/*,video/*" multiple hidden onChange={async (e) => {
          const fs = [...(e.target.files ?? [])];
          e.target.value = "";
          for (const f of fs) await send(f, f.name);
        }} />
        {busy && <span className="muted small">{busy}</span>}
        {rec && <span className="muted small">Up to {MAX_REC} s. Leave a moment of quiet before and after.</span>}
      </div>
      {samples.length > 0 && (
        <>
          <div className="ed-sounds">
            {samples.map((s) => (
              <div key={s.id} className="ed-sound ed-mine">
                <button className={`ed-hear ${playingId === `sample:${s.id}` ? "on" : ""}`} title="Hear it" onClick={() => hear(`sample:${s.id}`)}>▶</button>
                <div className="ed-sound-text">
                  <input className="input small" defaultValue={s.name} key={s.name}
                    onBlur={(e) => e.target.value.trim() && e.target.value.trim() !== s.name && change(s, { name: e.target.value.trim() })} />
                  <div className="row tight small">
                    <span className="muted">{s.duration.toFixed(2)} s · {s.pitched ? "its note:" : "no clear note; plays as"}</span>
                    <select className="select small" value={s.root} onChange={(e) => change(s, { root: Number(e.target.value) })}
                      title="The note it sounds at when played on that key">
                      {Array.from({ length: 85 }, (_, k) => k + 24).map((m) => <option key={m} value={m}>{noteName(m)}</option>)}
                    </select>
                  </div>
                </div>
                <div className="stack tight">
                  <button className="btn tiny" onClick={() => onAdd(`sample:${s.id}`)} title="Play it at any pitch, like an instrument">Add as instrument</button>
                  <button className="btn tiny ghost danger" onClick={() => remove(s)}>Delete</button>
                </div>
              </div>
            ))}
          </div>
          <div className="row">
            <button className="btn small" onClick={() => onAdd("kit-custom")}>Add “Your kit”</button>
            <span className="muted small">All your sounds as drum pads, one per row, at their own pitch.</span>
            <button className="btn tiny ghost" onClick={() => hear("kit-custom")}>▶ Hear the kit</button>
          </div>
        </>
      )}
    </div>
  );
}
