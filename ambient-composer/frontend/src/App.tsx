import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { BeatView } from "./components/BeatView";
import { CleanupView } from "./components/CleanupView";
import { Dashboard } from "./components/Dashboard";
import { EditorList, EditorPage } from "./components/EditorView";
import { AlbumEditor, DistributionList } from "./components/DistributionView";
import { ProjectView } from "./components/ProjectView";
import { SettingsPage } from "./components/SettingsPage";
import { SingingEditor, SingingList } from "./components/SingingView";
import { VocalsView } from "./components/VocalsView";

type Route = { view: "home" } | { view: "project"; pid: string; step: string } | { view: "beat"; bid: string } | { view: "settings" } | { view: "vocals" } | { view: "cleanup" } | { view: "albums" } | { view: "album"; aid: string } | { view: "singing" } | { view: "sing"; sid: string } | { view: "editor" } | { view: "edit"; eid: string };

function parseHash(): Route {
  const h = location.hash;
  let m = h.match(/^#\/p\/([\w-]+)(?:\/(\w+))?/);
  if (m) return { view: "project", pid: m[1], step: m[2] || "tracks" };
  m = h.match(/^#\/beats\/([\w-]+)/);
  if (m) return { view: "beat", bid: m[1] };
  if (h.startsWith("#/settings")) return { view: "settings" };
  if (h.startsWith("#/vocals")) return { view: "vocals" };
  if (h.startsWith("#/cleanup")) return { view: "cleanup" };
  m = h.match(/^#\/albums\/([\w-]+)/);
  if (m) return { view: "album", aid: m[1] };
  if (h.startsWith("#/albums")) return { view: "albums" };
  m = h.match(/^#\/singing\/([\w-]+)/);
  if (m) return { view: "sing", sid: m[1] };
  if (h.startsWith("#/singing")) return { view: "singing" };
  m = h.match(/^#\/editor\/([\w-]+)/);
  if (m) return { view: "edit", eid: m[1] };
  if (h.startsWith("#/editor")) return { view: "editor" };
  return { view: "home" };
}

export function App() {
  const [route, setRoute] = useState<Route>(parseHash);
  const [ffmpeg, setFfmpeg] = useState(true);

  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    api.health().then((h) => setFfmpeg(h.ffmpeg)).catch(() => undefined);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  const nav = useCallback((hash: string) => {
    location.hash = hash;
  }, []);
  const goProject = useCallback((pid: string | null, step = "tracks") => nav(pid ? `#/p/${pid}/${step}` : "#/"), [nav]);

  return (
    <div className="app">
      <header className="topbar">
        <button className="brand" onClick={() => nav("#/")} aria-label="Home">
          <svg viewBox="0 0 32 32" width="22" height="22" aria-hidden>
            <path d="M2 16h4l3-9 4 18 4-14 3 8 3-5h7" fill="none" stroke="currentColor" strokeWidth="2.2"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>Music Studio</span>
        </button>
        <span className="topbar-note">Beat Maker · Editor · Singing Studio · Remix · Vocal Remover · Clean Up · Distribution</span>
        <button className="btn ghost small topbar-settings" onClick={() => nav("#/settings")}>Settings</button>
        <span className="topbar-version" title="Interface build">v{__BUILD__}</span>
      </header>
      {!ffmpeg && (
        <div className="banner error">FFmpeg was not found on the server. Install it and restart the backend.</div>
      )}
      <main className="main">
        {route.view === "project" && <ProjectView key={route.pid} pid={route.pid} step={route.step} go={goProject} />}
        {route.view === "beat" && <BeatView key={route.bid} bid={route.bid} go={nav} />}
        {route.view === "settings" && <SettingsPage go={nav} />}
        {route.view === "vocals" && <VocalsView go={nav} />}
        {route.view === "cleanup" && <CleanupView go={nav} />}
        {route.view === "albums" && <DistributionList go={nav} />}
        {route.view === "album" && <AlbumEditor key={route.aid} aid={route.aid} go={nav} />}
        {route.view === "singing" && <SingingList go={nav} />}
        {route.view === "sing" && <SingingEditor key={route.sid} sid={route.sid} go={nav} />}
        {route.view === "editor" && <EditorList go={nav} />}
        {route.view === "edit" && <EditorPage key={route.eid} eid={route.eid} go={nav} />}
        {route.view === "home" && <Dashboard go={nav} />}
      </main>
    </div>
  );
}
