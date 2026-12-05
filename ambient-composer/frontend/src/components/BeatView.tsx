import { useCallback, useEffect, useRef, useState } from "react";
import { api, beatApi, ensureLiveSession, liveApi, urls } from "../api";
import { usePlayer } from "../player";
import type { AppSettings, Beat, BeatVersion, LiveSession, ProjectListItem } from "../types";
import { fmtTime } from "../util";
import { JobBar } from "./JobBar";
import { Waveform } from "./Waveform";

const TONICS = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const KEYS = ["", ...TONICS.flatMap((t) => [`${t} major`, `${t} minor`])];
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

  const isRun = (j?: { status: string }) => !!j && (j.status === "running" || j.status === "queued");
  const running = isRun(beat?.job) || isRun(beat?.understand_job);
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

      <ReferenceBox beat={beat} busy={busy} patch={patch}
        onFile={(f) => act("Listening to the reference: removing vocals, measuring drums, bass, chords… (up to a minute)", () => beatApi.reference(bid, f))}
        onClear={() => act("Removing the reference…", () => beatApi.clearReference(bid))}
        onUnderstand={() => act("Sending the clip to Kaggle…", () => beatApi.understand(bid))} />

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

function pct(x: number) {
  return `${Math.round(x * 100)}%`;
}

function ReferenceBox({ beat, busy, patch, onFile, onClear, onUnderstand }: {
  beat: Beat; busy: string | null; patch: (b: Partial<Beat["spec"]>) => void;
  onFile: (f: File) => void; onClear: () => void; onUnderstand: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const player = usePlayer();
  const [drag, setDrag] = useState(false);
  const r = beat.reference;
  const p = r?.profile;
  const s = beat.spec;
  const uj = beat.understand_job;
  const listening = uj && (uj.status === "running" || uj.status === "queued");
  const src = r ? beatApi.referenceAudio(beat.id, r.added) : "";
  const cur = !!r && player.isCurrent(src);
  const d = p?.drums || {};
  const t = p?.tone;
  const drumBits = p ? [
    d.kick_on_beats != null && d.kick_on_beats >= 0.75 ? "kick on every beat" : d.kick_per_beat != null ? `kick ${d.kick_per_beat.toFixed(1)}/beat` : null,
    d.snare_spacing_beats ? `snare/clap every ${d.snare_spacing_beats.toFixed(1)} beats` : null,
    d.hats_per_beat != null ? `hi-hats ${d.hats_per_beat.toFixed(1)}/beat${d.hat_roll ? " with rolls" : ""}` : null,
    d.swing ? (d.swing.swung ? `swung ${d.swing.level}s (${pct(d.swing.ratio)})` : `straight ${d.swing.level}s`) : null,
  ].filter(Boolean).join(" · ") : "";

  return (
    <div className={"card ref-card" + (drag ? " over" : "")}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files[0]; if (f) onFile(f); }}>
      <div className="row ref-head">
        <div className="grow">
          <h3>Start from a reference track <span className="setting-hint">optional</span></h3>
          <p className="muted small">
            Drop a song or video you like. Your Mac measures its tempo, key, chords, drum pattern, bass and tone and fills in
            the form below; your Kaggle session can then listen to it too and use its sound as a guide.
          </p>
        </div>
        <button className="btn small" disabled={!!busy} onClick={() => input.current?.click()}>{r ? "Use another track" : "Choose a song or video"}</button>
        {r && <button className="btn ghost small" disabled={!!busy} onClick={onClear}>Remove</button>}
        <input ref={input} type="file" hidden accept="audio/*,video/*" onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }} />
      </div>

      {r && p && (
        <>
          <div className="row ref-listen">
            <button className={"play-btn small" + (cur && player.playing ? " playing" : "")} onClick={() => player.toggle(src)} aria-label="Play the reference excerpt">
              {cur && player.playing ? "❚❚" : "▶"}
            </button>
            <span className="small">
              <b>{r.filename}</b>
              <span className="muted"> · analysed {fmtTime(p.excerpt[0])}–{fmtTime(p.excerpt[1])} (its busiest part)
                {r.vocals_removed ? `, vocals removed first${p.vocal_share != null && p.vocal_share > 0.12 ? "" : " (it had few)"}` : " · tip: download the Vocal Remover's Fast model to analyse songs with singing more accurately"}</span>
            </span>
          </div>
          {r.filled && r.filled.length > 0 && <div className="ok-text small">Filled in from it: {r.filled.join(", ")}. Change anything below.</div>}
          <dl className="ref-facts">
            <dt>Tempo</dt>
            <dd>
              {p.bpm ? `${Math.round(p.bpm)} BPM` : "no steady beat"}
              {p.bpm && (
                <span className="muted small"> · feels like half/double time?{" "}
                  <button className="link" onClick={() => patch({ bpm: Math.round(p.bpm! / 2) })}>{Math.round(p.bpm / 2)}</button>{" / "}
                  <button className="link" onClick={() => patch({ bpm: Math.min(200, Math.round(p.bpm! * 2)) })}>{Math.min(200, Math.round(p.bpm * 2))}</button>
                </span>
              )}
            </dd>
            <dt>Key &amp; chords</dt>
            <dd>{p.key || "unclear"}{p.key && <span className="muted small"> ({pct(p.key_confidence)} sure)</span>}
              {p.chord_loop.length > 0 && <> · loop <b>{p.chord_loop.join(" – ")}</b></>}</dd>
            <dt>Drums</dt><dd>{drumBits || "—"}</dd>
            {t && (<><dt>Bass &amp; tone</dt>
              <dd>sub-bass {pct(t.sub_share)} of the energy · {p.brightness_hz < 1800 ? "dark" : p.brightness_hz > 3200 ? "bright" : "balanced"}
                {t.rolloff_hz < 9000 ? " · rolled-off lo-fi highs" : ""} · {t.stereo_width > 0.45 ? "wide" : t.stereo_width < 0.08 ? "narrow" : "normal"} stereo</dd></>)}
            {(p.arc || p.melody_register) && (<><dt>Arrangement</dt><dd>{[p.arc, p.melody_register && `${p.melody_register} melody`].filter(Boolean).join(" · ")}</dd></>)}
            <dt>Sounds like</dt>
            <dd>
              {p.genres.length === 0 ? <span className="muted">no clear genre match: pick one below</span> : p.genres.map((g, i) => (
                <span key={g.genre}>
                  {i > 0 && " · "}
                  <button className={"link" + (s.genres.includes(g.genre) ? " on" : "")} title={g.why}
                    onClick={() => patch({ genres: s.genres.includes(g.genre) ? s.genres.filter((x) => x !== g.genre) : [...s.genres, g.genre].slice(-3) })}>
                    {g.genre}</button>
                  <span className="muted small"> ({g.why})</span>
                </span>
              ))}
            </dd>
          </dl>

          <div className="ref-model">
            <div className="row">
              <b className="grow">Your music model's own description</b>
              <button className="btn ghost small" disabled={!!busy || !!listening} onClick={onUnderstand}>
                {listening ? "Listening on Kaggle…" : r.model ? "Ask again" : "Ask it to listen (Kaggle)"}
              </button>
            </div>
            {listening && <div className="muted small">{uj!.message}</div>}
            {uj?.status === "error" && !listening && <div className="err-text small">{uj.error}</div>}
            {r.model ? (
              <>
                <p className="small model-caption">“{r.model.caption}”</p>
                <div className="muted small">
                  It hears {r.model.bpm ? `${r.model.bpm} BPM` : "no clear tempo"}{r.model.keyscale ? ` · ${r.model.keyscale}` : ""}
                  {r.model.timesignature ? ` · ${r.model.timesignature}/4` : ""}
                  {r.model.bpm && s.bpm !== r.model.bpm && <> · <button className="link" onClick={() => patch({ bpm: r.model!.bpm })}>use its tempo</button></>}
                  {r.model.keyscale && s.key !== r.model.keyscale && <> · <button className="link" onClick={() => patch({ key: r.model!.keyscale })}>use its key</button></>}
                </div>
                <label className="check small">
                  <input type="checkbox" checked={!!s.use_model_caption} onChange={(e) => patch({ use_model_caption: e.target.checked })} />
                  Add this description (minus anything about vocals) to what the model is told
                </label>
              </>
            ) : !listening && (
              <p className="muted small">
                With your Kaggle tab running, the music model listens to the clip and describes it in its own words: the
                wording it understands best. This happens automatically when the session is ready as you add a track.
              </p>
            )}
            <label className="check small">
              <input type="checkbox" checked={!!s.use_reference_audio} onChange={(e) => patch({ use_reference_audio: e.target.checked })} />
              Use the clip's sound as a guide while generating (closer to the reference; turn off for something more original)
            </label>
          </div>
        </>
      )}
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
            {v.used_reference ? " · guided by your reference" : ""}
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
  "listening to your reference": "Kaggle: the music model is listening to your reference",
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
