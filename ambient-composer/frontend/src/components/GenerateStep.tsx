import { useEffect, useMemo, useRef, useState } from "react";
import { api, urls } from "../api";
import { usePlayer } from "../player";
import type { Plan, RenderInfo } from "../types";
import { fmtBytes, fmtTime, KIND_LABEL, TECH_LABEL, trackColor } from "../util";
import { JobBar } from "./JobBar";
import { KIND_COLOR } from "./PlanStep";
import type { StepProps } from "./ProjectView";
import { Waveform } from "./Waveform";

export function GenerateStep({ project, setProject, refresh, go }: StepProps) {
  const job = project.jobs.render;
  const running = job && (job.status === "running" || job.status === "queued");
  const done = project.renders.filter((r) => r.status === "done");
  const [sel, setSel] = useState<string | null>(done[0]?.id ?? null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!sel && done[0]) setSel(done[0].id);
  }, [done.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = async () => {
    setErr(null);
    try {
      await api.render(project.id);
      await refresh();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const current = project.renders.find((r) => r.id === sel && r.status === "done");

  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Listen &amp; export</h2>
          <p className="muted">
            Rendering runs on the server: passages are cut, extended and transformed, transitions are mixed, and the
            result is mastered to a consistent loudness without clipping. A 60-minute piece takes a few minutes.
          </p>
        </div>
        <div className="row">
          {!project.plan_approved && (
            <button className="btn ghost" onClick={() => go("plan")}>
              {project.plan ? "Approve the plan first" : "Create a plan first"}
            </button>
          )}
          <button className="btn primary" disabled={!project.plan_approved || !!running} onClick={start}>
            {done.length ? "Render again" : "Generate composition"}
          </button>
        </div>
      </header>
      {err && <div className="banner error">{err}</div>}
      {job && <JobBar job={job} />}
      {current && <CoverCard project={project} setProject={setProject} />}
      {current && <RenderPlayer pid={project.id} render={current} trackIndex={(t) => project.tracks.findIndex((x) => x.id === t)}
        trackName={(t) => project.tracks.find((x) => x.id === t)?.filename.replace(/\.[^.]+$/, "") ?? t} />}
      {project.renders.length > 0 && (
        <div className="card">
          <h3>Renders</h3>
          <ul className="render-list">
            {project.renders.map((r) => (
              <li key={r.id} className={r.id === sel ? "sel" : ""}>
                <button className="link" disabled={r.status !== "done"} onClick={() => setSel(r.id)}>
                  {new Date(r.created * 1000).toLocaleString()} · {fmtTime(r.duration)}
                </button>
                <span className={"status " + r.status}>{r.status}</span>
                {r.error && <span className="err-text small">{r.error}</span>}
                {r.qa && (
                  <span className="muted small">
                    {r.qa.integrated_lufs} LUFS · peak {r.qa.true_peak_dbtp} dBTP · {r.qa.passed ? "all checks passed" : `${r.qa.issues.length} note(s)`}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function RenderPlayer({ pid, render, trackIndex, trackName }: { pid: string; render: RenderInfo; trackIndex: (t: string) => number; trackName: (t: string) => string }) {
  const player = usePlayer();
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [report, setReport] = useState<Record<string, any> | null>(null);
  const src = urls.renderFile(pid, render.id, "composition.mp3");
  const isCur = player.isCurrent(src);
  const t = isCur ? player.time : 0;
  const D = render.duration;

  useEffect(() => {
    api.renderPeaks(pid, render.id).then(setPeaks).catch(() => setPeaks([]));
    api.renderPlan(pid, render.id).then(setPlan).catch(() => undefined);
    api.renderReport(pid, render.id).then(setReport).catch(() => undefined);
  }, [pid, render.id]);

  const blocks = plan?.blocks ?? [];
  const idx = useMemo(() => {
    let k = 0;
    blocks.forEach((b, i) => {
      if (b.start <= t + 0.05) k = i;
    });
    return k;
  }, [blocks, t]);
  const cur = blocks[idx];
  const jump = (s: number) => player.play(src, Math.max(0, Math.min(D - 0.5, s)));
  const regions = blocks.map((b) => ({ start: b.start, end: b.start + b.duration, color: KIND_COLOR[b.kind] }));
  const qa = report?.qa;

  return (
    <div className="card player">
      <div className="player-head">
        <button className={"play-btn big" + (isCur && player.playing ? " playing" : "")} onClick={() => player.toggle(src)}
          aria-label={isCur && player.playing ? "Pause" : "Play"}>
          {isCur && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="player-now">
          <div className="now-title">
            {cur ? (
              <>
                <span style={{ color: KIND_COLOR[cur.kind] }}>{KIND_LABEL[cur.kind]}</span> · {trackName(cur.track_id)}{" "}
                <span className="muted mono small">{fmtTime(cur.src_start)}–{fmtTime(cur.src_end)}</span>
              </>
            ) : (
              "Composition"
            )}
          </div>
          <div className="muted small">{cur?.act}</div>
        </div>
        <div className="mono time">
          {fmtTime(t)} <span className="muted">/ {fmtTime(D)}</span>
        </div>
      </div>
      <Waveform peaks={peaks} duration={D} progress={t} regions={regions} onSeek={jump} height={84} color="#e9d8ff" />
      <div className="player-controls">
        <button className="icon-btn" onClick={() => blocks[idx - 1] && jump(blocks[idx - 1].start)} aria-label="Previous section">⏮</button>
        <button className="icon-btn" onClick={() => jump(t - 30)} aria-label="Back 30 seconds">−30s</button>
        <button className="icon-btn" onClick={() => jump(t + 30)} aria-label="Forward 30 seconds">+30s</button>
        <button className="icon-btn" onClick={() => blocks[idx + 1] && jump(blocks[idx + 1].start)} aria-label="Next section">⏭</button>
        <label className="volume">
          <span aria-hidden>🔈</span>
          <input type="range" min={0} max={1} step={0.01} value={player.volume} onChange={(e) => player.setVolume(Number(e.target.value))} aria-label="Volume" />
        </label>
        <span className="grow" />
        <a className="btn" href={urls.renderFile(pid, render.id, "composition.wav", true)}>
          Download WAV <span className="muted small">{render.files ? fmtBytes(render.files["composition.wav"]) : ""}</span>
        </a>
        <a className="btn" href={urls.renderFile(pid, render.id, "composition.flac", true)}
          title="Lossless like WAV, about half the size, with cover art and tags (first download takes a moment)">
          Download FLAC <span className="muted small">lossless + cover</span>
        </a>
        <a className="btn" href={urls.renderFile(pid, render.id, "composition.mp3", true)}>
          Download MP3 <span className="muted small">{render.files ? fmtBytes(render.files["composition.mp3"]) : ""} + cover</span>
        </a>
      </div>
      {qa && (
        <div className="qa">
          <span className={qa.passed ? "ok-text" : "warn-text"}>{qa.passed ? "✓ Quality checks passed" : "Quality notes"}</span>
          <span>{qa.integrated_lufs} LUFS integrated</span>
          <span>true peak {qa.true_peak_dbtp} dBTP</span>
          <span>{qa.clipped_samples} clipped samples</span>
          <span>{qa.silence_gaps} gaps</span>
          <span>{fmtTime(qa.duration_s)} exact ({qa.sample_rate / 1000} kHz, {qa.channels === 2 ? "stereo" : qa.channels + " ch"}, WAV {qa.wav_subtype?.replace("PCM_", "")}-bit, MP3 {Math.round(Number(qa.mp3?.bit_rate) / 1000)} kbps)</span>
          {qa.issues?.map((x: string, i: number) => (
            <span key={i} className="warn-text">{x}</span>
          ))}
        </div>
      )}
      <details className="sections-nav" open>
        <summary>Sections ({blocks.length})</summary>
        <ol>
          {blocks.map((b, i) => (
            <li key={b.id} className={i === idx && isCur ? "now" : ""}>
              <button className="link" onClick={() => jump(b.start)}>
                <span className="mono">{fmtTime(b.start)}</span>
                <span className="kind-dot" style={{ background: KIND_COLOR[b.kind] }} />
                <span className="track-dot" style={{ background: trackColor(trackIndex(b.track_id)) }} />
                <span>{b.label}</span>
                <span className="muted small">{trackName(b.track_id)} · {TECH_LABEL[b.transition_in.technique] ?? b.transition_in.technique}</span>
              </button>
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}

function CoverCard({ project, setProject }: { project: StepProps["project"]; setProject: StepProps["setProject"] }) {
  const input = useRef<HTMLInputElement>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const tags = project.tags || {};
  const [title, setTitle] = useState(tags.title || "");
  const [artist, setArtist] = useState(tags.artist || "");
  const [saved, setSaved] = useState(true);

  const upload = async (f?: File) => {
    if (!f) return;
    setErr(null);
    setBusy(true);
    try {
      setProject(await api.uploadCover(project.id, f));
    } catch (e: any) {
      setErr(e.message);
    }
    setBusy(false);
  };
  const saveTags = async () => {
    setProject(await api.patchProject(project.id, { tags: { title, artist } }));
    setSaved(true);
  };

  return (
    <div className="card cover-card">
      <div
        className={"cover-drop" + (drag ? " over" : "")}
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]); }}
        role="button"
        tabIndex={0}
        aria-label="Choose cover art"
        onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
      >
        {project.cover ? (
          <img src={urls.cover(project.id, project.cover.updated)} alt="Cover art" />
        ) : (
          <span className="muted small">{busy ? "Uploading…" : "Drop an image or click"}</span>
        )}
        <input ref={input} type="file" hidden accept="image/*" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
      </div>
      <div className="cover-fields">
        <h3>Cover art &amp; tags</h3>
        <p className="muted small">
          Embedded in MP3 and FLAC downloads (players and file browsers show it). WAV files have no standard place
          for artwork — choose FLAC for lossless audio with a cover. Square images of 1000–3000 px work best.
        </p>
        <div className="row">
          <label className="small grow">
            Title
            <input className="input" value={title} placeholder={project.name} onChange={(e) => { setTitle(e.target.value); setSaved(false); }} />
          </label>
          <label className="small grow">
            Artist
            <input className="input" value={artist} placeholder="optional" onChange={(e) => { setArtist(e.target.value); setSaved(false); }} />
          </label>
        </div>
        <div className="row">
          <button className="btn small" onClick={() => input.current?.click()} disabled={busy}>
            {project.cover ? "Change image" : "Add cover image"}
          </button>
          {project.cover && (
            <button className="btn ghost small danger" onClick={async () => setProject(await api.deleteCover(project.id))}>
              Remove image
            </button>
          )}
          {!saved && <button className="btn small primary" onClick={saveTags}>Save title &amp; artist</button>}
          {project.cover && !project.cover.square && <span className="warn-text small">Not square — some players will crop it.</span>}
        </div>
        {err && <div className="err-text small">{err}</div>}
      </div>
    </div>
  );
}
