import { useEffect, useState } from "react";
import { api, urls } from "../api";
import { usePlayer } from "../player";
import type { Track } from "../types";
import { confWord, fmtTime, pct, ROLE_LABEL, trackColor } from "../util";
import { JobBar } from "./JobBar";
import type { StepProps } from "./ProjectView";
import { Waveform } from "./Waveform";

export const ROLE_COLOR: Record<string, string> = {
  intro: "#9ccfd8",
  theme: "#c4a7e7",
  development: "#88c0d0",
  climax: "#eb6f92",
  atmospheric: "#6e6a86",
  ending: "#f6c177",
};

export function AnalysisStep({ project, setProject, refresh, go }: StepProps) {
  const job = project.jobs.analysis;
  const running = job && (job.status === "running" || job.status === "queued");
  const done = project.tracks.length > 0 && project.tracks.every((t) => t.analysis_status === "done");
  const [err, setErr] = useState<string | null>(null);
  const listener = project.providers.find((p) => p.kind === "listener");
  const nameOf = (tid: string) => project.tracks.find((t) => t.id === tid)?.filename ?? tid;

  const start = async (force = false) => {
    setErr(null);
    try {
      await api.analyze(project.id, force);
      await refresh();
    } catch (e: any) {
      setErr(e.message);
    }
  };

  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Musical analysis</h2>
          <p className="muted">
            Tempo, key, harmony, structure, energy and recurring themes are measured from the audio. Estimates show
            their confidence; descriptive labels marked <i>heuristic</i> are derived from measurements, not from a
            trained classifier.
          </p>
        </div>
        <div className="row">
          {done && (
            <button className="btn ghost" disabled={!!running} onClick={() => start(true)}>
              Re-analyse
            </button>
          )}
          {!done && (
            <button className="btn primary" disabled={!!running || project.tracks.length < project.limits.min_tracks} onClick={() => start(false)}>
              Analyse {project.tracks.length} recordings
            </button>
          )}
          {done && (
            <button className="btn primary" onClick={() => go("compat")}>
              Continue →
            </button>
          )}
        </div>
      </header>
      {listener && (
        <label className={"toggle-row card" + (listener.available ? "" : " disabled")}>
          <input
            type="checkbox"
            checked={project.ai_listening}
            disabled={!listener.available || !!running}
            onChange={async (e) => setProject(await api.patchProject(project.id, { ai_listening: e.target.checked }))}
          />
          <span>
            <b>AI listening (optional)</b> — describe instrumentation and mood with {listener.name}.{" "}
            <span className="muted">
              {listener.available
                ? "A 30-second excerpt of each recording is sent to Google. Results are labelled as AI classification."
                : `Unavailable: ${listener.reason}.`}
            </span>
          </span>
        </label>
      )}
      {err && <div className="banner error">{err}</div>}
      {job && <JobBar job={job} />}

      {project.themes?.length > 0 && (
        <div className="card">
          <h3>Recurring themes</h3>
          <p className="muted small">
            Melodic material that recurs across or within recordings ({project.themes[0].method}). Key and tempo changes
            are allowed; confidence reflects how closely the note intervals match.
          </p>
          <div className="theme-list">
            {project.themes.map((th) => (
              <div key={th.id} className="theme-item">
                <span className="theme-chip">{th.name}</span>
                <span className="muted small">{confWord(th.confidence)} ({pct(th.confidence)})</span>
                <ul>
                  {th.occurrences.map((o, i) => (
                    <li key={i}>
                      {nameOf(o.track_id)} · {fmtTime(o.start)}–{fmtTime(o.end)}{" "}
                      <span className="muted">match {pct(o.score)}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>
      )}
      {done && project.themes?.length === 0 && (
        <div className="banner info">No recurring melodic material was detected with enough confidence. The planner will still balance the recordings.</div>
      )}

      {project.tracks.map((t, i) => (
        <TrackAnalysisCard key={t.id} track={t} index={i} pid={project.id} themes={project.themes} />
      ))}
    </div>
  );
}

function TrackAnalysisCard({ track: t, index, pid, themes }: { track: Track; index: number; pid: string; themes: StepProps["project"]["themes"] }) {
  const a = t.analysis;
  const [peaks, setPeaks] = useState<[number, number][] | null>(null);
  const [open, setOpen] = useState(index === 0);
  const player = usePlayer();
  const src = urls.trackPreview(pid, t.id) + `?v=${t.size}`;
  const current = player.isCurrent(src);
  useEffect(() => {
    api.peaks(pid, t.id).then(setPeaks).catch(() => undefined);
  }, [pid, t.id]);
  if (!a)
    return (
      <div className="card">
        <b>{t.filename}</b> <span className="muted">— {t.analysis_status === "error" ? t.analysis_error : "not analysed yet"}</span>
      </div>
    );
  const regions = a.sections.map((s) => ({ start: s.start, end: s.end, color: ROLE_COLOR[s.role] || "#888" }));
  const themeName = (id?: string) => themes.find((x) => x.id === id)?.name;
  return (
    <div className="card analysis-card">
      <div className="track-head">
        <span className="track-dot" style={{ background: trackColor(index) }} />
        <button className={"play-btn" + (current && player.playing ? " playing" : "")} onClick={() => player.toggle(src)} aria-label="Play">
          {current && player.playing ? "❚❚" : "▶"}
        </button>
        <div className="track-meta">
          <div className="track-name">{t.filename}</div>
          <div className="muted small">{fmtTime(a.duration)} · {a.sections.length} sections</div>
        </div>
        <button className="btn ghost small" onClick={() => setOpen(!open)}>
          {open ? "Hide sections" : "Show sections"}
        </button>
      </div>
      <div className="facts">
        <Fact label="Tempo" value={a.tempo.pulsed ? `${a.tempo.bpm?.toFixed(0)} BPM` : "No clear pulse"} conf={a.tempo.confidence}
          note={a.tempo.pulsed ? `estimated; could also be ${a.tempo.octave_alternatives.join(" or ")} BPM` : "free-time or sustained material"} />
        <Fact label="Key" value={a.key.label} conf={a.key.confidence} note={a.key.alternatives.length ? `alternatives: ${a.key.alternatives.join(", ")}` : "estimated"} />
        <Fact label="Harmony" value={a.chords.summary.slice(0, 4).map((c) => c.numeral || c.chord).join(" – ") || "–"} conf={a.chords.confidence}
          note={a.harmony.description} />
        <Fact label="Timbre" value={a.timbre.primary} conf={a.timbre.confidence} note={`heuristic · ${a.timbre.tags.slice(1).join("; ")}`} />
        <Fact label="Melodic activity" value={pct(a.melodic)} note={`${a.melody_notes} melody notes tracked`} />
        <Fact label="Dynamics" value={`${a.dynamics.toFixed(0)} dB`} note={`average level ${a.loudness_db.toFixed(1)} dBFS`} />
      </div>
      {a.ai_listening && !a.ai_listening.error && (
        <div className="ai-box">
          <span className="ai-badge">AI classification</span>
          <span>
            {a.ai_listening.instrumentation?.map((x) => `${x.name} (${pct(x.confidence)})`).join(", ")}
            {a.ai_listening.mood?.length ? ` · mood: ${a.ai_listening.mood.join(", ")}` : ""}
          </span>
          {a.ai_listening.texture && <div className="muted small">{a.ai_listening.texture}</div>}
          <div className="muted small">{a.ai_listening.model} — may be wrong</div>
        </div>
      )}
      {a.ai_listening?.error && <div className="muted small">AI listening failed: {a.ai_listening.error}</div>}
      <Waveform peaks={peaks} duration={a.duration} regions={regions} progress={current ? player.time : 0}
        onSeek={(s) => player.play(src, s)} height={60} />
      <div className="legend small">
        {Object.entries(ROLE_COLOR).map(([r, c]) => (
          <span key={r}>
            <i style={{ background: c }} /> {ROLE_LABEL[r]}
          </span>
        ))}
      </div>
      {open && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Section</th>
                <th>Energy</th>
                <th>Mood (heuristic)</th>
                <th>Key</th>
                <th>Theme</th>
                <th>Extension</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {a.sections.map((s) => (
                <tr key={s.id}>
                  <td className="mono">{fmtTime(s.start)}–{fmtTime(s.end)}</td>
                  <td>
                    <span className="role-dot" style={{ background: ROLE_COLOR[s.role] }} />
                    {ROLE_LABEL[s.role] || s.role} <span className="muted small">({pct(s.role_confidence)})</span>
                  </td>
                  <td>
                    <span className="meter"><span style={{ width: pct(s.energy) }} /></span>
                  </td>
                  <td>{s.mood.label}</td>
                  <td>{s.key.label}{s.key.label !== "Uncertain" && <span className="muted small"> {pct(s.key.confidence)}</span>}</td>
                  <td>{themeName(s.theme_id) ? <span className="theme-chip small">{themeName(s.theme_id)}</span> : <span className="muted">–</span>}</td>
                  <td className="small">{s.loop?.usable ? `seamless +${fmtTime(s.loop.gain_s)}` : <span className="muted">–</span>}</td>
                  <td>
                    <button className="icon-btn" onClick={() => player.play(src, s.start)} aria-label="Play section">▶</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Fact({ label, value, conf, note }: { label: string; value: string; conf?: number; note?: string }) {
  return (
    <div className="fact">
      <div className="fact-label">{label}</div>
      <div className="fact-value">{value}</div>
      {conf != null && (
        <div className={"conf " + (conf >= 0.7 ? "good" : conf >= 0.4 ? "ok" : "poor")}>
          {confWord(conf)} · {pct(conf)}
        </div>
      )}
      {note && <div className="fact-note">{note}</div>}
    </div>
  );
}
