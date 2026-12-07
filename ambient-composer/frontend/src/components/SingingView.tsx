import { useCallback, useEffect, useRef, useState } from "react";
import { albumApi, singApi } from "../api";
import { usePlayer } from "../player";
import type { AlbumSource, SingListItem, SingSession, SingSettings, SingSlot, SingTrimOptions } from "../types";
import { fmtTime } from "../util";
import { JobBar } from "./JobBar";
import { Recorder } from "./Recorder";
import { Waveform } from "./Waveform";

const SLOTS: { slot: SingSlot; label: string; help: string }[] = [
  { slot: "inst", label: "Instrumental", help: "The beat to sing on. Upload it, or pick one you made in Beat Maker." },
  { slot: "lead", label: "Lead vocal", help: "Your main take. Audio or video, any format." },
  { slot: "bv1", label: "Background vocal 1", help: "Optional: a harmony, double or ad-libs. Placed a little left." },
  { slot: "bv2", label: "Background vocal 2", help: "Optional. Placed a little right." },
  { slot: "bv3", label: "Background vocal 3", help: "Optional. Spread wide behind the lead." },
];
const NAME: Record<SingSlot, string> = Object.fromEntries(SLOTS.map((s) => [s.slot, s.label])) as Record<SingSlot, string>;

function fmtOffset(s: number) {
  const sign = s < 0 ? "−" : "";
  const a = Math.abs(s);
  return `${sign}${Math.floor(a / 60)}:${(a % 60).toFixed(2).padStart(5, "0")}`;
}

/** #/singing: your songs. */
export function SingingList({ go }: { go: (h: string) => void }) {
  const [list, setList] = useState<SingListItem[] | null>(null);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => singApi.list().then((r) => setList(r.sessions)).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const create = async () => {
    try { go(`#/singing/${(await singApi.create(name || "New song")).id}`); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Singing Studio</h2>
          <p className="muted">
            Add a beat and your singing (plus up to three background vocals). The studio puts the vocals in time, tunes them
            to the beat's key, cuts what's too far off, and mixes the finished song.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← Home</button>
      </header>
      <div className="card create">
        <input className="input" placeholder="Song name" value={name} aria-label="Song name"
          onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
        <button className="btn primary" onClick={create}>New song</button>
      </div>
      {err && <div className="banner error">{err}</div>}
      {list === null ? <p className="muted">Loading…</p> : list.length === 0 ? <p className="muted">No songs yet.</p> : (
        <div className="project-grid">
          {list.map((s) => (
            <div key={s.id} className="card project-card">
              <button className="project-open" onClick={() => go(`#/singing/${s.id}`)}>
                <span className="project-name">{s.name}</span>
                <span className="muted small">
                  {s.inputs.filter((x) => x !== "inst").length} vocal{s.inputs.filter((x) => x !== "inst").length === 1 ? "" : "s"}
                  {s.inputs.includes("inst") ? " · beat added" : " · no beat yet"}{s.done ? " · mixed" : ""}
                </span>
              </button>
              <button className="btn ghost small danger" onClick={async () => {
                if (!confirm(`Delete “${s.name}” and its recordings?`)) return;
                try { await singApi.remove(s.id); load(); } catch (e: any) { setErr(e.message); }
              }}>Delete</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** #/singing/<id>: recordings, settings, the mixed song. */
export function SingingEditor({ sid, go }: { sid: string; go: (h: string) => void }) {
  const [s, setS] = useState<SingSession | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busySlot, setBusySlot] = useState<SingSlot | null>(null);
  const load = useCallback(() => singApi.get(sid).then(setS).catch((e) => setErr(e.message)), [sid]);
  useEffect(() => { load(); }, [load]);
  const running = s?.job && (s.job.status === "running" || s.job.status === "queued");
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(load, 1500);
    return () => window.clearInterval(t);
  }, [running, load]);

  const act = async (fn: () => Promise<SingSession>) => {
    setErr(null);
    try { setS(await fn()); } catch (e: any) { setErr(e.message); }
  };
  if (!s) return err ? <div className="banner error">{err}</div> : <p className="muted">Loading…</p>;
  const ready = !!s.inputs.inst && !!s.inputs.lead;
  const upload = async (slot: SingSlot, f: File, recordedOffset?: number) => {
    setBusySlot(slot);
    await act(() => singApi.upload(sid, slot, f, recordedOffset));
    setBusySlot(null);
  };

  return (
    <div className="stack sing">
      <header className="step-header">
        <div>
          <input className="input title-input" defaultValue={s.name} aria-label="Song name"
            onBlur={(e) => e.target.value !== s.name && act(() => singApi.patch(sid, { name: e.target.value }))} />
          <p className="muted">
            Recorded with headphones, or with the beat playing out loud? Both work. If the beat can be heard in your recording,
            it's used to line the vocal up exactly and then taken out.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/singing")}>← Songs</button>
      </header>

      <section className="card stack">
        <h3>Recordings</h3>
        {SLOTS.map(({ slot, label, help }) => (
          <SlotRow key={slot} s={s} slot={slot} label={label} help={help} busy={busySlot === slot || !!running}
            onFile={(f) => upload(slot, f)}
            onRecorded={async (f, off) => {
              setBusySlot(slot);
              try { setS(await singApi.upload(sid, slot, f, off)); } finally { setBusySlot(null); }
            }}
            onRemove={() => act(() => singApi.removeInput(sid, slot))}
            onBeat={(bid, vid) => { setBusySlot("inst"); act(() => singApi.fromBeat(sid, bid, vid)).finally(() => setBusySlot(null)); }}
            onBpm={(bpm) => act(() => singApi.patch(sid, { bpm }))}
            onTrim={(len) => { setBusySlot("inst"); return act(() => singApi.trim(sid, len)).finally(() => setBusySlot(null)); }} />
        ))}
      </section>

      <Settings s={s} onChange={(p) => act(() => singApi.patch(sid, { settings: p }))} />

      <div className="row">
        <span className="muted small grow">
          {!s.inputs.inst ? "Add the instrumental first." : !s.inputs.lead ? "Add your lead vocal." :
            s.stale ? "You changed something since the last mix." : s.result ? "" : "Takes about a minute per vocal (longer if the beat has to be taken out of a recording)."}
        </span>
        <button className="btn primary" disabled={!ready || !!running} onClick={() => act(() => singApi.make(sid))}>
          {running ? "Working…" : s.result ? "Make the song again" : "Make the song"}
        </button>
      </div>
      {s.job && <JobBar job={s.job} />}
      {err && <div className="banner error">{err}</div>}
      {s.stale && s.result && !running && (
        <div className="banner info">The song below is from before your last change. Press <b>Make the song again</b> to update it.</div>
      )}
      {s.result && <Result s={s} act={act} />}
    </div>
  );
}

function SlotRow({ s, slot, label, help, busy, onFile, onRecorded, onRemove, onBeat, onBpm, onTrim }: {
  s: SingSession; slot: SingSlot; label: string; help: string; busy: boolean;
  onFile: (f: File) => void; onRecorded: (f: File, offset: number) => Promise<void>; onRemove: () => void; onBeat: (bid: string, vid: string) => void; onBpm: (b: number | null) => void;
  onTrim: (len: number | null) => Promise<unknown>;
}) {
  const [trimOpen, setTrimOpen] = useState(false);
  const inp = s.inputs[slot];
  const file = useRef<HTMLInputElement>(null);
  const [picker, setPicker] = useState(false);
  const [rec, setRec] = useState(false);
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const player = usePlayer();
  useEffect(() => {
    setPeaks(null);
    if (inp) fetch(singApi.inputUrl(s.id, slot, "json", inp.token)).then((r) => r.json()).then(setPeaks).catch(() => undefined);
  }, [s.id, slot, inp?.token]);
  const src = inp ? singApi.inputUrl(s.id, slot, "mp3", inp.token) : "";
  const cur = !!inp && player.isCurrent(src);
  const optional = slot.startsWith("bv");
  return (
    <div className={"sing-slot" + (inp ? " filled" : "")}>
      <div className="sing-slot-head">
        <div className="grow">
          <b>{label}</b>{optional && <span className="muted small"> · optional</span>}
          <div className="muted small">{inp ? `${inp.name} · ${fmtTime(inp.duration)}${inp.trim ? ` · trimmed from ${fmtTime(inp.trim.full)}` : ""}${inp.from_video ? " · from a video" : ""}` : slot === "inst" ? help : `${help} Upload a file or record it here.`}</div>
          {inp && inp.clipped > 100 && <div className="warn-text small">This recording clips (too loud when recorded) in places; that can't be fully fixed.</div>}
        </div>
        <input ref={file} type="file" accept="audio/*,video/*" hidden onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }} />
        {inp && (
          <button className={"play-btn" + (cur && player.playing ? " playing" : "")} aria-label={`Play ${label}`}
            onClick={() => player.toggle(src)}>{cur && player.playing ? "❚❚" : "▶"}</button>
        )}
        <button className="btn small" disabled={busy} onClick={() => file.current?.click()}>
          {busy ? "Working…" : inp ? "Replace" : "Upload"}
        </button>
        {slot === "inst" && <button className="btn small ghost" disabled={busy} onClick={() => setPicker(!picker)}>From Beat Maker</button>}
        {slot === "inst" && inp && (
          <button className="btn small ghost" disabled={busy} aria-expanded={trimOpen} onClick={() => setTrimOpen(!trimOpen)}>
            ✂ Trim
          </button>
        )}
        {slot !== "inst" && (
          <button className="btn small ghost" disabled={busy || !s.inputs.inst || rec}
            title={s.inputs.inst ? "Sing along to the instrumental and record here" : "Add the instrumental first"}
            onClick={() => setRec(true)}><span className="rec-dot small" /> Record</button>
        )}
        {inp && <button className="icon-btn danger" disabled={busy} aria-label={`Remove ${label}`} onClick={onRemove}>✕</button>}
      </div>
      {inp && (
        <Waveform peaks={peaks} duration={inp.duration} height={36} progress={cur ? player.time : 0}
          onSeek={(t) => player.play(src, t)} />
      )}
      {slot === "inst" && inp && s.instrumental && (
        <TempoRow tempo={inp.bpm ?? s.instrumental.tempo} keyLabel={s.instrumental.key} set={!!inp.bpm} onBpm={onBpm} />
      )}
      {rec && s.inputs.inst && (
        <Recorder label={label} instUrl={singApi.inputUrl(s.id, "inst", "mp3", s.inputs.inst.token)}
          instDuration={s.inputs.inst.duration}
          othersUrl={s.result && !s.stale && slot !== "lead" ? singApi.outUrl(s.id, "vocals.mp3", s.result.made) : undefined}
          othersLabel="the vocals from the last mix"
          onUse={onRecorded} onClose={() => setRec(false)} />
      )}
      {slot === "inst" && inp && trimOpen && <TrimPanel s={s} busy={busy} onTrim={onTrim} />}
      {picker && <BeatPicker onPick={(bid, vid) => { setPicker(false); onBeat(bid, vid); }} />}
    </div>
  );
}

const KIND_TEXT: Record<string, string> = { full: "whole beat", edit: "a section taken out", fade: "early ending", asis: "as it is" };

/** Trim the instrumental to 2:40-7:00 before the vocals go on: cut on the bar line, ends ringing out. */
function TrimPanel({ s, busy, onTrim }: { s: SingSession; busy: boolean; onTrim: (len: number | null) => Promise<unknown> }) {
  const inst = s.inputs.inst!;
  const [opts, setOpts] = useState<SingTrimOptions | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pick, setPick] = useState<number | null>(null);
  const hasVocals = (["lead", "bv1", "bv2", "bv3"] as SingSlot[]).some((k) => s.inputs[k]);
  useEffect(() => {
    setOpts(null); setErr(null);
    singApi.trimOptions(s.id).then((o) => {
      setOpts(o);
      const cur = o.current?.length;
      // default: the best cut that actually shortens it (the whole beat is in the list too)
      const real = o.options.filter((x) => x.kind !== "full");
      const pool = real.length ? real : o.options;
      setPick(cur ?? (pool.length ? pool.reduce((a, b) => (b.score > a.score ? b : a)).length : null));
    }).catch((e) => setErr(e.message));
  }, [s.id, inst.trim?.length, inst.trim ? inst.trim.full : inst.token]);
  const chosen = opts?.options.find((o) => o.length === pick);
  return (
    <div className="trim-panel stack">
      <div className="small">
        <b>Trim the beat</b> <span className="muted">· before the vocals go on. The cut lands on a bar line and the
          ending winds down and rings out, the same as the album planner does.</span>
      </div>
      {hasVocals ? (
        <div className="warn-text small">The vocals are placed on the beat as it is now. Remove the vocals to trim it,
          then add them again.</div>
      ) : err ? <div className="warn-text small">{err}</div>
        : !opts ? <div className="muted small">Listening for the bars…</div>
        : !opts.options.length ? (
          <div className="muted small">This beat ({fmtTime(opts.full)}) is too short to trim to 2:40 or more{inst.trim ? "" : "; it stays as it is"}.</div>
        ) : (
          <div className="row wrap small">
            <select className="input" aria-label="Trim to" value={pick ?? ""} onChange={(e) => setPick(Number(e.target.value))}>
              {opts.options.map((o) => (
                <option key={o.length} value={o.length}>{fmtTime(o.length)} · {KIND_TEXT[o.kind] ?? o.kind}</option>
              ))}
            </select>
            <button className="btn small primary" disabled={busy || pick == null || pick === inst.trim?.length}
              onClick={() => pick != null && onTrim(pick)}>{busy ? "Trimming…" : inst.trim ? "Trim to this instead" : "Trim"}</button>
            {inst.trim && <button className="btn small ghost" disabled={busy} onClick={() => onTrim(null)}>Use the full beat ({fmtTime(inst.trim.full)})</button>}
          </div>
        )}
      {chosen && !hasVocals && <div className="muted small">{chosen.why}</div>}
    </div>
  );
}

function TempoRow({ tempo, keyLabel, set, onBpm }: { tempo: number; keyLabel: string; set: boolean; onBpm: (b: number | null) => void }) {
  const [val, setVal] = useState(String(Math.round(tempo * 10) / 10));
  useEffect(() => setVal(String(Math.round(tempo * 10) / 10)), [tempo]);
  return (
    <div className="row small tempo-row">
      <span className="muted">Heard as</span>
      <b>{keyLabel}</b>
      <span className="muted">at</span>
      <input className="input bpm-input" value={val} inputMode="decimal" aria-label="Tempo in BPM"
        onChange={(e) => setVal(e.target.value)}
        onBlur={() => { const v = parseFloat(val); if (v && Math.abs(v - tempo) > 0.05) onBpm(v); }} />
      <span className="muted">BPM</span>
      <button className="btn ghost small" onClick={() => onBpm(Math.round(tempo * 2 * 100) / 100)}>×2</button>
      <button className="btn ghost small" onClick={() => onBpm(Math.round(tempo / 2 * 100) / 100)}>÷2</button>
      {set && <button className="btn ghost small" onClick={() => onBpm(null)}>Detect again</button>}
    </div>
  );
}

function BeatPicker({ onPick }: { onPick: (bid: string, vid: string) => void }) {
  const [src, setSrc] = useState<AlbumSource[] | null>(null);
  useEffect(() => { albumApi.sources().then(setSrc).catch(() => setSrc([])); }, []);
  if (src === null) return <p className="muted small">Loading your beats…</p>;
  if (!src.length) return <p className="muted small">No beats with versions yet. Make one in Beat Maker first.</p>;
  return (
    <div className="beat-picker stack">
      {src.map((b) => (
        <div key={b.bid} className="row wrap">
          <b className="grow">{b.name}</b>
          {b.versions.map((v) => (
            <button key={v.vid} className="btn small" onClick={() => onPick(b.bid, v.vid)}>
              {v.liked ? "♥ " : ""}v{v.number} · {fmtTime(v.duration)}{v.key ? ` · ${v.key}` : ""}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

function Choice<T extends string>({ value, options, onChange, label }: {
  value: T; options: [T, string][]; onChange: (v: T) => void; label: string;
}) {
  return (
    <div className="seg" role="radiogroup" aria-label={label}>
      {options.map(([v, text]) => (
        <button key={v} role="radio" aria-checked={value === v} className={"seg-btn" + (value === v ? " on" : "")}
          onClick={() => value !== v && onChange(v)}>{text}</button>
      ))}
    </div>
  );
}

function Slider({ label, value, min, max, step, fmt, onCommit }: {
  label: string; value: number; min: number; max: number; step: number; fmt: (v: number) => string; onCommit: (v: number) => void;
}) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  return (
    <label className="sing-slider">
      <span>{label} <span className="muted small">{fmt(v)}</span></span>
      <input type="range" min={min} max={max} step={step} value={v} onChange={(e) => setV(Number(e.target.value))}
        onPointerUp={() => v !== value && onCommit(v)} onKeyUp={() => v !== value && onCommit(v)} />
    </label>
  );
}

function Settings({ s, onChange }: { s: SingSession; onChange: (p: Partial<SingSettings>) => void }) {
  const st = s.settings;
  const db = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)} dB`;
  return (
    <section className="card stack">
      <h3>Tuning and mix</h3>
      <div className="sing-settings">
        <div className="stack tight">
          <span>Tuning</span>
          <Choice label="Tuning style" value={st.style} onChange={(v) => onChange({ style: v })}
            options={[["natural", "Natural"], ["medium", "Medium"], ["hard", "Hard (auto-tune effect)"]]} />
          <span className="muted small">
            {st.style === "natural" ? "Notes move onto pitch; your slides and vibrato stay." : st.style === "medium" ? "Tighter, still sounds like you." : "Snaps straight to each note: the robotic sound."}
          </span>
        </div>
        <div className="stack tight">
          <span>Cut singing that's way off</span>
          <Choice label="Cutting" value={st.strictness} onChange={(v) => onChange({ strictness: v })}
            options={[["off", "Never"], ["gentle", "Only way off"], ["strict", "Strict"]]} />
          <span className="muted small">Notes too far off to fix, or too shaky to hear as a note, are faded out. Everything cut is listed.</span>
        </div>
        <label className="check">
          <input type="checkbox" checked={st.tighten} onChange={(e) => onChange({ tighten: e.target.checked })} />
          <span>Tighten timing <span className="muted small">— moves each phrase up to 60 ms onto the beat, only when it clearly helps</span></span>
        </label>
        <Slider label="Vocal level" value={st.vocal_db} min={-6} max={6} step={0.5} fmt={db} onCommit={(v) => onChange({ vocal_db: v })} />
        <Slider label="Background vocals" value={st.bv_db} min={-9} max={6} step={0.5} fmt={db} onCommit={(v) => onChange({ bv_db: v })} />
        <Slider label="Reverb & echo" value={st.reverb} min={0} max={1} step={0.05} fmt={(v) => `${Math.round(v * 100)}%`}
          onCommit={(v) => onChange({ reverb: v })} />
      </div>
    </section>
  );
}

const VIEWS: { k: string; label: string }[] = [
  { k: "mix.mp3", label: "Song" },
  { k: "vocals.mp3", label: "Vocals, tuned" },
  { k: "raw.mp3", label: "Vocals as sung" },
  { k: "inst", label: "Instrumental" },
];

function Result({ s, act }: { s: SingSession; act: (fn: () => Promise<SingSession>) => Promise<void> }) {
  const r = s.result!;
  const player = usePlayer();
  const [view, setView] = useState("mix.mp3");
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const v = r.made;
  useEffect(() => { fetch(singApi.outUrl(s.id, "mix.json", v)).then((x) => x.json()).then(setPeaks).catch(() => undefined); }, [s.id, v]);
  const url = (k: string) => k === "inst" ? singApi.inputUrl(s.id, "inst", "mp3", s.inputs.inst?.token || "") : singApi.outUrl(s.id, k, v);
  const src = url(view);
  const anyCur = VIEWS.some((x) => player.isCurrent(url(x.k)));
  const cur = player.isCurrent(src);
  const pick = (k: string) => {
    setView(k);
    if (anyCur && player.playing) player.play(url(k), player.time);
  };
  const beat = 60 / (s.inputs.inst?.bpm || r.tempo);
  const regions = r.cuts.map((c) => ({ start: c.start, end: c.end, color: "rgba(235, 111, 146, 0.45)" }));
  return (
    <section className="card stack sing-result">
      <div className="row wrap">
        <h3 className="grow">Your song</h3>
        <span className="muted small">{r.key.label} · {Math.round(r.tempo * 10) / 10} BPM · {fmtTime(r.duration)} · {r.lufs} LUFS</span>
      </div>
      <div className="row wrap">
        <button className={"play-btn big" + (cur && player.playing ? " playing" : "")} aria-label="Play"
          onClick={() => player.toggle(src)}>{cur && player.playing ? "❚❚" : "▶"}</button>
        <Choice label="Listen to" value={view} onChange={pick} options={VIEWS.map((x) => [x.k, x.label]) as [string, string][]} />
      </div>
      <Waveform peaks={peaks} duration={r.duration} height={72} regions={regions}
        progress={anyCur ? player.time : 0} onSeek={(t) => player.play(src, t)} />
      <p className="muted small">Switch between views while it plays to compare at the same spot. Pink marks: singing that was cut.</p>

      <h4>Placement</h4>
      {(Object.keys(r.vocals) as SingSlot[]).map((slot) => {
        const p = r.vocals[slot]!;
        const nudge = (d: number) => act(() => singApi.patch(s.id, { nudge: { [slot]: Math.round(((s.nudge[slot] || 0) + d) * 1000) / 1000 } }));
        return (
          <div key={slot} className="sing-place">
            <div className="row wrap">
              <b>{NAME[slot]}</b>
              <span className="muted small grow">
                starts at {fmtOffset(p.offset)} · {p.how}{p.offset !== p.auto_offset ? ` (moved by you ${p.offset > p.auto_offset ? "+" : "−"}${Math.abs(Math.round((p.offset - p.auto_offset) * 1000))} ms)` : ""}
              </span>
            </div>
            {p.bleed && (
              <div className="small muted">
                {p.cleaned ? "The beat could be heard in this recording: it was used to line the vocal up, then taken out." :
                  "The beat can be heard in this recording. It lined the vocal up exactly, but it couldn't be taken out because the Vocal Remover's engine isn't installed, so it's mixed in quietly."}
              </div>
            )}
            {!p.sure && <div className="warn-text small">Not sure about this spot: listen, and move it if it's wrong.</div>}
            {p.alternatives.length > 0 && (
              <div className="row wrap small">
                <span className="muted">Other spots that fit:</span>
                {p.alternatives.map((t) => (
                  <button key={t} className="btn ghost small" onClick={() => act(() => singApi.patch(s.id, { place_at: { [slot]: t } }))}>{fmtOffset(t)}</button>
                ))}
              </div>
            )}
            <div className="row wrap nudges">
              <span className="muted small">Move:</span>
              <button className="btn ghost small" onClick={() => nudge(-4 * beat)}>− bar</button>
              <button className="btn ghost small" onClick={() => nudge(-beat)}>− beat</button>
              <button className="btn ghost small" onClick={() => nudge(-0.01)}>− 10 ms</button>
              <button className="btn ghost small" onClick={() => nudge(0.01)}>+ 10 ms</button>
              <button className="btn ghost small" onClick={() => nudge(beat)}>+ beat</button>
              <button className="btn ghost small" onClick={() => nudge(4 * beat)}>+ bar</button>
              {!!s.nudge[slot] && <button className="btn ghost small" onClick={() => act(() => singApi.patch(s.id, { nudge: { [slot]: 0 } }))}>Reset</button>}
              {!!s.nudge[slot] && Math.abs((s.nudge[slot] || 0) - (p.offset - p.auto_offset)) > 0.0005 && <span className="warn-text small">Make the song again to hear it</span>}
            </div>
            <div className="muted small">
              {p.notes} notes tuned (typically {p.median_cents_off} cents off before) · {p.cut_notes} cut ·{" "}
              {p.tightened ? `${p.tightened} of ${p.phrases} phrases tightened` : `${p.phrases} phrases`}
              {p.lost_end > 0 && ` · the last ${p.lost_end} s run past the end of the beat and are cut`}
              {p.lost_start > 0 && ` · the first ${p.lost_start} s come before the beat starts and are cut`}
            </div>
          </div>
        );
      })}

      <h4>Cut {r.cuts.length ? `(${r.cuts.length})` : ""}</h4>
      {r.cuts.length === 0 ? <p className="muted small">Nothing was cut.</p> : (
        <ul className="cut-list">
          {r.cuts.map((c, i) => (
            <li key={i}>
              <button className="link" onClick={() => { setView("raw.mp3"); player.play(url("raw.mp3"), Math.max(0, c.start - 1.5)); }}>
                {fmtTime(c.start)}–{fmtTime(c.end)}
              </button>{" "}
              <span className="muted small">{NAME[c.slot]} · {c.n > 1 ? `${c.n} notes: ` : ""}{c.why}</span>
            </li>
          ))}
        </ul>
      )}
      {r.cuts.length > 0 && <p className="muted small">Click a time to hear how it was sung. Too much cut? Set cutting to “Only way off” or “Never”.</p>}

      <h4>Download</h4>
      <div className="row wrap">
        <span className="grow">The song</span>
        <a className="btn primary small" href={singApi.downloadUrl(s.id, "mix", "wav")}>WAV</a>
        <a className="btn small" href={singApi.downloadUrl(s.id, "mix", "flac")}>FLAC</a>
        <a className="btn small" href={singApi.downloadUrl(s.id, "mix", "mp3")}>MP3</a>
      </div>
      <div className="row wrap">
        <span className="grow">Vocals only (tuned, with effects)</span>
        <a className="btn small" href={singApi.downloadUrl(s.id, "vocals", "wav")}>WAV</a>
        <a className="btn small" href={singApi.downloadUrl(s.id, "vocals", "flac")}>FLAC</a>
      </div>
    </section>
  );
}
