export function fmtTime(s: number | null | undefined): string {
  if (s == null || !isFinite(s)) return "–";
  const t = Math.max(0, Math.round(s));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = t % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);

export const KIND_LABEL: Record<string, string> = {
  original: "Song phrase",
  extended: "Loop / extended",
  variation: "Reprise",
  texture: "Ambient texture",
  bridge: "Bridge",
  ai_extension: "AI extension",
};

export const ROLE_LABEL: Record<string, string> = {
  intro: "Introduction",
  theme: "Melodic theme",
  development: "Development",
  climax: "Climax",
  atmospheric: "Atmospheric",
  ending: "Ending",
  bridge: "Bridge",
};

export const TECH_LABEL: Record<string, string> = {
  continuous: "Continuous",
  beat_aligned_crossfade: "Beat-aligned crossfade",
  equal_power_crossfade: "Equal-power crossfade",
  phrase_handoff: "Phrase handoff",
  reverb_tail: "Reverb tail",
  atmospheric_blend: "Atmospheric blend",
  filtered_blend: "Instrumental blend",
  atmospheric_bridge: "Atmospheric bridge",
  echo_out: "Echo out",
  fade_in: "Fade in",
  fade_out: "Fade out",
};

export function trackColor(i: number): string {
  const c = ["#c4a7e7", "#9ccfd8", "#f6c177", "#ebbcba", "#a3be8c", "#88c0d0", "#e5a07a"];
  return c[i % c.length];
}

export function scoreClass(s: number | null | undefined): string {
  if (s == null) return "";
  if (s >= 0.7) return "good";
  if (s >= 0.5) return "ok";
  return "poor";
}

export function confWord(c: number): string {
  if (c >= 0.8) return "high confidence";
  if (c >= 0.55) return "moderate confidence";
  if (c >= 0.3) return "low confidence";
  return "uncertain";
}
