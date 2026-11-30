import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Project } from "../types";
import { AnalysisStep } from "./AnalysisStep";
import { CompatStep } from "./CompatStep";
import { GenerateStep } from "./GenerateStep";
import { PlanStep } from "./PlanStep";
import { TracksStep } from "./TracksStep";

const STEPS = [
  { id: "tracks", label: "Recordings", hint: "Upload & manage" },
  { id: "analysis", label: "Analysis", hint: "Musical characteristics" },
  { id: "compat", label: "Compatibility", hint: "What fits together" },
  { id: "plan", label: "Composition plan", hint: "Settings & arrangement" },
  { id: "generate", label: "Listen & export", hint: "Render, play, download" },
];

export interface StepProps {
  project: Project;
  setProject: (p: Project) => void;
  refresh: () => Promise<void>;
  go: (step: string) => void;
}

export function ProjectView({ pid, step, go }: { pid: string; step: string; go: (pid: string | null, step?: string) => void }) {
  const [project, setProject] = useState<Project | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [editingName, setEditingName] = useState(false);
  const timer = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    try {
      setProject(await api.project(pid));
      setErr(null);
    } catch (e: any) {
      setErr(e.message);
    }
  }, [pid]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // poll while any job is running
  const busy = project && Object.values(project.jobs || {}).some((j) => j.status === "queued" || j.status === "running");
  useEffect(() => {
    if (!busy) return;
    timer.current = window.setInterval(refresh, 1500);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [busy, refresh]);

  if (err && !project) return <div className="banner error">{err}</div>;
  if (!project) return <p className="muted">Loading project…</p>;

  const analysed = project.tracks.length > 0 && project.tracks.every((t) => t.analysis_status === "done") && project.themes !== undefined;
  const status: Record<string, string> = {
    tracks: `${project.tracks.length}/${project.limits.max_tracks}`,
    analysis: analysed ? "done" : project.jobs.analysis?.status === "running" ? "running" : "",
    compat: analysed ? "ready" : "",
    plan: project.plan ? (project.plan_approved ? "approved" : "draft") : "",
    generate: project.renders.some((r) => r.status === "done") ? `${project.renders.filter((r) => r.status === "done").length}` : "",
  };
  const props: StepProps = { project, setProject, refresh, go: (s) => go(pid, s) };

  return (
    <div className="project">
      <aside className="steps" aria-label="Workflow">
        <div className="project-title">
          {editingName ? (
            <input
              className="input"
              autoFocus
              defaultValue={project.name}
              onBlur={async (e) => {
                setEditingName(false);
                if (e.target.value && e.target.value !== project.name)
                  setProject(await api.patchProject(pid, { name: e.target.value }));
              }}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
            />
          ) : (
            <button className="title-btn" onClick={() => setEditingName(true)} title="Rename">
              {project.name}
            </button>
          )}
        </div>
        <nav>
          {STEPS.map((s, i) => (
            <button key={s.id} className={"step" + (step === s.id ? " active" : "")} onClick={() => go(pid, s.id)}>
              <span className="step-num">{i + 1}</span>
              <span className="step-text">
                <span>{s.label}</span>
                <span className="step-hint">{s.hint}</span>
              </span>
              {status[s.id] && <span className={"step-badge " + status[s.id]}>{status[s.id]}</span>}
            </button>
          ))}
        </nav>
      </aside>
      <section className="step-body">
        {err && <div className="banner error">{err}</div>}
        {step === "tracks" && <TracksStep {...props} />}
        {step === "analysis" && <AnalysisStep {...props} />}
        {step === "compat" && <CompatStep {...props} />}
        {step === "plan" && <PlanStep {...props} />}
        {step === "generate" && <GenerateStep {...props} />}
      </section>
    </div>
  );
}
