import { useEffect, useState } from "react";
import { api, beatApi } from "../api";
import { RunListPanel } from "./RunList";
import type { BeatListItem, ProjectListItem } from "../types";

export function Dashboard({ go }: { go: (hash: string) => void }) {
  const [projects, setProjects] = useState<ProjectListItem[] | null>(null);
  const [beats, setBeats] = useState<BeatListItem[] | null>(null);
  const [beatName, setBeatName] = useState("");
  const [remixName, setRemixName] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    api.projects().then(setProjects).catch((e) => setErr(String(e.message || e)));
    beatApi.list().then(setBeats).catch((e) => setErr(String(e.message || e)));
  };
  useEffect(load, []);

  const openBeat = (id: string) => go(`#/beats/${id}`);
  const newBeat = async () => {
    try {
      go(`#/beats/${(await beatApi.create(beatName || "Untitled beat")).id}`);
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const newRemix = async () => {
    try {
      go(`#/p/${(await api.createProject(remixName || "Untitled remix")).id}/tracks`);
    } catch (e: any) {
      setErr(e.message);
    }
  };

  return (
    <div className="dashboard">
      <section className="tools">
        <div className="tool-card beat-tool">
          <div className="tool-kicker">New</div>
          <h2>Beat Maker</h2>
          <p className="muted">
            Describe a vibe — genre, mood, tempo, instruments, or a reference song — and get brand-new instrumental beats. Listen,
            say what to change, regenerate, download.
          </p>
          <div className="create">
            <input className="input" placeholder="Beat name, e.g. “Late night drive”" value={beatName}
              onChange={(e) => setBeatName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && newBeat()} aria-label="Beat name" />
            <button className="btn primary" onClick={newBeat}>New beat</button>
          </div>
        </div>
        <div className="tool-card edit-tool">
          <div className="tool-kicker">New</div>
          <h2>Editor</h2>
          <p className="muted">
            Add your own instruments on top of a beat (piano, keys, strings, guitar, bass, 808, drums…), place every
            note where you want it, choose how it's played, and export the finished song.
          </p>
          <div className="create">
            <button className="btn primary" onClick={() => go("#/editor")}>Open Editor</button>
          </div>
        </div>
        <div className="tool-card sing-tool">
          <div className="tool-kicker">Vocals</div>
          <h2>Singing Studio</h2>
          <p className="muted">
            Sing over a beat: your take (plus up to 3 background vocals) is put in time, tuned to the beat's key, cleaned of
            way-off notes and mixed into a finished song.
          </p>
          <div className="create">
            <button className="btn primary" onClick={() => go("#/singing")}>Open Singing Studio</button>
          </div>
        </div>
        <div className="tool-card">
          <div className="tool-kicker">Remix</div>
          <h2>Remix</h2>
          <p className="muted">
            Upload 3–20 songs or videos and get one continuous mix: the songs chopped into phrases and blended like a DJ set, 15
            minutes to 2 hours long.
          </p>
          <div className="create">
            <input className="input" placeholder="Project name" value={remixName}
              onChange={(e) => setRemixName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && newRemix()} aria-label="Remix project name" />
            <button className="btn primary" onClick={newRemix}>New remix</button>
          </div>
        </div>
        <div className="tool-card vocal-tool">
          <div className="tool-kicker">On this Mac</div>
          <h2>Vocal Remover</h2>
          <p className="muted">
            Take the singer out of any song or video: get the instrumental, and the vocals on their own. Free, offline, no
            Kaggle.
          </p>
          <div className="create">
            <button className="btn primary" onClick={() => go("#/vocals")}>Open Vocal Remover</button>
          </div>
        </div>
        <div className="tool-card clean-tool">
          <div className="tool-kicker">On this Mac</div>
          <h2>Clean Up</h2>
          <p className="muted">
            Fix the vocal on a finished song: voice cracks, choppy dropouts, clicks, a jumpy auto-tune and harsh “s”
            sounds. The music stays exactly as it is.
          </p>
          <div className="create">
            <button className="btn primary" onClick={() => go("#/cleanup")}>Open Clean Up</button>
          </div>
        </div>
        <div className="tool-card album-tool">
          <div className="tool-kicker">Release</div>
          <h2>Distribution</h2>
          <p className="muted">
            Put your beats together as an album: smooth cuts to varied lengths, the best running order, cover art and an
            upload kit for RouteNote → Spotify.
          </p>
          <div className="create">
            <button className="btn primary" onClick={() => go("#/albums")}>Open Distribution</button>
          </div>
        </div>
      </section>
      {err && <div className="banner error">{err}</div>}
      <RunListPanel go={go} />
      <section>
        <h2 className="section-title">Your beats</h2>
        {beats === null ? <p className="muted">Loading…</p> : beats.length === 0 ? <p className="muted">No beats yet.</p> : (
          <div className="project-grid">
            {beats.map((b) => (
              <div key={b.id} className="card project-card">
                <button className="project-open" onClick={() => openBeat(b.id)}>
                  <span className="project-name">{b.name}</span>
                  <span className="muted small">{b.genres.join(", ") || "—"} · {b.versions} version{b.versions === 1 ? "" : "s"}</span>
                  <span className="muted small">Updated {new Date((b.updated || b.created) * 1000).toLocaleString()}</span>
                </button>
                <button className="btn ghost small danger" onClick={async () => {
                  if (!confirm(`Delete “${b.name}” and all its versions?`)) return;
                  await beatApi.remove(b.id);
                  load();
                }}>Delete</button>
              </div>
            ))}
          </div>
        )}
      </section>
      <section>
        <h2 className="section-title">Your remixes</h2>
        {projects === null ? <p className="muted">Loading…</p> : projects.length === 0 ? <p className="muted">No remix projects yet.</p> : (
          <div className="project-grid">
            {projects.map((p) => (
              <div key={p.id} className="card project-card">
                <button className="project-open" onClick={() => go(`#/p/${p.id}/tracks`)}>
                  <span className="project-name">{p.name}</span>
                  <span className="muted small">
                    {p.tracks} recording{p.tracks === 1 ? "" : "s"} · {p.duration_min} min target · {p.renders} render{p.renders === 1 ? "" : "s"}
                  </span>
                  <span className="muted small">Updated {new Date((p.updated || p.created) * 1000).toLocaleString()}</span>
                </button>
                <button className="btn ghost small danger" onClick={async () => {
                  if (!confirm(`Delete “${p.name}” and all its files?`)) return;
                  await api.deleteProject(p.id);
                  load();
                }}>Delete</button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
