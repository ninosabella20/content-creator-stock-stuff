import { useCallback, useEffect, useRef, useState } from "react";
import { api, vocalsApi } from "../api";
import { usePlayer } from "../player";
import type { ProjectListItem, Song, SongStem, VocalsList } from "../types";
import { fmtTime } from "../util";
import { Waveform } from "./Waveform";

const STEM_LABEL: Record<SongStem, string> = { original: "Original", instrumental: "Instrumental", vocals: "Vocals only" };
const STEM_COLOR: Record<SongStem, string> = { original: "#908caa", instrumental: "#9ccfd8", vocals: "#f6c177" };

export function VocalsView({ go }: { go: (hash: string) => void }) {
  const [data, setData] = useState<VocalsList | null>(null);
  const [quality, setQuality] = useState<"best" | "fast" | null>(null);
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => vocalsApi.list().then(setData).catch((e) => setErrors([e.message])), []);
  useEffect(() => {
    load();
  }, [load]);
  const busy = !!data?.songs.some((s) => s.status === "queued" || s.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [busy, load]);

  const q = quality ?? data?.default_quality ?? "best";
  const upload = async (files: File[]) => {
    if (!files.length) return;
    setErrors([]);
    setUploading(files.length === 1 ? `Uploading ${files[0].name}…` : `Uploading ${files.length} files…`);
    try {
      const r = await vocalsApi.upload(files, q);
      setData((d) => (d ? { ...d, songs: r.songs } : d));
      setErrors(r.results.filter((x) => !x.ok).map((x) => x.error || `${x.filename}: failed`));
    } catch (e: any) {
      setErrors([e.message]);
    }
    setUploading(null);
  };
  const setSong = (s: Song) => setData((d) => (d ? { ...d, songs: d.songs.map((x) => (x.id === s.id ? s : x)) } : d));
  const eng = data?.engines;

  return (
    <div className="stack vocals-page">
      <header className="step-header">
        <div>
          <h2>Vocal Remover</h2>
          <p className="muted">
            Drop songs or videos to get the instrumental (and the vocals on their own). Runs on this Mac: free, private,
            no Kaggle.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← Home</button>
      </header>

      <div className="card stack">
        <div className="row quality-row">
          <div className="setting-label">Quality</div>
          <div className="seg">
            {(["best", "fast"] as const).map((k) => (
              <button key={k} className={q === k ? "on" : ""} disabled={eng ? !eng[k].installed : false}
                onClick={() => setQuality(k)}>{k === "best" ? "Best" : "Fast"}</button>
            ))}
          </div>
          <span className="muted small grow">
            {q === "best" ? "Cleanest result (BS-RoFormer)." : "Quicker, with slightly more voice left in loud choruses (MDX-Net)."}
            {" "}You get back exactly the length you upload. Processing takes {data ? speedText(data.speed[q]) : "…"}.
            {eng && !eng[q].downloaded && ` First use downloads the model once (${eng[q].size_mb} MB).`}
            {eng && !eng.best.installed && " Best needs PyTorch: restart the app with the start icon to install it."}
          </span>
        </div>
        <div className={"dropzone" + (drag ? " over" : "")} role="button" tabIndex={0}
          onClick={() => input.current?.click()}
          onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); upload(Array.from(e.dataTransfer.files)); }}>
          <div className="drop-icon" aria-hidden>♫</div>
          <div>{uploading || "Drop songs or videos here, or click to choose"}</div>
          <div className="muted small">MP3, WAV, FLAC, M4A, MOV, MP4… several at once is fine; they're done one after another.</div>
          <input ref={input} type="file" hidden multiple accept="audio/*,video/*,.mov,.mkv,.flac,.m4a"
            onChange={(e) => { upload(Array.from(e.target.files || [])); e.target.value = ""; }} />
        </div>
        {errors.map((e, i) => <div key={i} className="banner error">{e}</div>)}
      </div>

      {data === null ? <p className="muted">Loading…</p> : data.songs.length === 0 ? (
        <p className="muted">No songs yet.</p>
      ) : (
        data.songs.map((s) => <SongCard key={s.id} song={s} setSong={setSong} reload={load} go={go} speed={data.speed} />)
      )}
      {eng && (
        <p className="muted small">
          Models: {eng.best.credit}; {eng.fast.credit}. Separation quality varies by song: heavy reverb or wide backing
          vocals can leave faint traces.
        </p>
      )}
    </div>
  );
}

function speedText(s: { ratio: number; measured: boolean }): string {
  const r = s.ratio < 1.15 ? "about as long as the clip" : `about ${s.ratio < 3 ? s.ratio.toFixed(1) : Math.round(s.ratio)}× the clip's length`;
  return s.measured ? `${r} on this Mac` : `${r} (estimate until your first song is done)`;
}

function timeLeft(song: Song, ratio: number): string {
  const j = song.job;
  const est = song.duration * ratio;
  if (!j || j.status === "queued" || !j.started) return `about ${fmtTime(est)} once it starts`;
  const el = Date.now() / 1000 - j.started;
  const p = j.progress;
  const left = p > 0.15 ? (el * (1 - p)) / p : Math.max(0, est - el);
  return left < 5 ? "almost done" : `about ${fmtTime(left)} left`;
}

function SongCard({ song, setSong, reload, go, speed }: { song: Song; setSong: (s: Song) => void; reload: () => void; go: (h: string) => void; speed: VocalsList["speed"] }) {
  const player = usePlayer();
  const done = song.status === "done";
  const [stem, setStem] = useState<SongStem>(done ? "instrumental" : "original");
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [projects, setProjects] = useState<ProjectListItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState(song.name);
  const coverInput = useRef<HTMLInputElement>(null);
  const v = song.separated || song.created;

  useEffect(() => {
    if (done) setStem("instrumental");
  }, [done]);
  useEffect(() => {
    setPeaks(null);
    fetch(vocalsApi.stemUrl(song.id, stem, "json", v)).then((r) => r.json()).then(setPeaks).catch(() => setPeaks([]));
  }, [song.id, stem, v]);

  const src = vocalsApi.stemUrl(song.id, stem, "mp3", v);
  const anyCur = song.stems.some((k) => player.isCurrent(vocalsApi.stemUrl(song.id, k, "mp3", v)));
  const cur = player.isCurrent(src);
  // switching stems while playing keeps the position, so you can A/B the same moment
  const pick = (k: SongStem) => {
    setStem(k);
    if (anyCur && player.playing) player.play(vocalsApi.stemUrl(song.id, k, "mp3", v), player.time);
  };
  const act = async (fn: () => Promise<Song>) => {
    setErr(null);
    try {
      setSong(await fn());
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const other = song.quality === "best" ? "fast" : "best";

  return (
    <div className="card song stack">
      <div className="track-head">
        <button className={"play-btn" + (cur && player.playing ? " playing" : "")} onClick={() => player.toggle(src)} aria-label="Play">
          {cur && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="track-meta grow">
          <input className="input title-input" value={name} aria-label="Song name" onChange={(e) => setName(e.target.value)}
            onBlur={() => name.trim() && name !== song.name && act(() => vocalsApi.patch(song.id, { name }))} />
          <div className="muted small">
            {fmtTime(song.duration)}{song.from_video ? " · from a video" : ""}
            {done && ` · ${song.quality === "best" ? "Best" : "Fast"} quality, took ${fmtTime(song.seconds || 0)}`}
          </div>
        </div>
        <button className="cover-thumb" onClick={() => coverInput.current?.click()} title="Cover art for MP3/FLAC downloads">
          {song.has_cover ? <img src={vocalsApi.coverUrl(song.id, song.updated)} alt="Cover" /> : <span>+ cover</span>}
        </button>
        <input ref={coverInput} type="file" hidden accept="image/*"
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) act(() => vocalsApi.cover(song.id, f)); }} />
        <button className="icon-btn danger" aria-label="Delete song" disabled={!done && song.status !== "error"} onClick={async () => {
          if (!confirm(`Delete “${song.name}” and its separated files?`)) return;
          try {
            await vocalsApi.remove(song.id);
            reload();
          } catch (e: any) {
            setErr(e.message);
          }
        }}>✕</button>
      </div>

      {(song.status === "queued" || song.status === "processing") && (
        <div className="job">
          <div className="job-top">
            <span className="spinner" />
            <span>{!song.job || song.job.status === "queued" ? "Waiting for the song before it" : song.job.message}</span>
            <span className="muted small">{timeLeft(song, speed[song.requested_quality || "best"].ratio)}</span>
            <span className="muted mono">{Math.round((song.job?.progress || 0) * 100)}%</span>
          </div>
          <div className="progress"><span style={{ width: `${Math.max(2, (song.job?.progress || 0) * 100)}%` }} /></div>
        </div>
      )}
      {song.status === "error" && (
        <div className="banner error row">
          <span className="grow">{song.error}</span>
          <button className="btn small" onClick={() => act(() => vocalsApi.separate(song.id, song.requested_quality || undefined))}>Retry</button>
        </div>
      )}

      <div className="seg stem-switch">
        {song.stems.map((k) => (
          <button key={k} className={stem === k ? "on" : ""} onClick={() => pick(k)}>{STEM_LABEL[k]}</button>
        ))}
      </div>
      <Waveform peaks={peaks} duration={song.duration} progress={cur ? player.time : 0} onSeek={(t) => player.play(src, t)}
        height={56} color={STEM_COLOR[stem]} />

      {done && (
        <>
          <div className="row small downloads">
            {(["instrumental", "vocals"] as const).map((k) => (
              <span key={k} className="row tight">
                <b>{STEM_LABEL[k]}</b>
                {(["mp3", "wav", "flac"] as const).map((f) => (
                  <a key={f} className="btn ghost small" href={vocalsApi.downloadUrl(song.id, k, f, song.updated)}>↓ {f.toUpperCase()}</a>
                ))}
              </span>
            ))}
          </div>
          <div className="row small">
            <button className="btn ghost small" onClick={async () => setProjects(projects ? null : await api.projects())}>Use instrumental in Remix</button>
            <button className="btn ghost small" onClick={() => act(() => vocalsApi.separate(song.id, other))}>
              Redo in {other === "best" ? "Best" : "Fast"} quality
            </button>
          </div>
          {projects && (
            <div className="row small">
              Add to:
              <button className="btn small" onClick={async () => go(`#/p/${(await vocalsApi.toRemix(song.id, "instrumental")).project_id}/tracks`)}>New remix project</button>
              {projects.filter((p) => p.tracks < 20).map((p) => (
                <button key={p.id} className="btn ghost small" onClick={async () => go(`#/p/${(await vocalsApi.toRemix(song.id, "instrumental", p.id)).project_id}/tracks`)}>{p.name}</button>
              ))}
            </div>
          )}
        </>
      )}
      {err && <div className="banner error">{err}</div>}
    </div>
  );
}
