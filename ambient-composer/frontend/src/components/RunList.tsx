import { useCallback, useEffect, useState } from "react";
import { ensureLiveSession, hostName, liveApi, runListApi } from "../api";
import type { LiveSession, RunList } from "../types";
import { fmtTime } from "../util";

/** Builds prepared while no Kaggle GPU is available; one click runs them all back to back. */
export function RunListPanel({ go }: { go: (hash: string) => void }) {
  const [list, setList] = useState<RunList | null>(null);
  const [live, setLive] = useState<LiveSession | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() => {
    runListApi.list().then(setList).catch((e) => setErr(e.message));
  }, []);
  useEffect(load, [load]);

  if (!list) return null;
  const n = list.items.length;
  const active = !!live?.active;
  const host = hostName(live);
  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await runListApi.runAll(active);
      setLive(r);
      setNote(
        `Sent ${r.sent} build${r.sent === 1 ? "" : "s"} to ${hostName(r)}. ` +
          (r.started_now
            ? r.where === "colab"
              ? "In the Colab tab that just opened, open Music Studio Live and press Runtime → Run all. "
              : "In the Kaggle tab that just opened, click Run All (if Kaggle shows a queue for a GPU, it starts by itself). "
            : "") +
          "They run one after another; each beat's page shows its progress and results.",
      );
      load();
    } catch (e: any) {
      setErr(e.message);
    }
    setBusy(false);
  };

  return (
    <section className="stack">
      <h2 className="section-title">Run list</h2>
      <LiveStrip onChange={setLive} context="home" />
      {active && !!live?.queue?.length && (
        <div className="card run-list stack">
          <h3 className="small-title">Running in the {host} session</h3>
          <ol className="run-items">
            {live.queue.map((q) => (
              <li key={q.job_id} className="run-item">
                <button className="link grow" disabled={!q.bid} onClick={() => q.bid && go(`#/beats/${q.bid}`)}>
                  <b>{q.name}</b>
                  <span className="muted small">
                    {" "}· {q.type === "understand" ? "listening to the reference"
                      : `${q.variations ?? "?"} × ${q.duration ? fmtTime(q.duration) : "?"}`}
                  </span>
                </button>
                <span className={"small " + (q.state === "waiting" ? "muted" : "ok-text")}>
                  {q.state === "generating" ? "● making it now" : q.state === "listening" ? "● listening now"
                    : q.state === "downloading" ? "done · downloading" : q.position === 1 ? "up next" : `waiting · ${q.position} in line`}
                </span>
              </li>
            ))}
          </ol>
          <p className="muted small">Updates every 20 s. Each beat's page shows its own progress and results.</p>
        </div>
      )}
      <div className="card run-list stack">
        <p className="muted small">
          Free GPUs often have a waiting line, so prepare several builds first. One click then starts a {host}
          session and runs them back to back while you have the GPU.
        </p>
        {n === 0 ? (
          <p className="muted">Nothing on the run list. Open a beat, set it up and press <b>Add to run list</b>.</p>
        ) : (
          <ol className="run-items">
            {list.items.map((it) => (
              <li key={it.bid} className="run-item">
                <button className="link grow" onClick={() => go(`#/beats/${it.bid}`)}>
                  <b>{it.name}</b>
                  <span className="muted small">
                    {" "}· {[...it.genres, ...it.moods].join(", ") || "no genre set"} · {it.variations} × {fmtTime(it.duration)}
                    {it.reference && " · guided by its reference"} · about {Math.ceil(it.minutes)} min
                  </span>
                </button>
                <button className="icon-btn danger" aria-label={`Remove ${it.name} from the run list`}
                  onClick={async () => setList(await runListApi.remove(it.bid))}>✕</button>
              </li>
            ))}
          </ol>
        )}
        <div className="row">
          <span className="muted small grow">
            {n > 0 && `About ${Math.ceil(list.minutes)} min of GPU time${active ? "" : ", plus 3–5 min to set up the session"}. `}
            Up to {list.max} builds. The session closes itself 30 min after its last build, so you can still tweak and
            regenerate.
          </span>
          <button className="btn primary" disabled={!n || busy} onClick={run}>
            {busy ? "Sending…" : active ? `Send ${n || ""} to the ${host} session` : `Start ${host} session & run ${n === 1 ? "it" : `all ${n || ""}`}`}
          </button>
        </div>
        {note && <div className="banner info">{note}</div>}
        {err && <div className="banner error">{err}</div>}
      </div>
    </section>
  );
}

const STAGE_TEXT: Record<string, string> = {
  "waiting for Run All": "Waiting for the Kaggle tab: click Run All there (if Kaggle shows a queue for a GPU, it starts by itself)",
  starting: "Kaggle tab started",
  "installing the music model": "Setting up the music model on Kaggle (about 3–5 min, once per session)",
  "loading the model": "Loading the music model on Kaggle",
  ready: "Kaggle session ready",
  generating: "Generating on Kaggle",
  "listening to your reference": "Kaggle: the music model is listening to your reference",
  stopped: "Kaggle session stopped",
  failed: "Kaggle session failed",
};

const COLAB_STAGE: Record<string, string> = {
  "waiting for Run All": "Waiting for the Colab tab: open Music Studio Live there and press Runtime → Run all",
};

export function LiveStrip({ onChange, context = "beat" }: { onChange?: (s: LiveSession) => void; context?: "home" | "beat" }) {
  const [live, setLive] = useState<LiveSession | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = useCallback((s: LiveSession | null) => {
    if (!s) return;
    setLive(s);
    onChange?.(s);
  }, [onChange]);
  useEffect(() => {
    let alive = true;
    const tick = () => liveApi.status(true).then((s) => alive && set(s)).catch(() => undefined);
    tick();
    const t = window.setInterval(tick, 20000);
    return () => { alive = false; window.clearInterval(t); };
  }, [set]);
  if (!live || !live.configured) return null;
  const host = hostName(live);
  const colab = live.where === "colab";
  if (!live.active)
    return (
      <div className="card live-strip">
        <span className="live-dot off" />
        <span className="seg" role="group" aria-label="Where to run">
          {(["kaggle", "colab"] as const).map((w) => (
            <button key={w} className={(live.where ?? "kaggle") === w ? "on" : ""} aria-pressed={(live.where ?? "kaggle") === w}
              title={w === "colab" ? "Google Colab's free T4: usually no waiting line (set it up once in Settings)" : "Kaggle's free T4 (may have a waiting line)"}
              onClick={async () => { try { set(await liveApi.setWhere(w)); } catch (e: any) { setErr(e.message); } }}>
              {w === "colab" ? "Colab" : "Kaggle"}
            </button>
          ))}
        </span>
        <span className="grow">
          No {host} session running.{" "}
          {context === "beat"
            ? "Generate adds this beat to your run list; run them all from the home page."
            : colab ? "Start one in Colab now and keep preparing builds while it sets up."
            : "You can get in line for a GPU now and keep preparing builds while you wait."}
        </span>
        <button className="btn small" disabled={busy} onClick={async () => {
          setBusy(true); setErr(null);
          try { set(await ensureLiveSession()); } catch (e: any) { setErr(e.message); }
          setBusy(false);
        }}>{colab ? "Start in Colab" : "Get in line now"}</button>
        {err && <span className="err-text small">{err}</span>}
      </div>
    );
  const stage = live.stage || "waiting for Run All";
  const extra = live.pending
    ? ` · ${live.pending} build${live.pending === 1 ? "" : "s"} waiting or downloading`
    : live.idle_left != null
      ? ` · closes itself in ${fmtTime(live.idle_left)} unless you send something`
      : "";
  return (
    <div className="card live-strip">
      <span className={"live-dot " + (live.ready ? "on" : stage === "failed" ? "bad" : "warm")} />
      <span>
        <b>{colab ? (COLAB_STAGE[stage] ?? (STAGE_TEXT[stage] ?? `Kaggle: ${stage}`).replace(/Kaggle/g, "Colab")) : STAGE_TEXT[stage] ?? `Kaggle: ${stage}`}</b>
        <span className="muted small">{extra}</span>
        {live.error && <span className="err-text small"> · {live.error}</span>}
        {live.hint && <div className="warn-text small">{live.hint}</div>}
      </span>
      <span className="grow" />
      {live.url && <a className="btn small" href={live.url} target="music-studio-kaggle" rel="noreferrer">Open {host} tab</a>}
      <button className="btn ghost small danger" onClick={async () => {
        if (confirm(`Stop the ${host} session? Builds that haven't run yet are dropped; you can start a new session any time.`)) set(await liveApi.stop());
      }}>Stop session</button>
    </div>
  );
}
