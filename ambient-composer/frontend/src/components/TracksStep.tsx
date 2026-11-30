import { useEffect, useRef, useState } from "react";
import { api, urls } from "../api";
import { usePlayer } from "../player";
import type { Track } from "../types";
import { fmtBytes, fmtTime, trackColor } from "../util";
import type { StepProps } from "./ProjectView";
import { Waveform } from "./Waveform";

// Audio or video: for videos only the sound is used. FFmpeg decides what is readable,
// so the picker is a hint, not a filter (drag & drop accepts any file).
const ACCEPT = "audio/*,video/*,.mp3,.wav,.flac,.m4a,.aac,.ogg,.aif,.aiff,.mov,.mp4,.m4v,.mkv,.webm,.avi";

export function TracksStep({ project, setProject, go }: StepProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { tracks, limits } = project;
  const room = limits.max_tracks - tracks.length;

  const upload = async (files: File[]) => {
    if (!files.length) return;
    const list = files.slice(0, room);
    const errs: string[] = [];
    if (files.length > room) errs.push(`Only ${room} more recording(s) fit in a project (max ${limits.max_tracks}).`);
    setBusy(`Uploading and decoding ${list.length} file(s)…`);
    try {
      const r = await api.upload(project.id, list);
      r.results.filter((x) => !x.ok).forEach((x) => errs.push(x.error || `${x.filename}: failed`));
      setProject(r.project);
    } catch (e: any) {
      errs.push(e.message);
    }
    setErrors(errs);
    setBusy(null);
  };

  const move = async (from: number, to: number) => {
    if (to < 0 || to >= tracks.length || from === to) return;
    const ids = tracks.map((t) => t.id);
    const [x] = ids.splice(from, 1);
    ids.splice(to, 0, x);
    setProject(await api.reorder(project.id, ids));
  };

  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Recordings</h2>
          <p className="muted">
            Add {limits.min_tracks}–{limits.max_tracks} recordings from the same soundtrack — audio files (MP3, WAV,
            FLAC, M4A…) or videos (MOV, MP4…); from a video only the sound is used. Order here does not have to be
            musical — the analysis works out how the pieces relate.
          </p>
        </div>
        <button className="btn primary" disabled={tracks.length < limits.min_tracks} onClick={() => go("analysis")}>
          Continue to analysis →
        </button>
      </header>

      {room > 0 && (
        <div
          className={"dropzone" + (drag ? " over" : "")}
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDrag(false);
            upload(Array.from(e.dataTransfer.files));
          }}
          onClick={() => input.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
        >
          <input
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            hidden
            onChange={(e) => {
              upload(Array.from(e.target.files || []));
              e.target.value = "";
            }}
          />
          <div className="drop-icon" aria-hidden>
            ♪
          </div>
          <div>
            <b>Drop recordings here</b> or click to choose files
          </div>
          <div className="muted small">
            {room} of {limits.max_tracks} slots free · audio or video · audio originals are kept unmodified; from
            videos a lossless copy of the sound is kept
          </div>
        </div>
      )}
      {busy && (
        <div className="banner info">
          <span className="spinner" /> {busy}
        </div>
      )}
      {errors.map((e, i) => (
        <div key={i} className="banner error">
          {e}
        </div>
      ))}
      {tracks.length > 0 && tracks.length < limits.min_tracks && (
        <div className="banner warn">Add at least {limits.min_tracks - tracks.length} more recording(s) to continue.</div>
      )}

      <div className="track-list">
        {tracks.map((t, i) => (
          <TrackCard
            key={t.id}
            track={t}
            index={i}
            pid={project.id}
            count={tracks.length}
            onMove={move}
            onRemove={async () => {
              if (!confirm(`Remove “${t.filename}” from the project?`)) return;
              setProject(await api.removeTrack(project.id, t.id));
            }}
            onReplace={async (f) => {
              setBusy(`Replacing ${t.filename}…`);
              try {
                setProject(await api.replaceTrack(project.id, t.id, f));
                setErrors([]);
              } catch (e: any) {
                setErrors([e.message]);
              }
              setBusy(null);
            }}
          />
        ))}
      </div>
    </div>
  );
}

function TrackCard(props: {
  track: Track;
  index: number;
  pid: string;
  count: number;
  onMove: (a: number, b: number) => void;
  onRemove: () => void;
  onReplace: (f: File) => void;
}) {
  const { track: t, index: i, pid, count } = props;
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const player = usePlayer();
  const src = urls.trackPreview(pid, t.id) + `?v=${t.size}`;
  const current = player.isCurrent(src);
  const rep = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.peaks(pid, t.id).then(setPeaks).catch(() => setPeaks([]));
  }, [pid, t.id, t.size]);

  const statusLabel =
    t.analysis_status === "done" ? "Analysed" : t.analysis_status === "running" ? "Analysing…" : t.analysis_status === "error" ? "Analysis failed" : "Not analysed";

  return (
    <div
      className="card track-card"
      draggable
      onDragStart={(e) => e.dataTransfer.setData("text/track-index", String(i))}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        const from = Number(e.dataTransfer.getData("text/track-index"));
        if (!Number.isNaN(from)) props.onMove(from, i);
      }}
    >
      <div className="track-head">
        <span className="drag-handle" title="Drag to reorder" aria-hidden>
          ⋮⋮
        </span>
        <span className="track-dot" style={{ background: trackColor(i) }} />
        <button
          className={"play-btn" + (current && player.playing ? " playing" : "")}
          onClick={() => player.toggle(src)}
          aria-label={current && player.playing ? "Pause" : "Play"}
        >
          {current && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="track-meta">
          <div className="track-name" title={t.filename}>
            {t.filename}
          </div>
          <div className="muted small">
            {t.from_video && <span className="video-tag">sound from video</span>}
            {fmtTime(t.duration)} · {fmtBytes(t.size)} · {t.format?.toUpperCase()} {t.sample_rate / 1000} kHz{" "}
            {t.channels === 1 ? "mono" : "stereo"} · <span className="ok-text">Decoded</span> ·{" "}
            <span className={t.analysis_status === "done" ? "ok-text" : t.analysis_status === "error" ? "err-text" : ""}>
              {statusLabel}
            </span>
            {t.clipped_samples > 100 && <span className="warn-text"> · source contains clipping</span>}
          </div>
        </div>
        <div className="track-actions">
          <button className="icon-btn" disabled={i === 0} onClick={() => props.onMove(i, i - 1)} aria-label="Move up">
            ↑
          </button>
          <button className="icon-btn" disabled={i === count - 1} onClick={() => props.onMove(i, i + 1)} aria-label="Move down">
            ↓
          </button>
          <a className="btn ghost small" href={urls.trackAudio(pid, t.id, "mp3")} title="Download this recording's sound as MP3 (320 kbps)">
            ↓ MP3
          </a>
          <a className="btn ghost small" href={urls.trackAudio(pid, t.id, "wav")} title="Download this recording's sound as lossless WAV">
            ↓ WAV
          </a>
          <button className="btn ghost small" onClick={() => rep.current?.click()}>
            Replace
          </button>
          <input
            ref={rep}
            type="file"
            hidden
            accept={ACCEPT}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) props.onReplace(f);
              e.target.value = "";
            }}
          />
          <button className="btn ghost small danger" onClick={props.onRemove}>
            Remove
          </button>
        </div>
      </div>
      <Waveform
        peaks={peaks}
        duration={t.duration}
        progress={current ? player.time : 0}
        color={trackColor(i)}
        onSeek={(s) => player.play(src, s)}
        height={56}
      />
    </div>
  );
}
