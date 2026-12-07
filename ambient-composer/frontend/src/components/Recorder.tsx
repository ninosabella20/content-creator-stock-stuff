import { useEffect, useRef, useState } from "react";
import { usePlayer } from "../player";
import { fmtTime } from "../util";

/**
 * Record a vocal take in the page while the instrumental plays (in headphones).
 *
 * The beat is played and the microphone is captured on the same AudioContext clock, so the song time of
 * every recorded sample is known: offset = start position + (first sample's clock time - beat's start
 * time) - (output + input latency the browser reports). The server then fine-tunes that by up to 120 ms.
 * The take is kept as raw 32-bit float PCM (no compression, no browser voice processing) and sent as WAV.
 */
const WORKLET = `
class Rec extends AudioWorkletProcessor {
  constructor() { super(); this.on = true; this.buf = []; this.n = 0; this.first = -1;
    this.port.onmessage = (e) => { if (e.data === "stop") { this.flush(); this.on = false; this.port.postMessage({ done: true }); } }; }
  flush() { if (!this.n) return; const out = new Float32Array(this.n); let o = 0;
    for (const b of this.buf) { out.set(b, o); o += b.length; }
    this.port.postMessage({ first: this.first, data: out }, [out.buffer]); this.buf = []; this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch && this.on) { if (this.first < 0) this.first = currentFrame; this.buf.push(ch.slice(0)); this.n += ch.length;
      if (this.n >= 4096) this.flush(); }
    return this.on;
  }
}
registerProcessor("rec", Rec);`;

const PREROLL = 1.5; // seconds between pressing Record and the beat starting (count-down)
const bufCache = new Map<string, Promise<AudioBuffer>>();

function decodeOnce(ctx: AudioContext, url: string) {
  if (!bufCache.has(url)) {
    bufCache.set(url, fetch(url).then((r) => r.arrayBuffer()).then((b) => ctx.decodeAudioData(b)));
  }
  return bufCache.get(url)!;
}

function wavFloat32(samples: Float32Array, sr: number): Blob {
  const h = new ArrayBuffer(44);
  const v = new DataView(h);
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 4, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 3, true); v.setUint16(22, 1, true);
  v.setUint32(24, sr, true); v.setUint32(28, sr * 4, true); v.setUint16(32, 4, true); v.setUint16(34, 32, true);
  str(36, "data"); v.setUint32(40, samples.length * 4, true);
  return new Blob([h, samples.buffer as ArrayBuffer], { type: "audio/wav" });
}

type Phase = "setup" | "countdown" | "recording" | "review";

export function Recorder({ label, instUrl, instDuration, othersUrl, othersLabel, onUse, onClose }: {
  label: string;
  instUrl: string;
  instDuration: number;
  othersUrl?: string; // the last mix's vocals, to sing background parts against
  othersLabel?: string;
  onUse: (file: File, offset: number) => Promise<void>;
  onClose: () => void;
}) {
  const player = usePlayer();
  const [phase, setPhase] = useState<Phase>("setup");
  const [startAt, setStartAt] = useState(0);
  const [withOthers, setWithOthers] = useState(!!othersUrl);
  const [beatVol, setBeatVol] = useState(0.8);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [level, setLevel] = useState(0);
  const [clipped, setClipped] = useState(false);
  const [pos, setPos] = useState(0);
  const [count, setCount] = useState(0);
  const [take, setTake] = useState<{ blob: Blob; url: string; offset: number; seconds: number; peak: number } | null>(null);
  const [saving, setSaving] = useState(false);
  const live = useRef<{
    ctx: AudioContext; stream: MediaStream; node: AudioWorkletNode; srcs: AudioBufferSourceNode[];
    chunks: Float32Array[]; first: number; tStart: number; startAt: number; latency: number; timer: number; stopped: boolean;
  } | null>(null);
  const review = useRef<HTMLAudioElement>(null);

  const secure = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;

  useEffect(() => {
    if (!secure) return;
    navigator.mediaDevices.enumerateDevices().then((d) => setDevices(d.filter((x) => x.kind === "audioinput"))).catch(() => undefined);
  }, [secure]);
  useEffect(() => () => { teardown(); if (take) URL.revokeObjectURL(take.url); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function teardown() {
    const l = live.current;
    if (!l) return;
    window.clearInterval(l.timer);
    l.srcs.forEach((s) => { try { s.stop(); } catch { /* not started */ } });
    l.stream.getTracks().forEach((t) => t.stop());
    l.ctx.close().catch(() => undefined);
    live.current = null;
  }

  async function start() {
    setErr(null);
    setClipped(false);
    player.pause();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          deviceId: deviceId ? { exact: deviceId } : undefined, channelCount: 1,
          // a singing voice, not a phone call: no echo cancelling, noise gating or automatic level
          echoCancellation: false, noiseSuppression: false, autoGainControl: false,
        },
      });
      navigator.mediaDevices.enumerateDevices().then((d) => setDevices(d.filter((x) => x.kind === "audioinput"))).catch(() => undefined);
      const ctx = new AudioContext({ latencyHint: "interactive" });
      await ctx.resume();
      const [beat, others] = await Promise.all([
        decodeOnce(ctx, instUrl),
        withOthers && othersUrl ? decodeOnce(ctx, othersUrl) : Promise.resolve(null),
      ]);
      await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" })));
      const mic = ctx.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(ctx, "rec", { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1, channelCountMode: "explicit" });
      const mute = ctx.createGain();
      mute.gain.value = 0;
      mic.connect(node).connect(mute).connect(ctx.destination);
      const chunks: Float32Array[] = [];
      const tStart = ctx.currentTime + PREROLL;
      const srcs: AudioBufferSourceNode[] = [];
      const play = (buf: AudioBuffer, gain: number) => {
        const src = ctx.createBufferSource();
        src.buffer = buf;
        const g = ctx.createGain();
        g.gain.value = gain;
        src.connect(g).connect(ctx.destination);
        src.start(tStart, Math.min(startAt, buf.duration - 0.1));
        srcs.push(src);
      };
      play(beat, beatVol);
      if (others) play(others, 0.9);
      const settings = stream.getAudioTracks()[0]?.getSettings() as MediaTrackSettings & { latency?: number };
      const latency = (ctx.outputLatency || 0) + (ctx.baseLatency || 0) + (settings?.latency || 0);
      const l = { ctx, stream, node, srcs, chunks, first: -1, tStart, startAt, latency, timer: 0, stopped: false };
      live.current = l;
      node.port.onmessage = (e) => {
        if (e.data.done) return finish();
        if (l.first < 0) l.first = e.data.first;
        const d: Float32Array = e.data.data;
        chunks.push(d);
        let pk = 0;
        for (let i = 0; i < d.length; i++) pk = Math.max(pk, Math.abs(d[i]));
        setLevel((v) => Math.max(pk, v * 0.85));
        if (pk >= 0.99) setClipped(true);
      };
      setPhase("countdown");
      l.timer = window.setInterval(() => {
        const t = ctx.currentTime - tStart;
        if (t < 0) { setCount(Math.ceil(-t)); return; }
        setPhase("recording");
        setPos(startAt + t);
        setLevel((v) => v * 0.9);
        if (startAt + t > instDuration + 1) stop();
      }, 100);
    } catch (e: any) {
      teardown();
      setErr(e?.name === "NotAllowedError"
        ? "The browser wasn't allowed to use the microphone. Allow it (the icon in the address bar) and try again."
        : `Couldn't start recording: ${e?.message || e}`);
      setPhase("setup");
    }
  }

  function stop() {
    const l = live.current;
    if (!l || l.stopped) return;
    l.stopped = true;
    l.node.port.postMessage("stop");
  }

  function finish() {
    const l = live.current;
    if (!l) return;
    const n = l.chunks.reduce((a, c) => a + c.length, 0);
    const all = new Float32Array(n);
    let o = 0;
    for (const c of l.chunks) { all.set(c, o); o += c.length; }
    const sr = l.ctx.sampleRate;
    // song time of the take's first sample
    const offset = l.startAt + (l.first / sr - l.tStart) - l.latency;
    let peak = 0;
    for (let i = 0; i < n; i++) peak = Math.max(peak, Math.abs(all[i]));
    teardown();
    if (n < sr * 2) {
      setErr("That take was too short. Record at least a couple of seconds.");
      setPhase("setup");
      return;
    }
    const blob = wavFloat32(all, sr);
    setTake({ blob, url: URL.createObjectURL(blob), offset, seconds: n / sr, peak });
    setPhase("review");
  }

  const discard = () => {
    if (take) URL.revokeObjectURL(take.url);
    setTake(null);
    setPhase("setup");
  };

  if (!secure)
    return (
      <div className="recorder card">
        <p className="warn-text small">
          Recording needs the app opened as <b>http://localhost</b> (or https). Open it on this Mac from the start icon, or upload a
          recording instead.
        </p>
        <button className="btn small" onClick={onClose}>Close</button>
      </div>
    );

  return (
    <div className="recorder card stack">
      <div className="row">
        <b className="grow">Record {label.toLowerCase()}</b>
        {phase !== "recording" && phase !== "countdown" && <button className="btn ghost small" onClick={() => { discard(); onClose(); }}>Close</button>}
      </div>
      {phase === "setup" && (
        <>
          <p className="muted small">
            Put on <b>headphones</b> so only your voice is recorded (wired is best: Bluetooth adds a delay). The beat plays in your
            headphones; sing along, then press Stop. Your take goes through the same tuning and mixing as an upload.
          </p>
          <div className="row wrap">
            <label className="row small">
              <span className="muted">Start from</span>
              <select className="select" value={startAt} onChange={(e) => setStartAt(Number(e.target.value))} aria-label="Start from">
                {Array.from({ length: Math.max(1, Math.floor(instDuration / 15)) }, (_, i) => i * 15).map((t) => (
                  <option key={t} value={t}>{t === 0 ? "the beginning" : fmtTime(t)}</option>
                ))}
              </select>
            </label>
            {devices.length > 1 && (
              <label className="row small">
                <span className="muted">Microphone</span>
                <select className="select" value={deviceId} onChange={(e) => setDeviceId(e.target.value)} aria-label="Microphone">
                  <option value="">Default</option>
                  {devices.map((d, i) => <option key={d.deviceId || i} value={d.deviceId}>{d.label || `Microphone ${i + 1}`}</option>)}
                </select>
              </label>
            )}
            <label className="row small">
              <span className="muted">Beat volume</span>
              <input type="range" min={0.1} max={1} step={0.05} value={beatVol} onChange={(e) => setBeatVol(Number(e.target.value))} />
            </label>
            {othersUrl && (
              <label className="check small">
                <input type="checkbox" checked={withOthers} onChange={(e) => setWithOthers(e.target.checked)} />
                <span>Hear {othersLabel || "the vocals from the last mix"}</span>
              </label>
            )}
          </div>
          <div className="row">
            <span className="grow" />
            <button className="btn primary rec-btn" onClick={start}><span className="rec-dot" /> Record</button>
          </div>
        </>
      )}
      {(phase === "countdown" || phase === "recording") && (
        <div className="stack">
          <div className="row">
            <span className={"rec-dot" + (phase === "recording" ? " live" : "")} />
            <b className="grow">{phase === "countdown" ? `Starting in ${count}…` : `Recording · ${fmtTime(pos)} / ${fmtTime(instDuration)}`}</b>
            <button className="btn danger" onClick={stop}>■ Stop</button>
          </div>
          <div className="meter" aria-label="Microphone level"><span style={{ width: `${Math.min(100, level * 100)}%` }} className={level > 0.9 ? "hot" : ""} /></div>
          {clipped && <span className="warn-text small">Too loud: the take is clipping. Back off the mic or turn its input level down, then record again.</span>}
          {phase === "recording" && level < 0.01 && pos - startAt > 3 && <span className="warn-text small">Hardly any sound from the microphone. Is the right one selected?</span>}
        </div>
      )}
      {phase === "review" && take && (
        <div className="stack">
          <div className="row wrap">
            <audio ref={review} src={take.url} controls className="grow take-audio" />
            <span className="muted small">{fmtTime(take.seconds)} · starts at {fmtTime(Math.max(0, take.offset))} in the song</span>
          </div>
          {take.peak >= 0.99 && <span className="warn-text small">This take clips in places. Recording again a little quieter will sound better.</span>}
          {take.peak < 0.05 && <span className="warn-text small">This take is very quiet. Move closer or turn the mic's input level up.</span>}
          <div className="row">
            <button className="btn ghost" onClick={discard}>Record again</button>
            <span className="grow" />
            <button className="btn primary" disabled={saving} onClick={async () => {
              setSaving(true);
              setErr(null);
              try {
                await onUse(new File([take.blob], "take.wav", { type: "audio/wav" }), take.offset);
                discard();
                onClose();
              } catch (e: any) {
                setErr(e.message);
              }
              setSaving(false);
            }}>{saving ? "Saving…" : `Use this take as the ${label.toLowerCase()}`}</button>
          </div>
        </div>
      )}
      {err && <div className="banner error">{err}</div>}
    </div>
  );
}
