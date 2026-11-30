import { useEffect, useState } from "react";
import { api } from "../api";
import type { ProjectListItem } from "../types";

export function Dashboard({ go }: { go: (pid: string | null, step?: string) => void }) {
  const [items, setItems] = useState<ProjectListItem[] | null>(null);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const load = () =>
    api
      .projects()
      .then(setItems)
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);

  const create = async () => {
    try {
      const p = await api.createProject(name || "Untitled soundtrack");
      go(p.id, "tracks");
    } catch (e: any) {
      setErr(e.message);
    }
  };

  return (
    <div className="dashboard">
      <section className="hero">
        <h1>Recompose a soundtrack into one long, continuous journey.</h1>
        <p className="lede">
          Upload three to seven cues from the same film, series or game. The composer studies their keys, tempi,
          themes and atmosphere, plans an arc with returning themes and seamless transitions, and renders a
          continuous piece of up to two hours.
        </p>
        <div className="create">
          <input
            className="input"
            placeholder="Project name, e.g. “Northern Lights — score”"
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && create()}
            aria-label="Project name"
          />
          <button className="btn primary" onClick={create}>
            New project
          </button>
        </div>
        <ol className="how">
          <li><b>Upload</b> 3–7 recordings</li>
          <li><b>Analyse</b> key, tempo, sections, themes</li>
          <li><b>Plan</b> review and edit the arrangement</li>
          <li><b>Generate</b> listen and export WAV / MP3</li>
        </ol>
      </section>
      {err && <div className="banner error">{err}</div>}
      <section>
        <h2 className="section-title">Projects</h2>
        {items === null ? (
          <p className="muted">Loading…</p>
        ) : items.length === 0 ? (
          <p className="muted">No projects yet.</p>
        ) : (
          <div className="project-grid">
            {items.map((p) => (
              <div key={p.id} className="card project-card">
                <button className="project-open" onClick={() => go(p.id, "tracks")}>
                  <span className="project-name">{p.name}</span>
                  <span className="muted small">
                    {p.tracks} recording{p.tracks === 1 ? "" : "s"} · {p.duration_min} min target ·{" "}
                    {p.renders} render{p.renders === 1 ? "" : "s"}
                  </span>
                  <span className="muted small">Updated {new Date((p.updated || p.created) * 1000).toLocaleString()}</span>
                </button>
                <button
                  className="btn ghost small danger"
                  onClick={async () => {
                    if (!confirm(`Delete “${p.name}” and all its files?`)) return;
                    await api.deleteProject(p.id);
                    load();
                  }}
                >
                  Delete
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
