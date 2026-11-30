import { useEffect, useState } from "react";
import { api } from "../api";
import type { Compatibility } from "../types";
import { fmtTime, pct, scoreClass } from "../util";
import type { StepProps } from "./ProjectView";

export function CompatStep({ project, go }: StepProps) {
  const [data, setData] = useState<Compatibility | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<[number, number] | null>(null);
  const analysed = project.tracks.length > 0 && project.tracks.every((t) => t.analysis_status === "done");

  useEffect(() => {
    if (!analysed) return;
    api.compatibility(project.id).then(setData).catch((e) => setErr(e.message));
  }, [project.id, analysed, project.updated]);

  const short = (tid: string) => {
    const t = project.tracks.find((x) => x.id === tid);
    return t ? t.filename.replace(/\.[^.]+$/, "") : tid;
  };
  const secLabel = (sid: string) => {
    const [tid] = sid.split(":");
    const t = project.tracks.find((x) => x.id === tid);
    const s = t?.analysis?.sections.find((x) => x.id === sid);
    return s ? `${short(tid)} ${fmtTime(s.start)}–${fmtTime(s.end)}` : sid;
  };

  if (!analysed) return <div className="banner info">Analyse the recordings first.</div>;
  if (err) return <div className="banner error">{err}</div>;
  if (!data) return <p className="muted">Computing compatibility…</p>;
  const m = data.tracks;
  const cell = sel ? m.matrix[sel[0]][sel[1]] : null;
  const good = data.section_pairs.filter((p) => !p.avoid).slice(0, 14);
  const avoid = data.section_pairs.filter((p) => p.avoid).slice(0, 8);

  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Musical compatibility</h2>
          <p className="muted">
            Scores compare what actually sounds where one passage ends and another begins: key relationship and junction
            harmony, tempo and rhythmic density, timbre, and energy/atmosphere. Read rows as “from”, columns as “to”.
          </p>
        </div>
        <button className="btn primary" onClick={() => go("plan")}>
          Continue to plan →
        </button>
      </header>
      <div className="compat-layout">
        <div className="card">
          <h3>Recording to recording</h3>
          <div className="table-wrap">
            <table className="matrix">
              <thead>
                <tr>
                  <th></th>
                  {m.tracks.map((t) => (
                    <th key={t} title={short(t)}>
                      <span className="vertical">{short(t)}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {m.tracks.map((ta, i) => (
                  <tr key={ta}>
                    <th className="row-head" title={short(ta)}>{short(ta)}</th>
                    {m.tracks.map((tb, j) => {
                      const c = m.matrix[i][j];
                      return (
                        <td key={tb}>
                          {i === j ? (
                            <span className="cell self">—</span>
                          ) : (
                            <button
                              className={"cell " + scoreClass(c.score) + (sel && sel[0] === i && sel[1] === j ? " sel" : "")}
                              style={{ ["--v" as any]: c.score }}
                              onClick={() => setSel([i, j])}
                              aria-label={`${short(ta)} to ${short(tb)}: ${pct(c.score)}`}
                            >
                              {Math.round(c.score * 100)}
                            </button>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">{m.method}.</p>
        </div>
        <div className="card">
          <h3>Breakdown</h3>
          {cell && sel ? (
            <>
              <p>
                <b>{short(m.tracks[sel[0]])}</b> → <b>{short(m.tracks[sel[1]])}</b>
              </p>
              <Bars v={cell as any} />
              <p className="muted small">{cell.key_relation}</p>
              <p className="muted small">Best single section pair: {pct(cell.best)}</p>
            </>
          ) : (
            <p className="muted">Select a cell to see what the score is made of.</p>
          )}
        </div>
      </div>
      <div className="compat-layout">
        <div className="card">
          <h3>Strongest section transitions</h3>
          <ul className="pair-list">
            {good.map((p, i) => (
              <li key={i}>
                <span className={"score-pill " + scoreClass(p.score)}>{Math.round(p.score * 100)}</span>
                <span>
                  {secLabel(p.from)} → {secLabel(p.to)}
                  <span className="muted small"> · {p.notes.slice(0, 2).join(" · ")}{p.beat_sync ? " · beat-sync" : ""}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div className="card">
          <h3>Pairs the planner avoids</h3>
          <p className="muted small">When such passages must meet, the planner inserts an atmospheric bridge instead of crossfading.</p>
          <ul className="pair-list">
            {avoid.map((p, i) => (
              <li key={i}>
                <span className={"score-pill " + scoreClass(p.score)}>{Math.round(p.score * 100)}</span>
                <span>
                  {secLabel(p.from)} → {secLabel(p.to)}
                  <span className="muted small"> · {p.notes.slice(0, 2).join(" · ")}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}

function Bars({ v }: { v: Record<string, number> }) {
  const rows: [string, string][] = [
    ["score", "Overall"],
    ["harmonic", "Harmonic"],
    ["rhythmic", "Rhythmic"],
    ["timbral", "Timbre / instrumentation"],
    ["atmospheric", "Atmosphere / energy"],
  ];
  return (
    <div className="bars">
      {rows.map(([k, l]) => (
        <div key={k} className="bar-row">
          <span>{l}</span>
          <span className="bar">
            <span className={scoreClass(v[k])} style={{ width: pct(v[k]) }} />
          </span>
          <span className="mono small">{pct(v[k])}</span>
        </div>
      ))}
    </div>
  );
}
