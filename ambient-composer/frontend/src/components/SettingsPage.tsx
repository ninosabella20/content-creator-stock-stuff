import { useEffect, useState } from "react";
import { beatApi } from "../api";
import type { AppSettings } from "../types";

export function SettingsPage({ go }: { go: (hash: string) => void }) {
  const [s, setS] = useState<AppSettings | null>(null);
  const [username, setUsername] = useState("");
  const [token, setToken] = useState("");
  const [msg, setMsg] = useState<{ kind: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    beatApi.settings().then((x) => { setS(x); setUsername(x.kaggle.username); });
  }, []);

  const save = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await beatApi.saveKaggle(username, token || undefined);
      setS(r);
      setToken("");
      const t = await beatApi.testKaggle();
      setMsg({ kind: "ok", text: `Connected to Kaggle as ${t.username}.` });
    } catch (e: any) {
      setMsg({ kind: "error", text: e.message });
    }
    setBusy(false);
  };

  return (
    <div className="stack settings-page">
      <header className="step-header">
        <div>
          <h2>Settings</h2>
          <p className="muted">The Beat Maker generates music on a free GPU in your own Kaggle account. Nothing here costs money.</p>
        </div>
        <button className="btn ghost" onClick={() => go("#/")}>← Back</button>
      </header>
      <div className="card stack">
        <h3>Kaggle connection</h3>
        <ol className="how-to">
          <li>Sign in at <a href="https://www.kaggle.com/settings" target="_blank" rel="noreferrer">kaggle.com/settings</a>. Under <b>Phone verification</b>, verify your number if you haven't — Kaggle needs it before notebooks may use a GPU and the internet.</li>
          <li>On the same page, under <b>API</b>, click <b>Generate New Token</b> and copy it.</li>
          <li>Paste it below with your Kaggle username (shown in your profile URL: kaggle.com/<i>username</i>).</li>
        </ol>
        <div className="row">
          <label className="small grow">Kaggle username
            <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
          </label>
          <label className="small grow">API token {s?.kaggle.has_token && <span className="muted">(saved — paste a new one to replace it)</span>}
            <input className="input" type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off"
              placeholder={s?.kaggle.has_token ? "••••••••" : "paste the token"} />
          </label>
        </div>
        <div className="row">
          <button className="btn primary" disabled={busy || !username.trim() || (!token && !s?.kaggle.has_token)} onClick={save}>
            {busy ? "Checking…" : "Save and test"}
          </button>
          {msg && <span className={msg.kind === "ok" ? "ok-text" : "err-text"}>{msg.text}</span>}
        </div>
        <p className="muted small">
          The token is stored only on this Mac (in the app's data folder) and is used only to talk to Kaggle. The app creates one
          private notebook in your account called “Music Studio Beat Maker” and reuses it for every run; it uses part of your weekly
          free GPU hours (about 30 per week).
        </p>
      </div>
    </div>
  );
}
