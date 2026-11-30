import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

/** One shared <audio> element for the whole app: starting any preview stops the others. */
interface PlayerState {
  src: string | null;
  playing: boolean;
  time: number;
  duration: number;
  volume: number;
  play: (src: string, at?: number) => void;
  toggle: (src?: string) => void;
  pause: () => void;
  seek: (t: number) => void;
  setVolume: (v: number) => void;
  isCurrent: (src: string) => boolean;
}

const Ctx = createContext<PlayerState | null>(null);

export function PlayerProvider({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLAudioElement | null>(null);
  const [src, setSrc] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVol] = useState(() => {
    try {
      return Number(localStorage.getItem("composer.volume") ?? 0.85);
    } catch {
      return 0.85;
    }
  });

  useEffect(() => {
    const a = new Audio();
    a.preload = "metadata";
    ref.current = a;
    const on = (e: string, f: () => void) => a.addEventListener(e, f);
    on("play", () => setPlaying(true));
    on("pause", () => setPlaying(false));
    on("ended", () => setPlaying(false));
    on("timeupdate", () => setTime(a.currentTime));
    on("durationchange", () => setDuration(isFinite(a.duration) ? a.duration : 0));
    return () => {
      a.pause();
      a.src = "";
    };
  }, []);

  useEffect(() => {
    if (ref.current) ref.current.volume = volume;
    try {
      localStorage.setItem("composer.volume", String(volume));
    } catch {
      /* storage unavailable */
    }
  }, [volume]);

  const play = useCallback((s: string, at?: number) => {
    const a = ref.current!;
    if (a.src !== new URL(s, location.href).href) {
      a.src = s;
      setSrc(s);
      setTime(at ?? 0);
      setDuration(0);
    }
    if (at != null) {
      const go = () => {
        a.currentTime = at;
      };
      if (a.readyState >= 1) go();
      else a.addEventListener("loadedmetadata", go, { once: true });
    }
    a.play().catch(() => setPlaying(false));
  }, []);

  const pause = useCallback(() => ref.current?.pause(), []);
  const isCurrent = useCallback((s: string) => src === s, [src]);
  const toggle = useCallback(
    (s?: string) => {
      const a = ref.current!;
      if (s && s !== src) return play(s);
      if (a.paused) a.play().catch(() => undefined);
      else a.pause();
    },
    [src, play],
  );
  const seek = useCallback((t: number) => {
    const a = ref.current!;
    a.currentTime = t;
    setTime(t);
  }, []);

  return (
    <Ctx.Provider value={{ src, playing, time, duration, volume, play, toggle, pause, seek, setVolume: setVol, isCurrent }}>
      {children}
    </Ctx.Provider>
  );
}

export function usePlayer(): PlayerState {
  const c = useContext(Ctx);
  if (!c) throw new Error("PlayerProvider missing");
  return c;
}
