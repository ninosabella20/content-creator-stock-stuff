import type { ProviderInfo, Settings, Track } from "../types";

const DURATIONS = [15, 30, 45, 60, 90, 120];

function Seg<T extends string | number>({ label, hint, value, options, onChange }: {
  label: string; hint: string; value: T; options: [T, string][]; onChange: (v: T) => void;
}) {
  return (
    <div className="setting">
      <div className="setting-label">
        {label}
        <span className="setting-hint">{hint}</span>
      </div>
      <div className="seg" role="radiogroup" aria-label={label}>
        {options.map(([v, l]) => (
          <button key={String(v)} role="radio" aria-checked={value === v} className={value === v ? "on" : ""} onClick={() => onChange(v)}>
            {l}
          </button>
        ))}
      </div>
    </div>
  );
}

export function SettingsPanel({ settings: s, tracks, providers, onChange, onGenerate, busy, hasPlan }: {
  settings: Settings; tracks: Track[]; providers: ProviderInfo[]; onChange: (s: Settings) => void;
  onGenerate: () => void; busy: boolean; hasPlan: boolean;
}) {
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => onChange({ ...s, [k]: v });
  const ext = providers.find((p) => p.kind === "extension");
  const remix = s.mode !== "ambient";
  return (
    <div className="card settings">
      <div className="mode-pick" role="radiogroup" aria-label="Style">
        <button role="radio" aria-checked={remix} className={"mode-card" + (remix ? " on" : "")} onClick={() => set("mode", "remix")}>
          <b>Remix</b>
          <span>The real songs at normal speed, chopped into phrases and blended like a DJ set: beat-matched mixes,
            loops, filter builds, echo-outs. Recognisable throughout.</span>
        </button>
        <button role="radio" aria-checked={!remix} className={"mode-card" + (!remix ? " on" : "")} onClick={() => set("mode", "ambient")}>
          <b>Ambient</b>
          <span>Longer passages joined by slow, stretched atmospheric textures. Dreamier, less recognisable.</span>
        </button>
      </div>
      <div className="settings-grid">
        <Seg label="Duration" hint="Length of the finished piece" value={s.duration_min}
          options={DURATIONS.map((d) => [d, `${d} min`] as [number, string])} onChange={(v) => set("duration_min", v)} />
        {!remix && (
          <Seg label="Ambient intensity" hint="How far the music is transformed" value={s.intensity}
            options={[["subtle", "Subtle"], ["moderate", "Moderate"], ["strong", "Strong"]]} onChange={(v) => set("intensity", v)} />
        )}
        {!remix && (
          <Seg label="Melodic preservation" hint="How much recognisable melody stays" value={s.melodic_preservation}
            options={[["low", "Low"], ["medium", "Medium"], ["high", "High"]]} onChange={(v) => set("melodic_preservation", v)} />
        )}
        <Seg label={remix ? "Chopping" : "Musical variation"}
          hint={remix ? "Low: longer phrases · High: shorter, more cuts and fewer repeats" : "How strongly repeats are avoided"}
          value={s.variation}
          options={[["low", "Low"], ["medium", "Medium"], ["high", "High"]]} onChange={(v) => set("variation", v)} />
        <Seg label="Transitions" hint="How passages hand over" value={s.transition_style}
          options={remix
            ? [["smooth", "Smooth mixes"], ["atmospheric", "Longer mixes"], ["blend", "Filter blends"]]
            : [["smooth", "Smooth cinematic"], ["atmospheric", "Atmospheric"], ["blend", "Gradual blending"]]}
          onChange={(v) => set("transition_style", v)} />
        <div className="setting">
          <div className="setting-label">
            Effects<span className="setting-hint">Space and sustain around the music</span>
          </div>
          <div className="checks">
            {(remix
              ? ([["reverb", "A touch of room"], ["spatial", "Stereo width"], ["textures", "Faint ambient layer in breakdowns"]] as const)
              : ([["reverb", "Reverb"], ["delay", "Delay"], ["spatial", "Spatial depth"], ["textures", "Sustained textures"]] as const)
            ).map(([k, l]) => (
              <label key={k} className="check">
                <input type="checkbox" checked={s.effects[k]} onChange={(e) => set("effects", { ...s.effects, [k]: e.target.checked })} /> {l}
              </label>
            ))}
          </div>
        </div>
      </div>
      <details className="advanced">
        <summary>Recordings and advanced options</summary>
        <div className="settings-grid">
          <div className="setting">
            <div className="setting-label">
              Include recordings<span className="setting-hint">Excluded recordings are not used at all</span>
            </div>
            <div className="checks col">
              {tracks.map((t) => (
                <label key={t.id} className="check">
                  <input
                    type="checkbox"
                    checked={!s.excluded_tracks.includes(t.id)}
                    onChange={(e) =>
                      set("excluded_tracks", e.target.checked ? s.excluded_tracks.filter((x) => x !== t.id) : [...s.excluded_tracks, t.id])
                    }
                  />{" "}
                  {t.filename}
                </label>
              ))}
            </div>
          </div>
          <div className="setting">
            <div className="setting-label">
              Order<span className="setting-hint">Introduce recordings in the order of the Recordings page</span>
            </div>
            <label className="check">
              <input type="checkbox" checked={s.respect_track_order} onChange={(e) => set("respect_track_order", e.target.checked)} /> Follow my
              track order
            </label>
          </div>
          {ext && !remix && (
            <div className="setting">
              <div className="setting-label">
                AI passage extension<span className="setting-hint">{ext.name}</span>
              </div>
              <label className={"check" + (ext.available ? "" : " disabled")}>
                <input type="checkbox" disabled={!ext.available} checked={s.use_ai_extension}
                  onChange={(e) => set("use_ai_extension", e.target.checked)} /> Use for texture passages
              </label>
              <div className="muted small">
                {ext.available ? ext.quality_note : `Unavailable: ${ext.reason}.`} {ext.cost}
              </div>
            </div>
          )}
        </div>
      </details>
      <div className="settings-foot">
        <span className="muted small">
          {remix
            ? "Uses only your recordings at normal speed (tempo nudged by at most 6 % to line up beats)."
            : `All processing is local DSP plus signal analysis. ${s.use_ai_extension ? "AI extension is enabled for texture passages." : "No AI generation is used."}`}
        </span>
        <button className="btn primary" disabled={busy} onClick={onGenerate}>
          {hasPlan ? "Generate new plan" : "Generate plan"}
        </button>
      </div>
    </div>
  );
}
