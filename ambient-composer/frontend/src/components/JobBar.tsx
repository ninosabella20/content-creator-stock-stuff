import type { Job } from "../types";

export function JobBar({ job }: { job: Job }) {
  if (job.status === "done") return null;
  if (job.status === "error")
    return (
      <div className="banner error">
        {job.type === "render" ? "Rendering" : job.type === "generate" ? "Generating" : "Analysis"} failed: {job.error}
      </div>
    );
  return (
    <div className="job card">
      <div className="job-top">
        <span className="spinner" />
        <span>{job.message || "Working…"}</span>
        <span className="muted mono">{Math.round(job.progress * 100)}%</span>
      </div>
      <div className="progress">
        <span style={{ width: `${Math.max(2, job.progress * 100)}%` }} />
      </div>
    </div>
  );
}
