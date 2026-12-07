import { useCallback, useEffect, useRef, useState } from "react";
import { albumApi, singApi, urls } from "../api";
import { usePlayer } from "../player";
import type { Album, AlbumDetails, AlbumListItem, AlbumSongSource, AlbumSource } from "../types";
import { fmtTime } from "../util";
import { JobBar } from "./JobBar";

const GENRES = ["Hip-Hop/Rap", "R&B/Soul", "Electronic", "Dance", "Pop", "Instrumental", "Lo-Fi", "Jazz", "Soundtrack",
  "Ambient", "Rock", "Alternative", "Latin", "Reggae", "World"];
const KIND_ICON: Record<string, string> = { full: "whole song", edit: "cut", fade: "early ending, rings out", asis: "kept as it is" };

/** #/albums: your releases. */
export function DistributionList({ go }: { go: (h: string) => void }) {
  const [list, setList] = useState<AlbumListItem[] | null>(null);
  const [title, setTitle] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => albumApi.list().then(setList).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const create = async () => {
    try {
      go(`#/albums/${(await albumApi.create(title || "Untitled album")).id}`);
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <div className="stack">
      <header className="step-header">
        <div>
          <h2>Distribution</h2>
          <p className="muted">
            Turn your beats into an album, EP or single that's ready to upload to RouteNote (free), which sends it to Spotify,
            Apple Music and the other stores.
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← Home</button>
      </header>
      <div className="card create">
        <input className="input" placeholder="Album title" value={title} aria-label="Album title"
          onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
        <button className="btn primary" onClick={create}>New release</button>
      </div>
      {err && <div className="banner error">{err}</div>}
      {list === null ? <p className="muted">Loading…</p> : list.length === 0 ? <p className="muted">No releases yet.</p> : (
        <div className="project-grid">
          {list.map((a) => (
            <div key={a.id} className="card project-card album-card">
              <button className="project-open" onClick={() => go(`#/albums/${a.id}`)}>
                {a.has_cover ? <img className="album-thumb" src={albumApi.coverUrl(a.id, a.updated)} alt="" /> : <span className="album-thumb empty">♫</span>}
                <span className="project-name">{a.title}</span>
                <span className="muted small">{a.artist || "No artist name yet"} · {a.tracks} track{a.tracks === 1 ? "" : "s"}</span>
              </button>
              <button className="btn ghost small danger" onClick={async () => {
                if (!confirm(`Delete the release “${a.title}”? Your beats are kept.`)) return;
                try { await albumApi.remove(a.id); load(); } catch (e: any) { setErr(e.message); }
              }}>Delete</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** #/albums/<id>: design the release, plan lengths and order, make the files, upload kit. */
export function AlbumEditor({ aid, go }: { aid: string; go: (h: string) => void }) {
  const [a, setA] = useState<Album | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [picker, setPicker] = useState(false);
  const load = useCallback(() => albumApi.get(aid).then(setA).catch((e) => setErr(e.message)), [aid]);
  useEffect(() => { load(); }, [load]);
  const running = a?.job && (a.job.status === "running" || a.job.status === "queued");
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(load, 1500);
    return () => window.clearInterval(t);
  }, [running, load]);

  const act = async (fn: () => Promise<Album>) => {
    setErr(null);
    try { setA(await fn()); } catch (e: any) { setErr(e.message); }
  };
  if (!a) return err ? <div className="banner error">{err}</div> : <p className="muted">Loading…</p>;
  const patch = (body: Parameters<typeof albumApi.patch>[1]) => act(() => albumApi.patch(aid, body));
  const plan = a.plan;
  const ruleOk = !!plan && plan.problems.length === 0;
  const blocking = a.checks.filter((c) => !c.ok && c.level === "error").length;

  return (
    <div className="stack album-page">
      <header className="step-header">
        <div className="grow">
          <DetailInput className="title-input" value={a.details.title} label="Album title" onSave={(v) => patch({ details: { title: v } })} />
          <p className="muted">
            {a.tracks.length} track{a.tracks.length === 1 ? "" : "s"} · {a.release_type}{a.total ? ` · ${fmtTime(a.total)}` : ""}
          </p>
        </div>
        <button className="btn ghost" onClick={() => go("#/albums")}>← All releases</button>
      </header>
      {err && <div className="banner error">{err}</div>}

      <section className="card stack">
        <div className="row">
          <h3 className="grow">1 · Songs, lengths and order</h3>
          <button className="btn small" onClick={() => setPicker(!picker)}>{picker ? "Close" : "+ Add songs"}</button>
        </div>
        <p className="muted small">
          Each song is shortened by taking whole phrases out of its middle with a beat-matched crossfade, so it keeps its own
          intro and ending. Rules: every length different, all between 2:40 and 7:00, at most one around 7:00 (6:55+), and
          your favourite (★) is one of the longest. Where a cut song would stop abruptly, it winds down, stops on the beat
          and rings out. Each track's switch picks “App trims it” or “Keep as is”: songs with vocals start as kept (trim
          the beat in the Singing Studio before singing instead), and kept tracks stay their own length, outside the
          rules, as long as no two lengths match. The order is chosen for flow: matching keys and tempos,
          an energy build to about two thirds of the way, and your favourite in the first three.
        </p>
        {picker && <SourcePicker album={a} onAdd={(items) => { setPicker(false); act(() => albumApi.addTracks(aid, items)); }} />}
        {a.tracks.length === 0 ? <p className="muted">No songs yet. Add versions from your beats.</p> : (
          <ol className="album-tracks">
            {a.tracks.map((t, i) => (
              <TrackRow key={t.id} a={a} i={i} patch={patch} />
            ))}
          </ol>
        )}
        {plan && plan.problems.length > 0 && plan.problems.map((p) => <div key={p} className="banner warn">{p}</div>)}
        <div className="row">
          <label className="check small grow">
            <input type="checkbox" checked={a.keep_order} onChange={(e) => patch({ keep_order: e.target.checked })} /> Keep my order
            (only plan the lengths)
          </label>
          <button className="btn primary" disabled={!a.tracks.length || !!running}
            onClick={() => act(() => albumApi.plan(aid, plan ? Math.floor(Math.random() * 1e9) : undefined))}>
            {plan ? "Re-plan (new lengths)" : "Plan lengths & order"}
          </button>
        </div>
        {a.job && a.job.type === "plan" && <JobBar job={{ ...a.job, type: "analysis" }} />}
      </section>

      <section className="card stack">
        <h3>2 · Album files</h3>
        <p className="muted small">
          16-bit / 44.1 kHz stereo FLAC (what RouteNote asks for), every track at the same loudness (−14 LUFS, Spotify's
          playback level) with peaks kept under −1 dB. Play buttons above switch to the finished tracks once they're made.
        </p>
        <div className="row">
          <span className="muted small grow">
            {a.rendered ? `Made ${new Date(a.rendered.time * 1000).toLocaleString()}.` : plan ? "Not made yet (or changed since)." : "Plan the album first."}
          </span>
          <button className="btn primary" disabled={!ruleOk || !!running} onClick={() => act(() => albumApi.render(aid))}>
            {a.rendered ? "Make them again" : "Make album files"}
          </button>
        </div>
        {a.job && a.job.type === "render" && <JobBar job={a.job} />}
      </section>

      <CoverCard a={a} setA={setA} setErr={setErr} />
      <DetailsCard a={a} patch={patch} />

      <section className="card stack">
        <h3>5 · Check and upload</h3>
        <ul className="checks">
          {a.checks.map((c) => (
            <li key={c.text} className={c.level}><span aria-hidden>{c.ok ? "✓" : c.level === "warn" ? "!" : "✕"}</span> {c.text}</li>
          ))}
        </ul>
        <div className="row">
          <a className={"btn primary" + (a.rendered ? "" : " disabled")} href={a.rendered ? albumApi.kitUrl(aid) : undefined}
            aria-disabled={!a.rendered}>↓ Download upload kit (.zip)</a>
          <span className="muted small grow">
            {blocking ? `${blocking} thing${blocking === 1 ? "" : "s"} to fix first (✕).` : "The FLAC files, the cover and a sheet with everything to type in."}
          </span>
        </div>
        <UploadGuide a={a} />
      </section>
    </div>
  );
}

function DetailInput({ value, label, onSave, className = "input", type = "text", placeholder }: {
  value: string; label: string; onSave: (v: string) => void; className?: string; type?: string; placeholder?: string;
}) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  return (
    <input className={className} type={type} value={v} aria-label={label} placeholder={placeholder}
      onChange={(e) => setV(e.target.value)} onBlur={() => v !== value && onSave(v)}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
  );
}

function TrackRow({ a, i, patch }: { a: Album; i: number; patch: (b: Parameters<typeof albumApi.patch>[1]) => void }) {
  const player = usePlayer();
  const t = a.tracks[i];
  const p = a.plan?.tracks[t.id];
  const file = a.rendered?.files.find((f) => f.id === t.id);
  const src = file ? albumApi.fileUrl(a.id, file.num, "mp3", a.rendered!.time)
    : t.sid ? singApi.outUrl(t.sid, "mix.mp3", 0) : urls.beatFile(t.bid!, t.vid!, "preview.mp3");
  const trim = t.trim !== false;
  const cur = player.isCurrent(src);
  const fav = a.favorite === t.id;
  const flow = a.plan?.flow.find((f) => f.to === t.id);
  const move = (d: number) => {
    const ids = a.tracks.map((x) => x.id);
    const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    patch({ order: ids, keep_order: true });
  };
  return (
    <li className="album-track">
      {flow && i > 0 && <div className="flow-note muted small">↳ {flow.text}</div>}
      <div className="album-row">
        <span className="track-num mono">{String(i + 1).padStart(2, "0")}</span>
        <button className={"play-btn small" + (cur && player.playing ? " playing" : "")} aria-label={`Play ${t.title}`}
          onClick={() => player.toggle(src)}>{cur && player.playing ? "❚❚" : "▶"}</button>
        <div className="grow album-title">
          <DetailInput value={t.title} label={`Title of track ${i + 1}`} onSave={(v) => patch({ titles: { [t.id]: v } })} />
          <div className="muted small">
            from {t.source}{t.source_len ? ` (${fmtTime(t.source_len)})` : ""}{t.missing && <b className="err-text"> · {t.sid ? "song" : "beat"} deleted</b>}
            {t.outdated && <b className="warn-text"> · remade in the Singing Studio: plan again to use the new mix</b>}
            {p?.choice && ` · ${p.choice.why}`}{p && ` · ${p.key}, ${p.tempo} BPM`}
            {file && !cur && ` · made: ${fmtTime(file.length)}`}{!file && a.rendered === null && a.plan && " · preview is the original"}
          </div>
        </div>
        <button className={"icon-btn fav" + (fav ? " on" : "")} aria-label={fav ? "Your favourite" : "Make this your favourite"}
          title="Your favourite: it gets one of the longest lengths" onClick={() => patch({ favorite: fav ? null : t.id })}>★</button>
        <button className={"btn small trim-toggle" + (trim ? "" : " ghost")} aria-pressed={trim}
          title={trim ? "The app picks a length for it (2:40-7:00), cut on the bar line with a smooth ending. Click to keep it as it is."
            : "Kept at its own length, outside the length rules. Click to let the app trim it."}
          onClick={() => patch({ trim: { [t.id]: !trim } })}>{trim ? "✂ App trims it" : "Keep as is"}</button>
        {p && trim ? (
          <select className="select length-select" value={p.choice?.length ?? ""} aria-label={`Length of track ${i + 1}`}
            onChange={(e) => patch({ length: { [t.id]: Number(e.target.value) } })}>
            {p.options.map((o) => (
              <option key={o.length} value={o.length}>{fmtTime(o.length)} · {KIND_ICON[o.kind]}{o.score >= 0.85 ? " ✓" : ""}</option>
            ))}
          </select>
        ) : <span className="muted small mono length-select">{p?.choice ? fmtTime(p.choice.length) : t.source_len ? fmtTime(t.source_len) : ""}</span>}
        <span className="row tight">
          <button className="icon-btn" aria-label="Move up" disabled={i === 0} onClick={() => move(-1)}>↑</button>
          <button className="icon-btn" aria-label="Move down" disabled={i === a.tracks.length - 1} onClick={() => move(1)}>↓</button>
          <button className="icon-btn danger" aria-label={`Remove ${t.title}`} onClick={() => patch({ remove: t.id })}>✕</button>
        </span>
      </div>
    </li>
  );
}

function SourcePicker({ album, onAdd }: { album: Album; onAdd: (items: ({ bid: string; vid: string } | { sid: string })[]) => void }) {
  const player = usePlayer();
  const [src, setSrc] = useState<AlbumSource[] | null>(null);
  const [songs, setSongs] = useState<AlbumSongSource[] | null>(null);
  const [sel, setSel] = useState<Set<string>>(new Set());
  useEffect(() => {
    albumApi.sources().then(setSrc).catch(() => setSrc([]));
    albumApi.songSources().then(setSongs).catch(() => setSongs([]));
  }, []);
  const have = new Set(album.tracks.map((t) => t.vid ?? `song:${t.sid}`));
  if (!src || !songs) return <p className="muted">Loading your beats and songs…</p>;
  if (!src.length && !songs.length) return <p className="muted">No beat versions or finished songs yet. Make some in the Beat Maker or the Singing Studio first.</p>;
  const k = (bid: string, vid: string) => `${bid}:${vid}`;
  const toggle = (id: string) => { const s = new Set(sel); if (s.has(id)) s.delete(id); else s.add(id); setSel(s); };
  return (
    <div className="picker stack">
      {songs.length > 0 && (
        <div className="picker-beat">
          <b>Songs with vocals</b> <span className="muted small">Singing Studio · kept as they are unless you switch them to “App trims it”</span>
          <div className="chips">
            {songs.map((g) => {
              const id = `song:${g.sid}`;
              const added = have.has(id);
              const pv = singApi.outUrl(g.sid, "mix.mp3", g.made);
              return (
                <span key={g.sid} className="row tight">
                  <button className={"chip" + (sel.has(id) ? " on" : "")} disabled={added} onClick={() => toggle(id)}>
                    {g.name} · {fmtTime(g.duration)}{g.stale ? " · last mix out of date" : ""}{added ? " · added" : ""}
                  </button>
                  <button className="icon-btn" aria-label={`Play ${g.name}`} onClick={() => player.toggle(pv)}>
                    {player.isCurrent(pv) && player.playing ? "❚❚" : "▶"}
                  </button>
                </span>
              );
            })}
          </div>
        </div>
      )}
      {src.map((b) => (
        <div key={b.bid} className="picker-beat">
          <b>{b.name}</b> <span className="muted small">{b.genres.join(", ")}</span>
          <div className="chips">
            {b.versions.map((v) => {
              const id = k(b.bid, v.vid);
              const on = sel.has(id);
              const added = have.has(v.vid);
              const pv = urls.beatFile(b.bid, v.vid, "preview.mp3");
              return (
                <span key={v.vid} className="row tight">
                  <button className={"chip" + (on ? " on" : "")} disabled={added}
                    onClick={() => { const s = new Set(sel); if (on) s.delete(id); else s.add(id); setSel(s); }}>
                    v{v.number}{v.liked ? " ♥" : ""} · {fmtTime(v.duration)}{added ? " · added" : ""}
                  </button>
                  <button className="icon-btn" aria-label={`Play v${v.number}`} onClick={() => player.toggle(pv)}>
                    {player.isCurrent(pv) && player.playing ? "❚❚" : "▶"}
                  </button>
                </span>
              );
            })}
          </div>
        </div>
      ))}
      <div className="row">
        <span className="muted small grow">♥ = versions you liked.</span>
        <button className="btn primary" disabled={!sel.size}
          onClick={() => onAdd([...sel].map((s) => s.startsWith("song:") ? { sid: s.slice(5) }
            : { bid: s.split(":")[0], vid: s.split(":")[1] }))}>
          Add {sel.size || ""} song{sel.size === 1 ? "" : "s"}
        </button>
      </div>
    </div>
  );
}

function DetailsCard({ a, patch }: { a: Album; patch: (b: Parameters<typeof albumApi.patch>[1]) => void }) {
  const d = a.details;
  const save = (k: keyof AlbumDetails) => (v: string) => patch({ details: { [k]: v } as Partial<AlbumDetails> });
  return (
    <section className="card stack">
      <h3>4 · Release details</h3>
      <div className="details-grid">
        <label className="field"><span className="setting-label">Artist name <span className="setting-hint">your Spotify artist profile</span></span>
          <DetailInput value={d.artist} label="Artist name" onSave={save("artist")} placeholder="e.g. Nino Beats" /></label>
        <label className="field"><span className="setting-label">Your real name <span className="setting-hint">composer / songwriter fields</span></span>
          <DetailInput value={d.real_name} label="Your real name" onSave={save("real_name")} /></label>
        <label className="field"><span className="setting-label">Primary genre</span>
          <select className="select" value={d.genre} onChange={(e) => save("genre")(e.target.value)}>
            {GENRES.map((g) => <option key={g}>{g}</option>)}
          </select></label>
        <label className="field"><span className="setting-label">Secondary genre <span className="setting-hint">optional</span></span>
          <select className="select" value={d.genre2} onChange={(e) => save("genre2")(e.target.value)}>
            <option value="">None</option>
            {GENRES.map((g) => <option key={g}>{g}</option>)}
          </select></label>
        <label className="field"><span className="setting-label">Release date <span className="setting-hint">3–4 weeks out is best</span></span>
          <DetailInput type="date" value={d.release_date} label="Release date" onSave={save("release_date")} /></label>
        <label className="field"><span className="setting-label">Label <span className="setting-hint">empty = your artist name</span></span>
          <DetailInput value={d.label} label="Label" onSave={save("label")} /></label>
      </div>
      <label className="field"><span className="setting-label">AI disclosure <span className="setting-hint">RouteNote asks which AI tools were used; Spotify can show it in the credits</span></span>
        <textarea className="input" rows={2} defaultValue={d.ai_note} placeholder={a.ai_note_default} key={d.ai_note}
          onBlur={(e) => e.target.value !== d.ai_note && save("ai_note")(e.target.value)} /></label>
    </section>
  );
}

// ---------------------------------------------------------------- cover
const BACKGROUNDS: { name: string; stops: string[] }[] = [
  { name: "Night", stops: ["#0f0c29", "#302b63", "#24243e"] },
  { name: "Sunset", stops: ["#ff7e5f", "#feb47b", "#6a3093"] },
  { name: "Ocean", stops: ["#0f2027", "#2c5364", "#4ca1af"] },
  { name: "Neon", stops: ["#12002b", "#c4a7e7", "#9ccfd8"] },
  { name: "Ember", stops: ["#1a0000", "#8e0e00", "#f6c177"] },
  { name: "Mono", stops: ["#0b0b0b", "#3a3a3a", "#d9d9d9"] },
];
const FONTS = { Serif: "'Cormorant Garamond', Georgia, serif", Sans: "Inter, Helvetica, Arial, sans-serif", Mono: "'JetBrains Mono', Menlo, monospace" };

function CoverCard({ a, setA, setErr }: { a: Album; setA: (a: Album) => void; setErr: (e: string | null) => void }) {
  const [design, setDesign] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const upload = async (b: Blob, name?: string) => {
    setErr(null);
    try { setA(await albumApi.cover(a.id, b, name)); setDesign(false); } catch (e: any) { setErr(e.message); }
  };
  return (
    <section className="card stack">
      <h3>3 · Cover art</h3>
      <p className="muted small">
        Square, 3000 × 3000 (the app crops and resizes for you). Stores reject covers with website addresses, social handles,
        logos, prices or any text other than your artist name and the album title, and blurry or stretched pictures.
      </p>
      <div className="row cover-row">
        {a.has_cover ? <img className="album-cover" src={albumApi.coverUrl(a.id, a.updated)} alt="Album cover" /> : <div className="album-cover empty">No cover yet</div>}
        <div className="stack">
          <button className="btn" onClick={() => file.current?.click()}>Upload a picture</button>
          <button className="btn" onClick={() => setDesign(!design)}>{design ? "Close designer" : "Design one here"}</button>
          {a.has_cover && <button className="btn ghost small danger" onClick={async () => setA(await albumApi.removeCover(a.id))}>Remove</button>}
          <input ref={file} type="file" hidden accept="image/*"
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f, f.name); }} />
        </div>
      </div>
      {design && <CoverDesigner a={a} onUse={(b) => upload(b, "cover.png")} />}
    </section>
  );
}

function CoverDesigner({ a, onUse }: { a: Album; onUse: (b: Blob) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [bg, setBg] = useState(0);
  const [photo, setPhoto] = useState<HTMLImageElement | null>(null);
  const [font, setFont] = useState<keyof typeof FONTS>("Serif");
  const [pos, setPos] = useState<"top" | "middle" | "bottom">("bottom");
  const [showText, setShowText] = useState(true);
  const [color, setColor] = useState("#ffffff");
  const [busy, setBusy] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);

  const draw = useCallback((c: HTMLCanvasElement, size: number) => {
    const g = c.getContext("2d")!;
    c.width = c.height = size;
    if (photo) {
      const s = Math.min(photo.width, photo.height);
      g.drawImage(photo, (photo.width - s) / 2, (photo.height - s) / 2, s, s, 0, 0, size, size);
      const shade = g.createLinearGradient(0, pos === "top" ? 0 : size, 0, size / 2);
      shade.addColorStop(0, "rgba(0,0,0,0.55)");
      shade.addColorStop(1, "rgba(0,0,0,0)");
      g.fillStyle = shade;
      g.fillRect(0, 0, size, size);
    } else {
      const st = BACKGROUNDS[bg].stops;
      const lg = g.createLinearGradient(0, 0, size, size);
      st.forEach((s, i) => lg.addColorStop(i / (st.length - 1), s));
      g.fillStyle = lg;
      g.fillRect(0, 0, size, size);
      const rg = g.createRadialGradient(size * 0.7, size * 0.3, 0, size * 0.7, size * 0.3, size * 0.6);
      rg.addColorStop(0, "rgba(255,255,255,0.18)");
      rg.addColorStop(1, "rgba(255,255,255,0)");
      g.fillStyle = rg;
      g.fillRect(0, 0, size, size);
    }
    if (showText) {
      const m = size * 0.07;
      const title = a.details.title || "Untitled";
      const artist = a.details.artist || "";
      g.fillStyle = color;
      g.textAlign = "left";
      let ts = size * 0.11;
      g.font = `600 ${ts}px ${FONTS[font]}`;
      while (g.measureText(title).width > size - 2 * m && ts > size * 0.04) {
        ts *= 0.92;
        g.font = `600 ${ts}px ${FONTS[font]}`;
      }
      const as = size * 0.045;
      const block = ts + (artist ? as * 1.6 : 0);
      const y0 = pos === "top" ? m + ts : pos === "middle" ? (size - block) / 2 + ts : size - m - (artist ? as * 1.6 : 0);
      g.fillText(title, m, y0);
      if (artist) {
        g.font = `400 ${as}px ${FONTS[font]}`;
        g.globalAlpha = 0.85;
        g.fillText(artist.toUpperCase(), m, y0 + as * 1.6);
        g.globalAlpha = 1;
      }
    }
  }, [a.details.artist, a.details.title, bg, color, font, photo, pos, showText]);

  useEffect(() => {
    if (canvas.current) draw(canvas.current, 600);
  }, [draw]);

  const use = () => {
    setBusy(true);
    const big = document.createElement("canvas");
    draw(big, 3000);
    big.toBlob((b) => { setBusy(false); if (b) onUse(b); }, "image/png");
  };

  return (
    <div className="designer">
      <canvas ref={canvas} className="designer-canvas" aria-label="Cover preview" />
      <div className="stack designer-controls">
        <div className="field">
          <div className="setting-label">Background</div>
          <div className="chips">
            {BACKGROUNDS.map((b, i) => (
              <button key={b.name} className={"chip swatch" + (!photo && bg === i ? " on" : "")}
                style={{ background: `linear-gradient(135deg, ${b.stops.join(", ")})` }}
                onClick={() => { setPhoto(null); setBg(i); }}>{b.name}</button>
            ))}
            <button className={"chip" + (photo ? " on" : "")} onClick={() => photoInput.current?.click()}>Your photo…</button>
            <input ref={photoInput} type="file" hidden accept="image/*" onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (!f) return;
              const img = new Image();
              img.onload = () => setPhoto(img);
              img.src = URL.createObjectURL(f);
            }} />
          </div>
        </div>
        <div className="field">
          <div className="setting-label">Text <span className="setting-hint">only the album title and artist name are allowed</span></div>
          <label className="check"><input type="checkbox" checked={showText} onChange={(e) => setShowText(e.target.checked)} /> Show title and artist</label>
          {showText && (
            <div className="row tight">
              <div className="seg">
                {(Object.keys(FONTS) as (keyof typeof FONTS)[]).map((f) => (
                  <button key={f} className={font === f ? "on" : ""} onClick={() => setFont(f)}>{f}</button>
                ))}
              </div>
              <div className="seg">
                {(["top", "middle", "bottom"] as const).map((p) => (
                  <button key={p} className={pos === p ? "on" : ""} onClick={() => setPos(p)}>{p}</button>
                ))}
              </div>
              <input type="color" value={color} onChange={(e) => setColor(e.target.value)} aria-label="Text colour" />
            </div>
          )}
          {showText && !a.details.artist && <span className="warn-text small">Add your artist name under Release details to show it.</span>}
        </div>
        <button className="btn primary" disabled={busy} onClick={use}>{busy ? "Saving…" : "Use this cover"}</button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- upload guide
function Copy({ label, value }: { label: string; value: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="copy-row">
      <span className="muted small copy-label">{label}</span>
      <span className="copy-value">{value || "–"}</span>
      <button className="btn ghost small" disabled={!value} onClick={async () => {
        try { await navigator.clipboard.writeText(value); setDone(true); window.setTimeout(() => setDone(false), 1200); } catch { /* ignore */ }
      }}>{done ? "Copied" : "Copy"}</button>
    </div>
  );
}

function UploadGuide({ a }: { a: Album }) {
  const d = a.details;
  const owner = d.label || d.artist;
  return (
    <details className="guide">
      <summary><b>Uploading to RouteNote, step by step</b> (about 10 minutes)</summary>
      <ol className="how-to">
        <li>Sign in at <a href="https://routenote.com" target="_blank" rel="noreferrer">routenote.com</a> (free plan) and create a new release.</li>
        <li>Release details: copy these in.
          <div className="copy-list">
            <Copy label="Release title" value={d.title} />
            <Copy label="Primary artist" value={d.artist} />
            <Copy label="Release type" value={a.release_type} />
            <Copy label="Primary genre" value={d.genre} />
            <Copy label="Secondary genre" value={d.genre2} />
            <Copy label="Release date" value={d.release_date} />
            <Copy label="Label" value={owner} />
            <Copy label="(P) line" value={`${d.year} ${owner}`} />
            <Copy label="(C) line" value={`${d.year} ${owner}`} />
            <Copy label="Language" value={d.language} />
            <Copy label="AI tools used" value={d.ai_note || a.ai_note_default} />
          </div>
        </li>
        <li>Upload the cover (cover.jpg in the kit), then the tracks in order (the kit's files are numbered).
          <div className="copy-list">
            {a.tracks.map((t, i) => <Copy key={t.id} label={`Track ${i + 1}`} value={t.title} />)}
          </div>
        </li>
        <li>For every track: Instrumental = yes, Explicit = no, ISRC empty (RouteNote assigns one), composer/producer
          = <b>{d.real_name || d.artist || "your name"}</b>.</li>
        <li>Pick the stores (Spotify, Apple Music…) and submit. Review usually takes a few days.</li>
        <li>When it's live, claim your profile at <a href="https://artists.spotify.com" target="_blank" rel="noreferrer">Spotify for
          Artists</a> to add a photo and bio. Your artist profile is created by the release itself; no app can post to it directly.</li>
      </ol>
      <p className="muted small">The same list is in the kit as “Release info.txt” (<a href={albumApi.infoUrl(a.id)} target="_blank" rel="noreferrer">view</a>).</p>
    </details>
  );
}
