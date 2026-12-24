import type { HarmonyBar } from "./editor/autopart";
import type { EdPart, EditorListItem, EditorSession, CleanKind, CleanSong, CleanStrength, AlbumSongSource, SingTrimOptions, SingListItem, SingSession, SingSettings, SingSlot, Album, AlbumDetails, AlbumListItem, AlbumSource, RunList, Song, SongStem, VocalsList, AppSettings, Beat, LiveSession, BeatListItem, BeatSpec, Block, Compatibility, Job, Plan, Project, ProjectListItem, Settings } from "./types";

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  const r = await fetch(url, init);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (j.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

const P = (id: string) => `/api/projects/${id}`;

export const api = {
  health: () => req<{ ok: boolean; ffmpeg: boolean }>("GET", "/api/health"),
  projects: () => req<ProjectListItem[]>("GET", "/api/projects"),
  createProject: (name: string) => req<{ id: string }>("POST", "/api/projects", { name }),
  project: (id: string) => req<Project>("GET", P(id)),
  patchProject: (id: string, body: Partial<{ name: string; settings: Partial<Settings>; ai_listening: boolean; tags: Record<string, string> }>) =>
    req<Project>("PATCH", P(id), body),
  deleteProject: (id: string) => req<{ ok: boolean }>("DELETE", P(id)),
  upload: (id: string, files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return req<{ results: { ok: boolean; filename?: string; error?: string }[]; project: Project }>(
      "POST",
      `${P(id)}/tracks`,
      fd,
    );
  },
  replaceTrack: (id: string, tid: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<Project>("PUT", `${P(id)}/tracks/${tid}`, fd);
  },
  uploadCover: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<Project>("POST", `${P(id)}/cover`, fd);
  },
  deleteCover: (id: string) => req<Project>("DELETE", `${P(id)}/cover`),
  removeTrack: (id: string, tid: string) => req<Project>("DELETE", `${P(id)}/tracks/${tid}`),
  reorder: (id: string, order: string[]) => req<Project>("POST", `${P(id)}/tracks/order`, { order }),
  peaks: (id: string, tid: string) => req<[number, number][]>("GET", `${P(id)}/tracks/${tid}/peaks`),
  analyze: (id: string, force = false) => req<Job>("POST", `${P(id)}/analyze`, { force }),
  compatibility: (id: string) => req<Compatibility>("GET", `${P(id)}/compatibility`),
  plan: (id: string, settings?: Partial<Settings>) => req<Plan>("POST", `${P(id)}/plan`, { settings }),
  editPlan: (id: string, blocks: Partial<Block>[], fit = false) => req<Plan>("PUT", `${P(id)}/plan`, { blocks, fit }),
  approve: (id: string) => req<Project>("POST", `${P(id)}/plan/approve`),
  render: (id: string) => req<Job>("POST", `${P(id)}/render`),
  renderPeaks: (id: string, rid: string) => req<[number, number][]>("GET", `${P(id)}/renders/${rid}/peaks.json`),
  renderPlan: (id: string, rid: string) => req<Plan>("GET", `${P(id)}/renders/${rid}/plan.json`),
  renderReport: (id: string, rid: string) => req<Record<string, any>>("GET", `${P(id)}/renders/${rid}/report.json`),
};

export const beatApi = {
  settings: () => req<AppSettings>("GET", "/api/settings"),
  saveKaggle: (username: string, token?: string) => req<AppSettings>("PUT", "/api/settings/kaggle", { username, token }),
  testKaggle: () => req<{ ok: boolean; username: string }>("POST", "/api/settings/kaggle/test"),
  list: () => req<BeatListItem[]>("GET", "/api/beats"),
  create: (name: string) => req<Beat>("POST", "/api/beats", { name }),
  get: (id: string) => req<Beat>("GET", `/api/beats/${id}`),
  patch: (id: string, body: Partial<BeatSpec> & { name?: string }) => req<Beat>("PATCH", `/api/beats/${id}`, body),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", `/api/beats/${id}`),
  clearReference: (id: string) => req<Beat>("DELETE", `/api/beats/${id}/reference`),
  understand: (id: string) => req<Beat>("POST", `/api/beats/${id}/reference/understand`),
  referenceAudio: (id: string, v: number) => `/api/beats/${id}/reference.mp3?v=${Math.round(v)}`,
  reference: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<Beat>("POST", `/api/beats/${id}/reference`, fd);
  },
  generate: (id: string) => req<Beat>("POST", `/api/beats/${id}/generate`),
  cancel: (id: string) => req<Beat>("POST", `/api/beats/${id}/cancel`),
  feedback: (id: string, body: { text: string; chips: string[]; version?: string | null; regenerate?: boolean }) =>
    req<Beat>("POST", `/api/beats/${id}/feedback`, body),
  like: (id: string, vid: string, liked: boolean) => req<Beat>("PATCH", `/api/beats/${id}/versions/${vid}`, { liked }),
  removeVersion: (id: string, vid: string) => req<Beat>("DELETE", `/api/beats/${id}/versions/${vid}`),
  toRemix: (id: string, vid: string, project_id?: string) =>
    req<{ project_id: string }>("POST", `/api/beats/${id}/versions/${vid}/to-remix`, { project_id }),
};

export const liveApi = {
  status: (refresh = false) => req<LiveSession>("GET", `/api/live${refresh ? "?refresh=1" : ""}`),
  start: () => req<LiveSession>("POST", "/api/live/start"),
  stop: () => req<LiveSession>("POST", "/api/live/stop"),
  /** Where sessions run: Kaggle's notebook, or Google Colab (free T4, usually no waiting line). */
  setWhere: (where: "kaggle" | "colab") => req<LiveSession>("POST", "/api/live/where", { where }),
  colabNotebookUrl: "/api/live/colab.ipynb",
};

/** "Kaggle" or "Colab" for messages about the live session. */
export const hostName = (s?: LiveSession | null) => (s?.where === "colab" ? "Colab" : "Kaggle");

export const runListApi = {
  list: () => req<RunList>("GET", "/api/run-list"),
  add: (bid: string) => req<RunList>("POST", `/api/run-list/${bid}`),
  remove: (bid: string) => req<RunList>("DELETE", `/api/run-list/${bid}`),
  /** Send every build to Kaggle, starting a session (and opening its tab) if none is running.
   * Call from a click handler: the tab is opened synchronously so popup blockers allow it. */
  async runAll(sessionActive: boolean): Promise<LiveSession> {
    const tab = sessionActive ? null : window.open("about:blank", "music-studio-kaggle");
    try {
      const r = await req<LiveSession>("POST", "/api/run-list/run");
      if (tab) {
        if (r.started_now && r.url) tab.location.href = r.url;
        else tab.close();
      }
      return r;
    } catch (e) {
      tab?.close();
      throw e;
    }
  },
};

/** Start a live Kaggle session (if none is running) and open its notebook in a new tab.
 * Call from a click handler: the tab is opened synchronously so popup blockers allow it. */
export async function ensureLiveSession(): Promise<LiveSession | null> {
  let st: LiveSession;
  try {
    st = await liveApi.status();
  } catch {
    return null;
  }
  if (!st.configured || st.active) return st;
  const tab = window.open("about:blank", "music-studio-kaggle");
  try {
    const started = await liveApi.start();
    if (tab && started.url) tab.location.href = started.url;
    return started;
  } catch (e) {
    tab?.close();
    throw e;
  }
}

const V = (id: string) => `/api/vocals/${id}`;

export const vocalsApi = {
  list: () => req<VocalsList>("GET", "/api/vocals"),
  upload: (files: File[], quality: string) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("quality", quality);
    return req<{ results: { ok: boolean; filename?: string; error?: string }[]; songs: Song[] }>("POST", "/api/vocals", fd);
  },
  get: (id: string) => req<Song>("GET", V(id)),
  patch: (id: string, body: { name?: string; tags?: Partial<Song["tags"]> }) => req<Song>("PATCH", V(id), body),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", V(id)),
  separate: (id: string, quality?: string) => req<Song>("POST", `${V(id)}/separate`, { quality }),
  cover: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<Song>("POST", `${V(id)}/cover`, fd);
  },
  toRemix: (id: string, stem: SongStem, project_id?: string) =>
    req<{ project_id: string }>("POST", `${V(id)}/to-remix`, { stem, project_id }),
  stemUrl: (id: string, stem: SongStem, ext: "mp3" | "json", v: number) => `${V(id)}/stems/${stem}.${ext}?v=${Math.round(v)}`,
  downloadUrl: (id: string, stem: SongStem, fmt: string, v: number) => `${V(id)}/download/${stem}.${fmt}?v=${Math.round(v)}`,
  coverUrl: (id: string, v: number) => `${V(id)}/cover.jpg?v=${Math.round(v)}`,
};

const C = (id: string) => `/api/cleanup/${id}`;

export const cleanApi = {
  list: () => req<{ songs: CleanSong[] }>("GET", "/api/cleanup"),
  upload: (files: File[], kind: CleanKind, strength: CleanStrength) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("kind", kind);
    fd.append("strength", strength);
    return req<{ results: { ok: boolean; filename?: string; error?: string }[]; songs: CleanSong[] }>("POST", "/api/cleanup", fd);
  },
  get: (id: string) => req<CleanSong>("GET", C(id)),
  rename: (id: string, name: string) => req<CleanSong>("PATCH", C(id), { name }),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", C(id)),
  redo: (id: string, body: { strength?: CleanStrength; kind?: CleanKind }) => req<CleanSong>("POST", `${C(id)}/clean`, body),
  fileUrl: (id: string, stem: "original" | "cleaned", ext: "mp3" | "json", v: number) => `${C(id)}/files/${stem}.${ext}?v=${Math.round(v)}`,
  downloadUrl: (id: string, fmt: string, v: number) => `${C(id)}/download.${fmt}?v=${Math.round(v)}`,
};

export const urls = {
  beatFile: (id: string, vid: string, name: string) => `/api/beats/${id}/versions/${vid}/${name}`,
  cover: (id: string, v?: number) => `${P(id)}/cover.jpg?v=${v ?? 0}`,
  trackPreview: (id: string, tid: string) => `${P(id)}/tracks/${tid}/preview.mp3`,
  trackAudio: (id: string, tid: string, fmt: "mp3" | "wav") => `${P(id)}/tracks/${tid}/audio.${fmt}`,
  transitionPreview: (id: string, bid: string, v: string) => `${P(id)}/plan/transitions/${bid}/preview.mp3?v=${v}`,
  renderFile: (id: string, rid: string, name: string, download = false) =>
    `${P(id)}/renders/${rid}/${name}${download ? "?download=1" : ""}`,
};

const A = (id: string) => `/api/albums/${id}`;

export const albumApi = {
  list: () => req<AlbumListItem[]>("GET", "/api/albums"),
  create: (title: string) => req<Album>("POST", "/api/albums", { title }),
  sources: () => req<AlbumSource[]>("GET", "/api/albums/sources"),
  songSources: () => req<AlbumSongSource[]>("GET", "/api/albums/song-sources"),
  get: (id: string) => req<Album>("GET", A(id)),
  patch: (id: string, body: {
    details?: Partial<AlbumDetails>; titles?: Record<string, string>; favorite?: string | null; remove?: string;
    order?: string[]; length?: Record<string, number>; keep_order?: boolean; trim?: Record<string, boolean>;
  }) => req<Album>("PATCH", A(id), body),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", A(id)),
  addTracks: (id: string, items: ({ bid: string; vid: string } | { sid: string })[]) => req<Album>("POST", `${A(id)}/tracks`, { items }),
  plan: (id: string, seed?: number) => req<Album>("POST", `${A(id)}/plan`, { seed }),
  render: (id: string) => req<Album>("POST", `${A(id)}/render`),
  cover: (id: string, file: Blob, name = "cover.png") => {
    const fd = new FormData();
    fd.append("file", file, name);
    return req<Album>("POST", `${A(id)}/cover`, fd);
  },
  removeCover: (id: string) => req<Album>("DELETE", `${A(id)}/cover`),
  coverUrl: (id: string, v: number) => `${A(id)}/cover.jpg?v=${v}`,
  fileUrl: (id: string, num: string, ext: "mp3" | "flac", v: number) => `${A(id)}/files/${num}.${ext}?v=${v}`,
  kitUrl: (id: string) => `${A(id)}/kit.zip`,
  infoUrl: (id: string) => `${A(id)}/release-info.txt`,
};

const SG = (id: string) => `/api/singing/${id}`;

export const singApi = {
  list: () => req<{ sessions: SingListItem[] }>("GET", "/api/singing"),
  create: (name: string) => req<SingSession>("POST", "/api/singing", { name }),
  get: (id: string) => req<SingSession>("GET", SG(id)),
  patch: (id: string, body: {
    name?: string; settings?: Partial<SingSettings>; nudge?: Partial<Record<SingSlot, number>>;
    place_at?: Partial<Record<SingSlot, number>>; bpm?: number | null;
  }) => req<SingSession>("PATCH", SG(id), body),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", SG(id)),
  upload: (id: string, slot: SingSlot, file: File, recordedOffset?: number) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    if (recordedOffset !== undefined) fd.append("recorded_offset", recordedOffset.toFixed(4));
    return req<SingSession>("POST", `${SG(id)}/inputs/${slot}`, fd);
  },
  fromBeat: (id: string, bid: string, vid: string) => req<SingSession>("POST", `${SG(id)}/inputs/inst/beat`, { bid, vid }),
  removeInput: (id: string, slot: SingSlot) => req<SingSession>("DELETE", `${SG(id)}/inputs/${slot}`),
  make: (id: string) => req<SingSession>("POST", `${SG(id)}/make`),
  trimOptions: (id: string) => req<SingTrimOptions>("GET", `${SG(id)}/trim`),
  trim: (id: string, length: number | null) => req<SingSession>("POST", `${SG(id)}/trim`, { length }),
  inputUrl: (id: string, slot: SingSlot, ext: "mp3" | "json", token: string) => `${SG(id)}/inputs/${slot}.${ext}?v=${token}`,
  outUrl: (id: string, name: string, v: number) => `${SG(id)}/out/${name}?v=${v}`,
  downloadUrl: (id: string, what: "mix" | "vocals", fmt: "mp3" | "wav" | "flac") => `${SG(id)}/download/${what}.${fmt}`,
};

const ED = (id: string) => `/api/editor/${id}`;
export type EditorPatch = Partial<Pick<EditorSession, "name" | "bpm" | "offset" | "beats_per_bar" | "beat_gain" | "tracks" | "settings" | "cuts">> & {
  key?: { tonic: number | null; mode: "major" | "minor" | null };
  samples?: { id: string; name?: string; root?: number }[];
};

export const editorApi = {
  list: () => req<{ sessions: EditorListItem[] }>("GET", "/api/editor"),
  upload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    return req<EditorSession>("POST", "/api/editor", fd);
  },
  fromBeat: (beat_id: string, version_id: string) => req<EditorSession>("POST", "/api/editor/from-beat", { beat_id, version_id }),
  get: (id: string) => req<EditorSession>("GET", ED(id)),
  patch: (id: string, body: EditorPatch) => req<EditorSession>("PATCH", ED(id), body),
  /** Saves on the way out of the page too (the request outlives it). */
  patchKeepalive: (id: string, body: EditorPatch) =>
    fetch(ED(id), { method: "PATCH", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  remove: (id: string) => req<{ ok: boolean }>("DELETE", ED(id)),
  duplicate: (id: string) => req<EditorSession>("POST", `${ED(id)}/duplicate`),
  harmony: (id: string, bpm: number, offset: number, beatsPerBar: number, tonic: number | null, mode: string | null) =>
    req<{ bars: HarmonyBar[] }>("GET", `${ED(id)}/harmony?bpm=${bpm}&offset=${offset}&beats_per_bar=${beatsPerBar}` +
      (tonic != null ? `&tonic=${tonic}&mode=${mode ?? "major"}` : "")),
  parts: (id: string, bpm: number, offset: number, beatsPerBar: number) =>
    req<{ parts: EdPart[] }>("GET", `${ED(id)}/parts?bpm=${bpm}&offset=${offset}&beats_per_bar=${beatsPerBar}`),
  mix: (id: string, wav: Blob) => {
    const fd = new FormData();
    fd.append("file", wav, "mix.wav");
    return req<EditorSession>("POST", `${ED(id)}/mix`, fd);
  },
  fileUrl: (id: string, name: "beat.flac" | "beat.json" | "mix.mp3", v = 0) => `${ED(id)}/files/${name}?v=${v}`,
  downloadUrl: (id: string, fmt: "mp3" | "wav" | "flac") => `${ED(id)}/download.${fmt}`,
  /** Your own sounds: recorded or uploaded, trimmed and levelled by the server. */
  addSample: (id: string, file: Blob, name: string) => {
    const fd = new FormData();
    fd.append("file", file, name);
    return req<EditorSession>("POST", `${ED(id)}/samples`, fd);
  },
  removeSample: (id: string, sid: string) => req<EditorSession>("DELETE", `${ED(id)}/samples/${sid}`),
  sampleUrl: (id: string, sid: string) => `${ED(id)}/samples/${sid}.flac`,
};
