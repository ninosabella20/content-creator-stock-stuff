import { useEffect, useMemo, useState } from "react";
import { api, urls } from "../api";
import { usePlayer } from "../player";
import type { Block, Plan, Section, Settings } from "../types";
import { fmtTime, KIND_LABEL, pct, ROLE_LABEL, scoreClass, TECH_LABEL, trackColor } from "../util";
import type { StepProps } from "./ProjectView";
import { SettingsPanel } from "./SettingsPanel";

export const KIND_COLOR: Record<string, string> = {
  original: "#7aa2f7",
  extended: "#9ece6a",
  variation: "#e0af68",
  texture: "#a98bd6",
  bridge: "#f7768e",
  ai_extension: "#2ac3de",
};

export function PlanStep({ project, setProject, refresh, go }: StepProps) {
  const [settings, setSettings] = useState<Settings>(project.settings);
  const [draft, setDraft] = useState<Block[] | null>(project.plan?.blocks ?? null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const plan = project.plan;
  const analysed = project.tracks.length > 0 && project.tracks.every((t) => t.analysis_status === "done");

  useEffect(() => {
    setDraft(project.plan?.blocks ?? null);
    setDirty(false);
  }, [project.plan]);

  const sections = useMemo(() => {
    const out: (Section & { trackName: string; trackIndex: number })[] = [];
    project.tracks.forEach((t, i) =>
      t.analysis?.sections.forEach((s) => out.push({ ...s, trackName: t.filename.replace(/\.[^.]+$/, ""), trackIndex: i })),
    );
    return out;
  }, [project.tracks]);
  const trackIndex = (tid: string) => project.tracks.findIndex((t) => t.id === tid);
  const trackName = (tid: string) => project.tracks.find((t) => t.id === tid)?.filename.replace(/\.[^.]+$/, "") ?? tid;

  const run = async (label: string, fn: () => Promise<Plan | void>) => {
    setBusy(label);
    setErr(null);
    try {
      await fn();
      await refresh();
    } catch (e: any) {
      setErr(e.message);
    }
    setBusy(null);
  };
  const generate = (seed?: number) =>
    run("Planning the composition…", async () => {
      const s = { ...settings, seed: seed ?? settings.seed };
      setSettings(s);
      await api.plan(project.id, s);
    });
  const apply = (fit = false) => run(fit ? "Fitting to target length…" : "Recomputing transitions…", () => api.editPlan(project.id, draft || [], fit));

  const edit = (fn: (b: Block[]) => Block[]) => {
    setDraft((d) => (d ? fn(d.filter((b) => b.kind !== "bridge")) : d));
    setDirty(true);
  };

  if (!analysed) return <div className="banner info">Analyse the recordings first.</div>;

  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Composition plan</h2>
          <p className="muted">
            Choose the overall character, generate a plan, then review it: every passage, its source timestamps, and why
            each transition technique was chosen. Edit freely — transitions are recomputed for new neighbours.
          </p>
        </div>
        <div className="row">
          {plan && !dirty && !project.plan_approved && (
            <button className="btn primary" onClick={() => run("Approving…", async () => setProject(await api.approve(project.id)))}>
              Approve plan
            </button>
          )}
          {plan && project.plan_approved && !dirty && (
            <button className="btn primary" onClick={() => go("generate")}>
              Generate composition →
            </button>
          )}
        </div>
      </header>

      <SettingsPanel
        settings={settings}
        tracks={project.tracks}
        providers={project.providers}
        onChange={setSettings}
        onGenerate={() => generate()}
        busy={!!busy}
        hasPlan={!!plan}
      />
      {busy && (
        <div className="banner info">
          <span className="spinner" /> {busy}
        </div>
      )}
      {err && <div className="banner error">{err}</div>}

      {plan && draft && (
        <>
          <PlanOverview plan={plan} draft={draft} dirty={dirty} trackIndex={trackIndex} selected={selected} onSelect={setSelected} />
          {plan.summary.warnings.map((w, i) => (
            <div key={i} className="banner warn">
              {w}
            </div>
          ))}
          <div className="card plan-toolbar">
            <span>
              {dirty ? (
                <b className="warn-text">Unsaved edits</b>
              ) : project.plan_approved ? (
                <b className="ok-text">Approved</b>
              ) : (
                <b>Draft — review, then approve</b>
              )}
              <span className="muted small">
                {" "}
                · {fmtTime(plan.total_duration)} of {fmtTime(plan.target_duration)} · {plan.blocks.length} passages
              </span>
            </span>
            <span className="row">
              <button className="btn ghost small" disabled={!!busy} onClick={() => generate(Math.floor(Math.random() * 1e6))}>
                Regenerate variant
              </button>
              {dirty && (
                <>
                  <button className="btn ghost small" onClick={() => { setDraft(plan.blocks); setDirty(false); }}>
                    Discard edits
                  </button>
                  <button className="btn small" onClick={() => apply(false)}>
                    Apply edits
                  </button>
                </>
              )}
              {Math.abs(plan.total_duration - plan.target_duration) > 1 && !dirty && (
                <button className="btn small" onClick={() => apply(true)}>
                  Fit to {fmtTime(plan.target_duration)}
                </button>
              )}
            </span>
          </div>
          <div className="block-list">
            {draft.map((b, i) => (
              <BlockRow
                key={b.id}
                b={b}
                i={i}
                n={draft.length}
                pid={project.id}
                planId={plan.id + (plan.edited ? "e" : "") + plan.total_duration}
                dirty={dirty}
                remix={plan.settings.mode !== "ambient"}
                selected={selected === b.id}
                onSelect={() => setSelected(b.id)}
                trackName={trackName}
                trackIndex={trackIndex}
                sections={sections}
                themeName={(id) => project.themes.find((t) => t.id === id)?.name}
                edit={edit}
              />
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function PlanOverview({ plan, draft, dirty, trackIndex, selected, onSelect }: {
  plan: Plan; draft: Block[]; dirty: boolean; trackIndex: (t: string) => number; selected: string | null; onSelect: (id: string) => void;
}) {
  const T = plan.total_duration;
  const s = plan.summary;
  const blocks = dirty ? plan.blocks : draft;
  const W = 1000;
  const energyPath = blocks.map((b, i) => `${i ? "L" : "M"}${((b.start + b.duration / 2) / T) * W},${60 - b.energy * 55}`).join(" ");
  const targetPath = plan.acts
    .map((a, i) => `${i ? "L" : "M"}${(a.start / T) * W},${60 - a.energy[0] * 55} L${(a.end / T) * W},${60 - a.energy[1] * 55}`)
    .join(" ");
  return (
    <div className="card overview">
      <div className="acts">
        {plan.acts.map((a) => (
          <div key={a.kind + a.start} className="act" style={{ left: `${(a.start / T) * 100}%`, width: `${((a.end - a.start) / T) * 100}%` }}>
            <span>{a.name}</span>
            <span className="muted small">{fmtTime(a.start)}</span>
          </div>
        ))}
      </div>
      <div className="timeline">
        {blocks.map((b) => (
          <button
            key={b.id}
            className={"tl-block" + (selected === b.id ? " sel" : "")}
            style={{
              left: `${(b.start / T) * 100}%`,
              width: `${(b.duration / T) * 100}%`,
              background: KIND_COLOR[b.kind],
              borderBottomColor: trackColor(trackIndex(b.track_id)),
            }}
            title={`${fmtTime(b.start)} · ${b.label} · ${b.description}`}
            onClick={() => {
              onSelect(b.id);
              document.getElementById("blk-" + b.id)?.scrollIntoView({ behavior: "smooth", block: "center" });
            }}
          />
        ))}
        {s.theme_appearances.map((a, i) => (
          <span key={i} className="tl-theme" style={{ left: `${(a.time / T) * 100}%` }} title={`${a.theme} at ${fmtTime(a.time)}`}>
            {a.theme.replace("Theme ", "")}
          </span>
        ))}
      </div>
      <svg viewBox={`0 0 ${W} 62`} preserveAspectRatio="none" className="energy-svg" aria-label="Energy arc">
        <path d={targetPath} className="target" />
        <path d={energyPath} className="actual" />
      </svg>
      <div className="legend small">
        {Object.entries(KIND_COLOR).filter(([k]) => s.minutes_by_kind[k]).map(([k, c]) => (
          <span key={k}>
            <i style={{ background: c }} /> {plan.settings.full_songs && k === "original" ? "Full songs" : KIND_LABEL[k]} {s.minutes_by_kind[k].toFixed(1)} min
          </span>
        ))}
        <span><i className="line target" /> target energy</span>
        <span><i className="line actual" /> planned energy</span>
      </div>
      <div className="summary-grid">
        <div>
          <div className="fact-label">Original material</div>
          <div className="fact-value">{pct(s.original_share)}</div>
          <div className="fact-note">original + seamlessly extended passages</div>
        </div>
        <div>
          <div className="fact-label">Transitions</div>
          <div className="fact-value">{s.mean_transition_score != null ? pct(s.mean_transition_score) : "–"}</div>
          <div className="fact-note">mean compatibility at edits (lowest {pct(s.min_transition_score)})</div>
        </div>
        <div>
          <div className="fact-label">Theme returns</div>
          <div className="fact-value">{s.theme_appearances.length}</div>
          <div className="fact-note">{Array.from(new Set(s.theme_appearances.map((a) => a.theme))).join(", ") || "no recurring theme found"}</div>
        </div>
        <div>
          <div className="fact-label">Most reused passage</div>
          <div className="fact-value">×{s.max_section_repeats}</div>
          <div className="fact-note">repeats are varied or recontextualised</div>
        </div>
      </div>
      <div className="muted small">
        Techniques: {Object.entries(s.transitions).map(([k, v]) => `${TECH_LABEL[k] ?? k} ×${v}`).join(" · ")}
      </div>
    </div>
  );
}

function BlockRow(props: {
  b: Block; i: number; n: number; pid: string; planId: string; dirty: boolean; selected: boolean; onSelect: () => void;
  remix: boolean;
  trackName: (t: string) => string; trackIndex: (t: string) => number;
  sections: (Section & { trackName: string; trackIndex: number })[];
  themeName: (id?: string | null) => string | undefined;
  edit: (fn: (b: Block[]) => Block[]) => void;
}) {
  const { b, i, edit } = props;
  const player = usePlayer();
  const tr = b.transition_in;
  const isBridge = b.kind === "bridge";
  const sec = props.sections.find((s) => s.id === b.section_id);
  const prevSrc = urls.transitionPreview(props.pid, b.id, props.planId);
  const playingPrev = player.isCurrent(prevSrc) && player.playing;
  const update = (patch: Partial<Block>) => edit((bs) => bs.map((x) => (x.id === b.id ? { ...x, ...patch } : x)));
  const moveBy = (d: number) =>
    edit((bs) => {
      const k = bs.findIndex((x) => x.id === b.id);
      const j = k + d;
      if (j < 0 || j >= bs.length) return bs;
      const c = [...bs];
      [c[k], c[j]] = [c[j], c[k]];
      return c;
    });
  const th = props.themeName(b.theme_id);

  return (
    <div
      id={"blk-" + b.id}
      className={"card block-row" + (props.selected ? " sel" : "") + (isBridge ? " bridge" : "")}
      onClick={props.onSelect}
      draggable={!isBridge}
      onDragStart={(e) => e.dataTransfer.setData("text/block", b.id)}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        const id = e.dataTransfer.getData("text/block");
        if (!id || id === b.id) return;
        edit((bs) => {
          const from = bs.findIndex((x) => x.id === id);
          const c = [...bs];
          const [x] = c.splice(from, 1);
          const to = c.findIndex((y) => y.id === b.id);
          c.splice(to, 0, x);
          return c;
        });
      }}
    >
      {i > 0 && (
        <div className="transition-line">
          <span className={"tech-pill " + scoreClass(tr.score)}>{TECH_LABEL[tr.technique] ?? tr.technique}</span>
          <span className="muted small">
            {tr.duration > 0 ? `${tr.duration.toFixed(1)} s · ` : ""}
            {tr.score != null ? `compatibility ${pct(tr.score)} · ` : ""}
            {tr.reason}
            {tr.notes?.length ? ` — ${tr.notes.slice(0, 3).join("; ")}` : ""}
          </span>
          {!props.dirty && (
            <button
              className="btn ghost tiny"
              onClick={(e) => {
                e.stopPropagation();
                playingPrev ? player.pause() : player.play(prevSrc);
              }}
              title="Render and play ~24 s around this transition"
            >
              {playingPrev ? "❚❚ Stop" : "▶ Preview transition"}
            </button>
          )}
        </div>
      )}
      <div className="block-main">
        <span className="kind-bar" style={{ background: KIND_COLOR[b.kind] }} />
        <div className="block-time mono">
          <div>{fmtTime(b.start)}</div>
          <div className="muted small">{fmtTime(b.duration)}</div>
        </div>
        <div className="block-info">
          <div className="block-title">
            <span className="kind-tag" style={{ color: KIND_COLOR[b.kind] }}>{b.full_song ? b.label : KIND_LABEL[b.kind]}</span>
            <span className="track-dot" style={{ background: trackColor(props.trackIndex(b.track_id)) }} />
            <b>{props.trackName(b.track_id)}</b>
            <span className="mono small">{fmtTime(b.src_start)}–{fmtTime(b.src_end)}</span>
            {b.role && !isBridge && <span className="muted small">{ROLE_LABEL[b.role] ?? b.role}</span>}
            {th && <span className="theme-chip small">{th}</span>}
            <span className="muted small act-tag">{b.act}</span>
          </div>
          <div className="muted small">{b.description}</div>
        </div>
        {!isBridge && (
          <div className="block-edit" onClick={(e) => e.stopPropagation()}>
            {!b.full_song && <>
            <select
              className="select small"
              value={b.kind}
              aria-label="Treatment"
              onChange={(e) => {
                const kind = e.target.value as Block["kind"];
                update({ kind, duration: kind === "texture" ? Math.max(60, b.duration) : b.duration });
              }}
            >
              <option value="original">Original</option>
              <option value="variation">{props.remix ? "Reprise (filter build)" : "Varied reprise"}</option>
              {!props.remix && <option value="texture">Ambient texture</option>}
              {sec?.loop?.usable && <option value="extended">{props.remix ? "Loop" : "Extended"}</option>}
            </select>
            <select
              className="select small"
              value={b.section_id}
              aria-label="Source section"
              onChange={(e) => update({ section_id: e.target.value, passage_id: undefined, src_start: undefined as any, src_end: undefined as any })}
            >
              {props.sections.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.trackName} {fmtTime(s.start)}–{fmtTime(s.end)} · {ROLE_LABEL[s.role] ?? s.role}
                </option>
              ))}
            </select>
            {b.kind === "texture" ? (
              <label className="small">
                length{" "}
                <input className="input num" type="number" min={20} max={600} step={5} value={Math.round(b.duration)}
                  onChange={(e) => update({ duration: Number(e.target.value) })} /> s
              </label>
            ) : (b.kind === "original" || b.kind === "variation") ? (
              <label className="small">
                trim{" "}
                <input className="input num" type="number" step={1} value={Math.round(b.src_start)}
                  onChange={(e) => update({ src_start: Number(e.target.value) })} aria-label="Start (s)" />
                –
                <input className="input num" type="number" step={1} value={Math.round(b.src_end)}
                  onChange={(e) => update({ src_end: Number(e.target.value) })} aria-label="End (s)" /> s
              </label>
            ) : null}
            </>}
            <span className="row tight">
              <button className="icon-btn" onClick={() => moveBy(-1)} aria-label="Move earlier">↑</button>
              <button className="icon-btn" onClick={() => moveBy(1)} aria-label="Move later">↓</button>
              <button className="icon-btn danger" onClick={() => edit((bs) => bs.filter((x) => x.id !== b.id))} aria-label="Remove">✕</button>
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
