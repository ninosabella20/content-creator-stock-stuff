import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Dashboard } from "./components/Dashboard";
import { ProjectView } from "./components/ProjectView";

function parseHash(): { pid: string | null; step: string } {
  const m = location.hash.match(/^#\/p\/([\w-]+)(?:\/(\w+))?/);
  return m ? { pid: m[1], step: m[2] || "tracks" } : { pid: null, step: "tracks" };
}

export function App() {
  const [route, setRoute] = useState(parseHash);
  const [ffmpeg, setFfmpeg] = useState(true);

  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    api.health().then((h) => setFfmpeg(h.ffmpeg)).catch(() => undefined);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  const go = useCallback((pid: string | null, step = "tracks") => {
    location.hash = pid ? `#/p/${pid}/${step}` : "#/";
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <button className="brand" onClick={() => go(null)} aria-label="All projects">
          <svg viewBox="0 0 32 32" width="22" height="22" aria-hidden>
            <path d="M2 16h4l3-9 4 18 4-14 3 8 3-5h7" fill="none" stroke="currentColor" strokeWidth="2.2"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>Ambient Composer</span>
        </button>
        <span className="topbar-note">Extended cinematic compositions from your soundtrack recordings</span>
        <span className="topbar-version" title="Interface build">v{__BUILD__}</span>
      </header>
      {!ffmpeg && (
        <div className="banner error">FFmpeg was not found on the server. Install it and restart the backend.</div>
      )}
      <main className="main">
        {route.pid ? <ProjectView key={route.pid} pid={route.pid} step={route.step} go={go} /> : <Dashboard go={go} />}
      </main>
    </div>
  );
}
