import { useCallback, useEffect, useRef, useState } from "react";
import { api, beatApi, ensureLiveSession, liveApi, urls } from "../api";
import { usePlayer } from "../player";
import type { AppSettings, Beat, BeatVersion, LiveSession, ProjectListItem } from "../types";
import { fmtTime } from "../util";
import { JobBar } from "./JobBar";
import { Waveform } from "./Waveform";

const KEYS = ["", "C major", "C minor", "D major", "D minor", "E minor", "F major", "F minor", "G major", "G minor",
  "A major", "A minor", "Bb major", "B minor", "C# minor", "F# minor", "Eb major"];
const LENGTHS = [30, 60, 90, 120, 180];

export function BeatView({ bid, go }: { bid: string; go: (hash: string) => void }) {
  const [beat, setBeat] = useState<Beat | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const saveTimer = useRef<number | null>(null);
  const pending = useRef<Parameters<typeof beatApi.patch>[1]>({});

  const load = useCallback(async () => {
    try {
      setBeat(await beatApi.get(bid));
    } catch (e: any) {
      setErr(e.message);
    }
  }, [bid]);

  useEffect(() => {
    load();
    beatApi.settings().then(setSettings).catch(() => undefined);
  }, [load]);

  const running = beat?.job && (beat.job.status === "running" || beat.job.status === "queued");
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(load, 3000);
    return () => window.clearInterval(t);
  }, [running, load]);

  if (!beat) return err ? <div className="banner error">{err}</div> : <p className="muted">Loading…</p>;
  const s = beat.spec;
  const configured = settings?.kaggle.has_token && settings.kaggle.username;

  const patch = (body: Parameters<typeof beatApi.patch>[1]) => {
    // quick successive changes are merged into one save, so none is lost
    pending.current = { ...pending.current, ...body };
    setBeat((b) => (b ? { ...b, spec: { ...b.spec, ...body }, name: body.name ?? b.name } : b));
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      const send = pending.current;
      pending.current = {};
      try {
        const r = await beatApi.patch(bid, send);
        if (!Object.keys(pending.current).length) setBeat(r);
      } catch (e: any) {
        setErr(e.message);
      }
    }, 350);
  };
  const toggle = (list: string[], v: string, max = 3) =>
    list.includes(v) ? list.filter((x) => x !== v) : [...list, v].slice(-max);
  const act = async (label: string, fn: () => Promise<Beat | void>) => {
    setBusy(label);
    setErr(null);
    try {
      const r = await fn();
      if (r) setBeat(r);
    } catch (e: any) {
      setErr(e.message);
    }
    setBusy(null);
  };

  const versions = [...beat.versions].reverse();

  return (
    <div className="stack beat-page">
      <header className="step-header">
        <div>
          <input className="title-input" value={beat.name} aria-label="Beat name" onChange={(e) => patch({ name: e.target.value })} />
          <p className="muted">
            Describe the vibe, generate a few versions on your free Kaggle GPU, then give feedback and regenerate until it's right.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← All projects</button>
      </header>

      {configured && <LiveStrip />}

      {!configured && settings && (
        <div className="banner warn">
          The Beat Maker runs on your free Kaggle GPU. <button className="link" onClick={() => go("#/settings")}><b>Connect Kaggle in Settings</b></button> first.
        </div>
      )}

      <div className="card beat-form">
        <div className="field">
          <div className="setting-label">Genre <span className="setting-hint">pick up to 3</span></div>
          <div className="chips">
            {beat.options.genres.map((g) => (
              <button key={g} className={"chip" + (s.genres.includes(g) ? " on" : "")} onClick={() => patch({ genres: toggle(s.genres, g) })}>{g}</button>
            ))}
          </div>
        </div>
        <div className="field">
          <div className="setting-label">Mood <span className="setting-hint">pick up to 3</span></div>
          <div className="chips">
            {beat.options.moods.map((m) => (
              <button key={m} className={"chip" + (s.moods.includes(m) ? " on" : "")} onClick={() => patch({ moods: toggle(s.moods, m) })}>{m}</button>
            ))}
          </div>
        </div>
        <div className="beat-grid">
          <div className="field">
            <div className="setting-label">Tempo</div>
            <label className="check">
              <input type="checkbox" checked={s.bpm == null} onChange={(e) => patch({ bpm: e.target.checked ? null : 90 })} /> Let the model choose
            </label>
            {s.bpm != null && (
              <div className="row">
                <input type="range" min={60} max={180} value={s.bpm} onChange={(e) => patch({ bpm: Number(e.target.value) })} aria-label="Tempo" />
                <span className="mono">{s.bpm} BPM</span>
              </div>
            )}
          </div>
          <div className="field">
            <div className="setting-label">Key</div>
            <select className="select" value={s.key} onChange={(e) => patch({ key: e.target.value })} aria-label="Key">
              {KEYS.map((k) => <option key={k} value={k}>{k || "Let the model choose"}</option>)}
            </select>
          </div>
          <div className="field">
            <div className="setting-label">Length</div>
            <div className="seg">
              {LENGTHS.map((l) => (
                <button key={l} className={s.duration === l ? "on" : ""} onClick={() => patch({ duration: l })}>{l < 60 ? `${l}s` : `${l / 60} min`}</button>
              ))}
            </div>
          </div>
          <div className="field">
            <div className="setting-label">Versions per run</div>
            <div className="seg">
              {[1, 2, 3, 4].map((n) => (
                <button key={n} className={s.variations === n ? "on" : ""} onClick={() => patch({ variations: n })}>{n}</button>
              ))}
            </div>
          </div>
        </div>
        <div className="field">
          <div className="setting-label">Instruments <span className="setting-hint">optional, e.g. “808 bass, Rhodes piano, crisp hi-hats”</span></div>
          <input className="input" value={s.instruments} onChange={(e) => patch({ instruments: e.target.value })} />
        </div>
        <div className="field">
          <div className="setting-label">Describe the vibe <span className="setting-hint">describe the sound, not artist or song names — the model doesn't know them</span></div>
          <textarea className="input" rows={2} value={s.description} placeholder="e.g. bouncy and confident, late-night drive, warm synths, laid-back groove"
            onChange={(e) => patch({ description: e.target.value })} />
        </div>
        <ReferenceBox beat={beat} onFile={(f) => act("Analysing the reference track…", () => beatApi.reference(bid, f))} />
        <details className="advanced">
          <summary>What the model will be told</summary>
          <p className="mono small caption-preview">{beat.caption_preview}</p>
        </details>
        <div className="settings-foot">
          <span className="muted small">
            Runs ACE-Step 1.5 (open-source, MIT) on a free Kaggle GPU. Once the Kaggle tab is ready, each 3-minute version
            takes about 2½ minutes (4 versions ≈ 10 min); shorter beats are quicker.
          </span>
          <button className="btn primary" disabled={!!running || !configured || !!busy}
            onClick={() => act("Sending to Kaggle…", () => beatApi.generate(bid))}>
            {beat.versions.length ? `Generate ${s.variations} more` : `Generate ${s.variations} version${s.variations > 1 ? "s" : ""}`}
          </button>
        </div>
      </div>

      {busy && <div className="banner info"><span className="spinner" /> {busy}</div>}
      {err && <div className="banner error">{err}</div>}
      {beat.job && beat.job.status !== "done" && <JobBar job={{ ...beat.job, type: "generate" }} />}
      {running && (
        <div className="row">
          <button className="btn ghost small danger" onClick={() => {
            if (confirm("Cancel this run? It is stopped on Kaggle too, so it doesn't use your GPU hours.")) act("Cancelling…", () => beatApi.cancel(bid));
          }}>Cancel run</button>
          <span className="muted small">Closing the app doesn't cancel it; use this button.</span>
        </div>
      )}
      {beat.job?.status === "error" && beat.last_job?.log && (
        <details className="card"><summary>Kaggle log (last lines)</summary><pre className="mono small log">{beat.last_job.log}</pre></details>
      )}

      {versions.length > 0 && (
        <FeedbackBox beat={beat} disabled={!!running || !configured}
          onSend={(body) => act(body.regenerate ? "Sending to Kaggle…" : "Saving…", () => beatApi.feedback(bid, body))} />
      )}

      <div className="stack">
        {versions.map((v) => (
          <VersionCard key={v.id} beat={beat} v={v} setBeat={setBeat} go={go} />
        ))}
      </div>
    </div>
  );
}

function ReferenceBox({ beat, onFile }: { beat: Beat; onFile: (f: File) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const r = beat.reference;
  return (
    <div className="field ref-box">
      <div className="setting-label">
        Vibe from a reference track <span className="setting-hint">optional · analysed on your Mac; only its tempo, key and feel are used</span>
      </div>
      <div className="row">
        <button className="btn small" onClick={() => input.current?.click()}>{r ? "Use another track" : "Choose a song or video"}</button>
        {r && (
          <span className="muted small">
            {r.filename}: {r.bpm ? `${Math.round(r.bpm)} BPM` : "no clear beat"}{r.key ? ` · ${r.key}` : ""} · {r.moods.join(", ").toLowerCase()} ·{" "}
            energy {Math.round(r.energy * 100)}% — settings above were filled in from it
          </span>
        )}
        <input ref={input} type="file" hidden accept="audio/*,video/*" onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }} />
      </div>
    </div>
  );
}

function FeedbackBox({ beat, disabled, onSend }: {
  beat: Beat; disabled: boolean; onSend: (b: { text: string; chips: string[]; version?: string | null; regenerate?: boolean }) => void;
}) {
  const [chips, setChips] = useState<string[]>([]);
  const [text, setText] = useState("");
  const latest = beat.versions[beat.versions.length - 1];
  const fav = beat.versions.filter((v) => v.liked).pop();
  const target = fav ?? latest;
  return (
    <div className="card feedback">
      <h3>How should the next version change?</h3>
      <p className="muted small">
        Applies to the description for the next run (based on {fav ? `your favourite, v${fav.number}` : `the latest, v${latest.number}`}).
        Tempo chips change the BPM; the rest is added to the description.
      </p>
      <div className="chips">
        {beat.options.quick_feedback.map((c) => (
          <button key={c} className={"chip" + (chips.includes(c) ? " on" : "")}
            onClick={() => setChips(chips.includes(c) ? chips.filter((x) => x !== c) : [...chips, c])}>{c}</button>
        ))}
      </div>
      <textarea className="input" rows={2} placeholder="Anything else, e.g. “drums hit harder after the intro, less reverb”" value={text}
        onChange={(e) => setText(e.target.value)} />
      <div className="row">
        <button className="btn primary" disabled={disabled || (!chips.length && !text.trim())}
          onClick={() => { onSend({ text, chips, version: target?.id, regenerate: true }); setChips([]); setText(""); }}>
          Regenerate with these changes
        </button>
        {beat.feedback.length > 0 && (
          <span className="muted small">Earlier notes: {beat.feedback.slice(-3).map((f) => f.text).filter(Boolean).join(" · ")}</span>
        )}
      </div>
    </div>
  );
}

function VersionCard({ beat, v, setBeat, go }: { beat: Beat; v: BeatVersion; setBeat: (b: Beat) => void; go: (h: string) => void }) {
  const player = usePlayer();
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [projects, setProjects] = useState<ProjectListItem[] | null>(null);
  const src = urls.beatFile(beat.id, v.id, "preview.mp3");
  const cur = player.isCurrent(src);
  useEffect(() => {
    fetch(urls.beatFile(beat.id, v.id, "peaks.json")).then((r) => r.json()).then(setPeaks).catch(() => setPeaks([]));
  }, [beat.id, v.id]);
  return (
    <div className={"card version" + (v.liked ? " liked" : "")}>
      <div className="track-head">
        <button className={"play-btn" + (cur && player.playing ? " playing" : "")} onClick={() => player.toggle(src)} aria-label="Play">
          {cur && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="track-meta">
          <div className="track-name">Version {v.number}</div>
          <div className="muted small">
            {fmtTime(v.duration)}{v.bpm ? ` · ${v.bpm} BPM` : ""}{v.key ? ` · ${v.key}` : ""} · {new Date(v.created * 1000).toLocaleString()}
            {v.feedback ? ` · you said: “${v.feedback}”` : ""}
          </div>
        </div>
        <button className={"icon-btn heart" + (v.liked ? " on" : "")} aria-label={v.liked ? "Unlike" : "Like"}
          onClick={async () => setBeat(await beatApi.like(beat.id, v.id, !v.liked))}>{v.liked ? "♥" : "♡"}</button>
        <a className="btn ghost small" href={urls.beatFile(beat.id, v.id, "beat.mp3")}>↓ MP3</a>
        <a className="btn ghost small" href={urls.beatFile(beat.id, v.id, "beat.wav")}>↓ WAV</a>
        <a className="btn ghost small" href={urls.beatFile(beat.id, v.id, "beat.flac")}>↓ FLAC</a>
        <button className="btn ghost small" onClick={async () => setProjects(projects ? null : await api.projects())}>Use in Remix</button>
        <button className="icon-btn danger" aria-label="Delete version" onClick={async () => {
          if (confirm(`Delete version ${v.number}?`)) setBeat(await beatApi.removeVersion(beat.id, v.id));
        }}>✕</button>
      </div>
      <Waveform peaks={peaks} duration={v.duration} progress={cur ? player.time : 0} onSeek={(t) => player.play(src, t)} height={52} color="#9ccfd8" />
      {projects && (
        <div className="row small">
          Add to:
          <button className="btn small" onClick={async () => go(`#/p/${(await beatApi.toRemix(beat.id, v.id)).project_id}/tracks`)}>New remix project</button>
          {projects.filter((p) => p.tracks < 7).map((p) => (
            <button key={p.id} className="btn ghost small" onClick={async () => go(`#/p/${(await beatApi.toRemix(beat.id, v.id, p.id)).project_id}/tracks`)}>{p.name}</button>
          ))}
        </div>
      )}
    </div>
  );
}

const STAGE_TEXT: Record<string, string> = {
  "waiting for Run All": "Waiting for you to click Run All in the Kaggle tab",
  "not started": "Waiting for you to click Run All in the Kaggle tab",
  starting: "Kaggle tab started",
  "installing the music model": "Setting up the music model on Kaggle (about 3–5 min, once per session)",
  "loading the model": "Loading the music model on Kaggle",
  ready: "Kaggle session ready: about 2½ min per 3-minute version",
  generating: "Generating on Kaggle",
  stopped: "Kaggle session stopped",
  failed: "Kaggle session failed",
};

function LiveStrip() {
  const [live, setLive] = useState<LiveSession | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => liveApi.status(true).then((s) => alive && setLive(s)).catch(() => undefined);
    tick();
    const t = window.setInterval(tick, 20000);
    return () => { alive = false; window.clearInterval(t); };
  }, []);
  if (!live) return null;
  if (!live.active)
    return (
      <div className="card live-strip">
        <span className="live-dot off" />
        <span>No Kaggle session running. Start one to get the music model warmed up while you describe your beat.</span>
        <button className="btn small primary" disabled={busy} onClick={async () => {
          setBusy(true); setErr(null);
          try { setLive(await ensureLiveSession()); } catch (e: any) { setErr(e.message); }
          setBusy(false);
        }}>Start Kaggle session</button>
        {err && <span className="err-text small">{err}</span>}
      </div>
    );
  const stage = live.stage || "waiting for Run All";
  return (
    <div className="card live-strip">
      <span className={"live-dot " + (live.ready ? "on" : stage === "failed" ? "bad" : "warm")} />
      <span>
        <b>{STAGE_TEXT[stage] ?? `Kaggle: ${stage}`}</b>
        {live.error && <span className="err-text small"> · {live.error}</span>}
        {live.hint && <div className="warn-text small">{live.hint}</div>}
      </span>
      <span className="grow" />
      {live.url && <a className="btn small" href={live.url} target="music-studio-kaggle" rel="noreferrer">Open Kaggle tab</a>}
      <button className="btn ghost small danger" onClick={async () => {
        if (confirm("Stop the Kaggle session? The Kaggle tab stops serving beats; you can start a new one any time.")) setLive(await liveApi.stop());
      }}>Stop session</button>
    </div>
  );
}
