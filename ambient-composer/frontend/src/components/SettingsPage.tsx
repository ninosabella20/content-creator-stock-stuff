import { useEffect, useState } from "react";
import { beatApi, liveApi } from "../api";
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
        <h3>One-time: let the Kaggle tab use your token</h3>
        <p className="muted small">
          The Beat Maker opens a Kaggle notebook called “Music Studio Live” in your browser; you click <b>Run All</b> and it
          makes beats while the tab is open. That notebook needs your token too, stored safely as a Kaggle Secret:
        </p>
        <ol className="how-to">
          <li>On the home page, press <b>Get in line now</b> (or run your run list) so the app creates the notebook (a Kaggle tab opens).</li>
          <li>In that Kaggle tab: <b>Add-ons → Secrets → + Add Secret</b>. Label: <code>KAGGLE_API_TOKEN</code>, value: the
            same token as above. Save, and make sure the switch next to it is <b>on</b> for this notebook.</li>
          <li>Click <b>Run All</b>. From now on, starting a session opens the tab; you just click Run All.</li>
        </ol>
        <p className="muted small">
          The token is stored only on this Mac (in the app's data folder) and is used only to talk to Kaggle. The app keeps a
          private notebook (“Music Studio Live”) and two private datasets (“Music Studio Jobs” / “Results”) in your account.
          Sessions use your free weekly GPU hours (about 30 per week) only while the Kaggle tab runs, and stop by themselves 30
          minutes after their last build.
        </p>
      </div>

      <div className="card stack">
        <h3>Google Colab (optional: a second free GPU)</h3>
        <p className="muted small">
          When Kaggle's waiting line is long, run the same session in Google Colab instead (free T4 GPU, usually no line).
          It uses the same Kaggle connection above to get the builds and send the beats back, so Kaggle still has to be
          set up. Pick <b>Kaggle</b> or <b>Colab</b> on the home page's session bar before you start a session.
        </p>
        <ol className="how-to">
          <li><a className="btn small" href={liveApi.colabNotebookUrl} download>Download the Colab notebook</a> (it has your Kaggle username in it, not your token).</li>
          <li>Open <a href="https://colab.research.google.com/" target="_blank" rel="noreferrer">colab.research.google.com</a>, sign in with Google,
            and choose <b>File → Upload notebook</b> (or the <b>Upload</b> tab) and pick that file. Colab keeps it in your Google Drive, so this is once only.</li>
          <li><b>Runtime → Change runtime type → T4 GPU → Save</b>.</li>
          <li>Click the <b>key icon</b> in Colab's left bar (Secrets) → <b>Add new secret</b>. Name: <code>KAGGLE_API_TOKEN</code>, value: your Kaggle
            token, and switch <b>Notebook access</b> on.</li>
          <li>From then on: choose <b>Colab</b> on the home page and start the session; in the Colab tab open “Music Studio Live (Colab)” from
            your recent notebooks and press <b>Runtime → Run all</b>. Keep the tab open while it works.</li>
        </ol>
        <p className="muted small">
          Colab's free GPU time isn't published and changes with demand; on a busy day it may say no GPU is available (then use Kaggle).
          It also disconnects if the tab is left alone for a long time. It sets the music model up each session (about 3–5 min), the
          same as Kaggle.
        </p>
      </div>
    </div>
  );
}
