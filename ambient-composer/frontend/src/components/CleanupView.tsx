import { useCallback, useEffect, useRef, useState } from "react";
import { cleanApi } from "../api";
import { usePlayer } from "../player";
import type { CleanFix, CleanKind, CleanSong, CleanStrength } from "../types";
import { fmtTime } from "../util";
import { Waveform } from "./Waveform";

const STRENGTH_TEXT: Record<CleanStrength, string> = {
  light: "Only the clearest faults: hard chops and gaps, big cracks (5+ semitones), loud clicks.",
  medium: "Choppy spots where the voice drops 7 dB or more mid-note, gaps, cracks, clicks and harsh “s” sounds.",
  strong: "Finds the most: also smaller dips (5 dB), and smooths a jumpy auto-tune where notes snap. Now and then it may touch a spot that was fine.",
};
const KIND_ICON: Record<CleanFix["kind"], string> = { crack: "♪", chop: "≈", dropout: "▮", click: "✦" };
const KIND_NAME: Record<CleanFix["kind"], string> = { crack: "Voice crack", chop: "Choppy spot", dropout: "Gap", click: "Click" };
const KIND_COLOR: Record<CleanFix["kind"], string> = { crack: "#f6c177", chop: "#c4a7e7", dropout: "#eb6f92", click: "#9ccfd8" };

export function CleanupView({ go }: { go: (hash: string) => void }) {
  const [songs, setSongs] = useState<CleanSong[] | null>(null);
  const [kind, setKind] = useState<CleanKind>("song");
  const [strength, setStrength] = useState<CleanStrength>("medium");
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => cleanApi.list().then((r) => setSongs(r.songs)).catch((e) => setErrors([e.message])), []);
  useEffect(() => {
    load();
  }, [load]);
  const busy = !!songs?.some((s) => s.status === "queued" || s.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [busy, load]);

  const upload = async (files: File[]) => {
    if (!files.length) return;
    setErrors([]);
    setUploading(files.length === 1 ? `Uploading ${files[0].name}…` : `Uploading ${files.length} files…`);
    try {
      const r = await cleanApi.upload(files, kind, strength);
      setSongs(r.songs);
      setErrors(r.results.filter((x) => !x.ok).map((x) => x.error || `${x.filename}: failed`));
    } catch (e: any) {
      setErrors([e.message]);
    }
    setUploading(null);
  };
  const setSong = (s: CleanSong) => setSongs((d) => (d ? d.map((x) => (x.id === s.id ? s : x)) : d));

  return (
    <div className="stack vocals-page">
      <header className="step-header">
        <div>
          <h2>Clean Up</h2>
          <p className="muted">
            Takes the faults out of the vocal on a finished song: the voice dropping in and out (choppy), gaps,
            voice cracks, clicks, harsh “s” sounds. Only moments where someone is singing are ever changed; the music
            in between is left exactly as it was. Runs on this Mac.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← Home</button>
      </header>

      <div className="card stack">
        <div className="row quality-row">
          <div className="setting-label">The file is</div>
          <div className="seg">
            <button className={kind === "song" ? "on" : ""} onClick={() => setKind("song")}>A full song</button>
            <button className={kind === "vocals" ? "on" : ""} onClick={() => setKind("vocals")}>A vocal only</button>
          </div>
          <span className="muted small grow">
            {kind === "song"
              ? "The vocal is lifted out first (like the Vocal Remover), fixed, and put back over the untouched music."
              : "No music in the file: the whole file is treated as the voice."}
          </span>
        </div>
        <div className="row quality-row">
          <div className="setting-label">Strength</div>
          <div className="seg">
            {(["light", "medium", "strong"] as const).map((k) => (
              <button key={k} className={strength === k ? "on" : ""} onClick={() => setStrength(k)}>
                {k[0].toUpperCase() + k.slice(1)}
              </button>
            ))}
          </div>
          <span className="muted small grow">{STRENGTH_TEXT[strength]}</span>
        </div>
        <div className={"dropzone" + (drag ? " over" : "")} role="button" tabIndex={0}
          onClick={() => input.current?.click()}
          onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); upload(Array.from(e.dataTransfer.files)); }}>
          <div className="drop-icon" aria-hidden>✧</div>
          <div>{uploading || "Drop songs here, or click to choose"}</div>
          <div className="muted small">MP3, WAV, FLAC, M4A, or a video. Several at once is fine; they're done one after another.</div>
          <input ref={input} type="file" hidden multiple accept="audio/*,video/*,.mov,.mkv,.flac,.m4a"
            onChange={(e) => { upload(Array.from(e.target.files || [])); e.target.value = ""; }} />
        </div>
        {errors.map((e, i) => <div key={i} className="banner error">{e}</div>)}
      </div>

      {songs === null ? <p className="muted">Loading…</p> : songs.length === 0 ? (
        <p className="muted">No songs yet.</p>
      ) : (
        songs.map((s) => <CleanCard key={s.id} song={s} setSong={setSong} reload={load} />)
      )}
    </div>
  );
}

function CleanCard({ song, setSong, reload }: { song: CleanSong; setSong: (s: CleanSong) => void; reload: () => void }) {
  const player = usePlayer();
  const done = song.status === "done";
  const [which, setWhich] = useState<"original" | "cleaned">(done ? "cleaned" : "original");
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [name, setName] = useState(song.name);
  const [err, setErr] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const v = song.cleaned || song.created;
  const working = song.status === "queued" || song.status === "processing";

  useEffect(() => {
    if (done) setWhich("cleaned");
  }, [done, song.cleaned]);
  useEffect(() => {
    setPeaks(null);
    fetch(cleanApi.fileUrl(song.id, which, "json", v)).then((r) => r.json()).then(setPeaks).catch(() => setPeaks([]));
  }, [song.id, which, v]);

  const url = (k: "original" | "cleaned") => cleanApi.fileUrl(song.id, k, "mp3", v);
  const src = url(which);
  const cur = player.isCurrent(src);
  const anyCur = player.isCurrent(url("original")) || player.isCurrent(url("cleaned"));
  // switching while playing keeps the position, so the same moment can be compared
  const pick = (k: "original" | "cleaned") => {
    setWhich(k);
    if (anyCur && player.playing) player.play(url(k), player.time);
  };
  const act = async (fn: () => Promise<CleanSong>) => {
    setErr(null);
    try {
      setSong(await fn());
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const r = song.report;
  const fixes = r?.events ?? [];
  const shown = showAll ? fixes : fixes.slice(0, 8);

  return (
    <div className="card song stack">
      <div className="track-head">
        <button className={"play-btn" + (cur && player.playing ? " playing" : "")} onClick={() => player.toggle(src)} aria-label="Play">
          {cur && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="track-meta grow">
          <input className="input title-input" value={name} aria-label="Song name" onChange={(e) => setName(e.target.value)}
            onBlur={() => name.trim() && name !== song.name && act(() => cleanApi.rename(song.id, name))} />
          <div className="muted small">
            {fmtTime(song.duration)} · {song.kind === "song" ? "full song" : "vocal only"} · {song.strength}
            {done && song.seconds != null && ` · took ${fmtTime(song.seconds)}`}
          </div>
        </div>
        <button className="icon-btn danger" aria-label="Delete song" disabled={working} onClick={async () => {
          if (!confirm(`Delete “${song.name}” and its cleaned version?`)) return;
          try {
            await cleanApi.remove(song.id);
            reload();
          } catch (e: any) {
            setErr(e.message);
          }
        }}>✕</button>
      </div>

      {working && (
        <div className="job">
          <div className="job-top">
            <span className="spinner" />
            <span>{!song.job || song.job.status === "queued" ? "Waiting for the song before it" : song.job.message}</span>
            <span className="muted mono">{Math.round((song.job?.progress || 0) * 100)}%</span>
          </div>
          <div className="progress"><span style={{ width: `${Math.max(2, (song.job?.progress || 0) * 100)}%` }} /></div>
        </div>
      )}
      {song.status === "error" && (
        <div className="banner error row">
          <span className="grow">{song.error}</span>
          <button className="btn small" onClick={() => act(() => cleanApi.redo(song.id, {}))}>Retry</button>
        </div>
      )}

      {done && (
        <div className="seg stem-switch">
          <button className={which === "original" ? "on" : ""} onClick={() => pick("original")}>Before</button>
          <button className={which === "cleaned" ? "on" : ""} onClick={() => pick("cleaned")}>After</button>
        </div>
      )}
      <Waveform peaks={peaks} duration={song.duration} progress={cur ? player.time : 0} onSeek={(t) => player.play(src, t)}
        height={56} color={which === "cleaned" ? "#9ccfd8" : "#908caa"}
        regions={done ? fixes.map((f) => ({ start: f.time, end: Math.max(f.end, f.time + 0.15), color: KIND_COLOR[f.kind] + "88" })) : undefined} />

      {done && r && (
        <>
          <div className="small">
            {fixes.length === 0 && r.smoothed_s === 0 && r.deessed_s === 0 ? (
              <span className="muted">Nothing needed fixing at this strength. The file is unchanged.</span>
            ) : (
              <span>
                <b>Fixed:</b> {r.counts.chop ?? 0} choppy spot{r.counts.chop === 1 ? "" : "s"} · {r.counts.dropout} gap
                {r.counts.dropout === 1 ? "" : "s"} · {r.counts.crack} voice crack{r.counts.crack === 1 ? "" : "s"} ·{" "}
                {r.counts.click} click{r.counts.click === 1 ? "" : "s"}
                {r.smoothed_s > 0 && ` · ${r.smoothed_s} s of jumpy pitch smoothed`}
                {r.deessed_s > 0 && ` · ${r.deessed_s} s of harsh “s” softened`}
                {r.level_note && ` · ${r.level_note}`}
              </span>
            )}
          </div>
          {fixes.length > 0 && (
            <div className="clean-fixes">
              {shown.map((f, i) => (
                <button key={i} className="clean-fix" title="Hear this moment (Before / After keeps the spot)"
                  onClick={() => player.play(src, Math.max(0, f.time - 1.5))}>
                  <span style={{ color: KIND_COLOR[f.kind] }} aria-hidden>{KIND_ICON[f.kind]}</span>
                  <span className="mono">{fmtTime(f.time)}</span>
                  <b>{KIND_NAME[f.kind]}</b>
                  <span className="muted">{f.detail}</span>
                </button>
              ))}
              {fixes.length > 8 && (
                <button className="link small" onClick={() => setShowAll(!showAll)}>
                  {showAll ? "Show fewer" : `Show all ${fixes.length}`}
                </button>
              )}
            </div>
          )}
          <div className="row small downloads">
            <b>Cleaned song</b>
            {(["mp3", "wav", "flac"] as const).map((f) => (
              <a key={f} className="btn ghost small" href={cleanApi.downloadUrl(song.id, f, v)}>↓ {f.toUpperCase()}</a>
            ))}
          </div>
        </>
      )}
      {(done || song.status === "error") && (
        <div className="row small">
          <span className="muted">Redo at</span>
          {(["light", "medium", "strong"] as const).filter((k) => k !== song.strength || song.status === "error").map((k) => (
            <button key={k} className="btn ghost small" onClick={() => act(() => cleanApi.redo(song.id, { strength: k }))}>
              {k[0].toUpperCase() + k.slice(1)}
            </button>
          ))}
          <button className="btn ghost small" onClick={() => act(() => cleanApi.redo(song.id, { kind: song.kind === "song" ? "vocals" : "song" }))}>
            {song.kind === "song" ? "Treat as vocal only" : "Treat as full song"}
          </button>
        </div>
      )}
      {err && <div className="banner error">{err}</div>}
    </div>
  );
}
