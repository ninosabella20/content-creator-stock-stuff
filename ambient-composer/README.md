# Music Studio

Turns 3–20 recordings from one film, series or game soundtrack into **one continuous cinematic
ambient composition** (15–120 min, default 60). It is not a playlist or a loop tool: it analyses
the recordings, finds compatible passages and recurring themes, plans a dramatic arc, and renders
the result with transitions chosen for each junction.

```
upload ─► decode (FFmpeg) ─► analysis (librosa) ─► compatibility ─► plan ─► you review/edit/approve
      ─► render (DSP) ─► master (−16 LUFS, −1.2 dBTP) ─► WAV 24-bit + MP3 320 kbps ─► player
```

## Beat Maker (new)

Generates **new instrumental beats** from a description – genre, mood, tempo, key, length,
instruments, free text, or the measured feel of a reference track you drop in (analysed locally;
only its tempo, key and character are used). Each run makes 1–4 versions; you play them, ♥ the
ones you like, give feedback (quick chips such as *Slower*, *More bass*, *No piano*, plus free
text) and regenerate. Versions download as MP3, WAV or FLAC, or go straight into a Remix project.

It runs the open-source **ACE-Step 1.5** model (MIT licence) on a **free GPU in your own Kaggle
account** – nothing is paid. Set it up once under *Settings*: verify your phone number on Kaggle
(needed for GPU + internet in notebooks), click *Generate New Token* under *API* at
kaggle.com/settings, paste it with your username.

**Run list.** Kaggle's free GPU often has a waiting line, so builds are prepared first: set up a beat
and press **Add to run list** (up to 8 builds, each with its own settings). On the home page,
**Start Kaggle session & run all** opens a private notebook ("Music Studio Live") in a browser tab;
click **Run All** there (not *Save Version*) and keep the tab open. Once Kaggle gives it a GPU, the
builds run back to back and each beat's page fills with its versions. While the session is up,
Generate and Regenerate go straight to it, so you can tweak and rerun. *Get in line now* starts a
session early, so you can keep preparing builds while you wait for the GPU. On a T4 the model sets up
in ~3–5 min per session (a little longer the first time, for the XL model), then each take of a 3-minute version takes
~2½–4 min (Best of 2 doubles that; versions are
3–7 minutes long, and a 7-minute one takes roughly twice a 3-minute one's time, made one at a time). The one-time
Kaggle Secret `KAGGLE_API_TOKEN` (Add-ons → Secrets) lets that tab talk to the app. Sessions use the
~30 free GPU hours per week and stop by themselves 30 minutes after their last build finished (the
app shows the countdown).

**Or run it in Google Colab.** When Kaggle's line is long, switch the session bar on the home page from
*Kaggle* to *Colab*. The same notebook runs on Colab's free T4 (usually no waiting line) and still
gets builds and sends beats back through your Kaggle datasets, so nothing goes through a tunnel. One-time
setup (Settings → Google Colab): download the Colab notebook, upload it in Colab (File → Upload
notebook), set Runtime → Change runtime type → T4 GPU, and add the secret `KAGGLE_API_TOKEN` (key icon,
Notebook access on). Then *Start in Colab* opens Colab; open "Music Studio Live (Colab)" and press
Runtime → Run all. Colab's free GPU time isn't published and it may say none is free on a busy day.
Artist and song names mean nothing to the model – describe the sound instead.

**How it aims for a finished sound (the ideas behind Suno-style results).** Suno itself is closed and
has no free API or free release rights, so its known practices are built in on top of the open model:

* **Tag-style prompts.** What the model is told is a short list of tags, as both Suno's and ACE-Step's
  guides recommend: genre, that genre's instruments and their character (e.g. trap → *hard-hitting 808
  bass, crisp rolling hi-hats, snappy snares*), mood, your instruments and words, then the production
  (*polished modern mix*, *warm analog mix*...). Tempo and key go as their own settings, and the old
  "No vocals" text is gone, since mentioning vocals at all nudges the model towards them.
* **A real song form, with a hook.** Each version gets a song form in the lyrics field, which is how Suno
  and ACE-Step steer an instrumental. Beats get `[Intro - filtered bell melody] [Hook - bell melody hook,
  full beat] [Verse 1 - stripped back, drums and bass] [Hook] [Verse 2 - new drum pattern,
  counter-melody] [Bridge - half-time breakdown] [Hook - biggest, extra layers] [Outro]`. Pop and rock
  styles get verse, pre-chorus (a build), chorus, a stripped bridge and a bigger final chorus. Club styles
  get build and drop, film styles a theme and a climax. Longer songs play the verse-and-chorus stretch
  again before the bridge.
* **A signature hook for every version.** Each version picks one instrument to carry a memorable hook
  that comes back in every chorus: the instruments you typed come first, otherwise the genre's own
  (e.g. bell melody, dark piano or plucked synth for trap; clean guitar or airy synth for melodic rap;
  an electric guitar riff for alt rock). Versions get different hook instruments, and each version card
  shows its hook. Every caption also asks for a dynamic arrangement, sections that clearly change, drum
  fills, risers and ear candy. New genres: *Melodic rap*, *Indie pop*, *Pop rock*, *Alt rock*.
* Each version's arrangement direction changes the matching sections (e.g. every verse).
* **Larger model.** On Kaggle's 16 GB T4 the notebook uses ACE-Step's **XL turbo** model (4 billion
  parameters, "higher audio quality"), with its decoder and the planning model waiting in normal memory
  between uses. If XL doesn't load, runs out of GPU memory or returns broken audio, the session switches
  to the standard model by itself. Colab's free machine has too little memory for XL and uses the
  standard model. Each version shows which model made it.
* **Best of several takes.** *Takes per version* (1, Best of 2 (default), Best of 3) makes that many takes
  of each version and keeps the one that scores best on clean audio: no dropouts, no clipping or
  squashing, a balanced tone, no steady hiss, a clear groove near the asked tempo, some movement over the
  song, healthy stereo, and a song structure (sections that clearly change and differ in weight, so a
  take that loops one idea loses). The score (0–100) is shown on each version. More takes take longer.
* **Mastering.** Every version is lightly mastered on your Mac: rumble below 28 Hz removed, bass in
  mono below 120 Hz, a gentle top-end ease only when the take is unusually fizzy, then about −12 LUFS
  with a true-peak limiter at −1 dBTP (never more than 5 dB of limiting, so drums stay punchy). The
  model's untouched output is kept next to it as `raw.flac`.

**Reference tracks.** Drop a song or video at the top of a beat. On your Mac the app takes its
busiest 30 s (vocals removed first when the Vocal Remover's Fast model is downloaded) and measures
tempo, key, the repeating chord loop, the drum pattern (kick on every beat or not, where the
snare/clap falls, hi-hat rate and rolls, swing ratio), sub-bass share, tone, stereo width and the
energy arc; it suggests genres (with the reasons) and moods, and fills in tempo, key, genre, mood,
instruments and description. With the Kaggle tab running, the music model itself then listens to
the clip and describes it in its own words (tempo, key, metre and a caption); that caption, minus
anything about vocals, can be added to what the model is told. The clip can also be sent with
each run as a sound reference (ACE-Step's reference audio), on by default and switchable. Genre and
drum readings are rules of thumb on measurements: tested on synthetic trap / house / boom-bap
patterns with known answers, less certain on dense real mixes – the page shows the evidence.

## Editor

Add your own instruments on top of a beat and place every note yourself. Open it from the home page
(**Open Editor**) or from any Beat Maker version (**Open in Editor**), or drop in any audio file.

- **Write a part for me (the easy way).** Press **+ Add instrument** and pick a sound (with *Write a part
  for me* ticked, the default). The app writes a part for the whole song and plays the song with it right
  away, from just before the loudest part. The part follows the beat itself: the chord of every bar (found
  by listening), the tempo, and the song's parts (less in the intro, outro and quiet bars, the most in the
  loud parts; a melody repeats in every repeat of a section, like a hook). The panel that opens lets you
  pick what it plays (*Chords*, *Pad*, *Bass line*, *Arpeggio*, *Melody*, *Drums*, *Accents*; the
  instrument's natural one is chosen for you), *Simpler / Normal / Busier*, **↻ Try another** for a new
  take on the same idea, *Quieter / Louder*, then **✓ Keep it** or **✕ Remove**. Every note can still be
  edited below, and an existing track gets the same with **✨ Write a part for me** above its notes.
  Untick *Write a part for me* to get an empty track instead.

- **The grid.** When a beat is opened, its tempo, where bar 1 starts and its key are found
  automatically (tested on trap, house and boom-bap beats with silence of 0–1 s before the first hit:
  27 of 27 bar-1 positions within 25 ms). Notes are placed in bars and beats, so they land on the
  beat. If the tempo reads half or double, use ×2 / ÷2. If notes feel early or late, nudge *Bar 1 at*
  by 10 ms or move it a beat. *Reset to detected* goes back.
- **Sounds** (all made in the browser, nothing to download): 82 instruments and 8 kits with
  114 hits, in groups you can browse or search ("cup", "conga", "choir", "riser"…), each with
  a ▶ to hear it before adding it:
  - *Keys*: piano, electric piano, lo-fi keys, Wurlitzer, organ, harpsichord, clavinet, toy piano,
    music box, celesta, accordion.
  - *Mallets & bells*: bells, marimba, vibraphone, xylophone, glockenspiel, kalimba, steel drum,
    handpan, tubular bells, gamelan.
  - *Guitars & plucked*: nylon, steel-string, electric and distorted guitar, banjo, mandolin, harp,
    koto, sitar, ukulele, pizzicato strings.
  - *Strings & orchestra*, *Winds & brass*, *Voices* (choir "aah"/"ooh", solo voice, hum, vocal
    chops, talk box), *Synth* (supersaw, pads, chiptune, house organ…), *Bass* (upright, slap, sub,
    808, reese, acid, wobble that follows the tempo, FM, chip).
  - *Found sounds*: tapped glasses, tapped cups, blown bottles, a singing wine glass and pots & pans,
    all playable as tuned instruments, plus the **Kitchen & desk** kit: cup tap, mug knock, glass
    clink, bottle tap, cork pop, spoon on pan, pot lid, tin can, table knock, desk slap, cardboard
    box, pencil tap, keys jingle, a bouncing coin, water drop, paper rustle.
  - *Kits*: studio, 808, 909, lo-fi (with brushes and vinyl crackle), **Body & beatbox** ("Hey!",
    beatbox "ts"/"k"/"pff"/"b", cheek pop, tongue click, snaps, claps, thigh slap, knuckle knock,
    chest thump, stomp), **World percussion** (congas, bongos, djembe, cajón, tabla, taiko,
    timbale, cowbell, agogô, claves, guiro, shakers, tambourine, triangle) and **FX** (riser,
    downlifter, impact, sub drop, whoosh, reverse cymbal, scratch, air horn, siren, laser, glitch,
    power down, 8-bit jump and pickup, heartbeat, rain stick). Risers and rain sticks last as long as
    the note you draw.
  - **Your sounds**: record a sound with the microphone (tap a cup, knock on the table, hum) or
    upload audio files. Silence is trimmed, the level evened out, and a sound with a clear note is
    tuned so it plays in key. Add one as an instrument, played at any pitch, or add **Your kit**: all
    of them as drum pads. You can rename them or change the note each one sounds at.

  Every track has **Pitch / Transpose** (±12 semitones: a lower cup, a higher knock). Grooves work on
  every kit with drum parts: the knock plays the kick, the desk slap the snare, the cup taps the hats.
  Switching a track from one kit to another keeps its groove. Up to 24 tracks.
- **Placing notes.** A piano roll per track: click to add, drag to move, drag the end to stretch,
  double-click or right-click to delete, drag on empty space to select several, ⌘D to duplicate,
  ⌘C / ⌘V to copy and paste at the playhead, arrows to move. The bottom strip sets how hard each note
  is played. Rows outside the key are shaded, *Keep in key* moves notes onto the key's notes, and
  *Chord / 7th chord* places a whole chord built from the key. Drums use a grid: click to add a hit,
  click it again to remove it. The beat's waveform runs along the top so you can see its hits.
  *Add a groove…* (kits) and *Add chords…* (other instruments) fill the bars in view with a
  starting point to edit.
- **How it's played**, per track: as written, strummed (down/up, adjustable speed), arpeggio up /
  down / up-and-down, or repeated (hi-hat rolls, stabs) at 1/4 to 1/32 notes or triplets; swing on
  8ths or 16ths; humanize (small timing and loudness changes); note length (short to long); soft
  start; octave; tone (darker to brighter); reverb; echo; volume; left/right; mute and solo.
- **Keep or remove parts of the beat.** The strip under the bar numbers shows the beat's parts, found
  by listening (where the sound, chords, loudness or drums change for a while), on bar lines: *Intro*,
  *A*, *B*, *A* again, *Outro*… Click a part, or drag along the bar numbers to choose any bars, then
  *✂ Remove* (left out of the song), *Keep only these* (everything before and after goes), or *↺ Bring
  back*. Removed bars are shown dark and hatched, playback jumps over them, and the export leaves them
  out: the kept parts are joined back to back on the bar line, with a 12-ms crossfade so there's no
  click. Notes you placed in a removed part go with it; the song's new length is shown. Undo works, and
  nothing is deleted from the beat itself, so anything removed can be brought back.
- **Listening.** Play from anywhere, loop chosen bars (drag along the bar numbers), click track on
  or off, the beat's own volume. Every change is heard straight away and saved automatically, with
  undo and redo (⌘Z / ⇧⌘Z).
- **Export** renders the beat (without the parts you removed) and every track offline, with the same code that plays it in the
  browser, so the file sounds exactly like what you heard. It comes as MP3 (320 kbps), WAV or FLAC. If
  the mix would clip, the whole mix is turned down a little instead (the page says by how much). The
  beat itself is kept at its own level unless you change the *Beat* slider.

## Singing Studio

Sing over a beat and get the finished song. Upload the **instrumental** (or pick a Beat Maker
version), your **lead vocal**, and up to **three background vocals** (harmonies, doubles, ad-libs);
audio or video, any format.

**Trim the beat first** (optional, ✂ *Trim* on the instrumental): pick a length from 2:40 to 7:00
from a menu of the beat's best cuts: whole phrases taken out between bar lines that sound alike, or
an early ending that winds down and rings out (the same cuts the album planner uses). Do it before
adding vocals, since the vocals are placed on the beat as it is; once a vocal is in, remove it to
trim again. *Use the full beat* undoes it.

*Make the song* then, for each vocal:

* **Places it.** If the beat can be heard in the recording (sung with it playing out loud, or a bounce
  with the beat in it), the recording is lined up on that to the sample, then the beat is taken out
  with the Vocal Remover's model. Otherwise it goes where its melody fits the instrumental's chords
  and its rhythm fits the beat; a take about as long as the beat is assumed to start with it, and
  only the recording latency is found. Background vocals also follow the lead. When other spots fit
  about as well (a looped beat), they're offered as one-click buttons, and ±bar / ±beat / ±10 ms
  buttons move any vocal by hand.
* **Tightens timing** (optional): each phrase moves up to 60 ms towards the 16th-note grid, only when
  that clearly helps.
* **Tunes it.** Pitch is tracked (pYIN) and every note is moved onto the nearest note of the beat's
  key, or onto an out-of-key note the backing is playing right then. *Natural* keeps your slides and
  vibrato; *Hard* snaps to each note (the auto-tune effect). The pitch is shifted by reading the
  voice back slightly faster or slower (band-limited resampling) and stepping back or forward by
  exactly one pitch period, crossfaded, whenever the timing drifts; that happens only on steady
  vowels. It keeps the voice smooth and clean: the older grain-by-grain shifter (TD-PSOLA) left a
  rough, buzzy layer between the harmonics even on tiny corrections. Where nothing is corrected the
  voice is left bit for bit as it was, so timing and the voice's character stay. The tracker's slips (a few frames where it loses the voice,
  or jumps an octave) are mended first, so a held line stays one smooth line instead of coming out
  choppy, and every note change, even in *Hard*, glides over at least 30 ms.
* **Cuts what's way off.** Notes too far off to fix (85+ cents, or 45+ cents when the note they'd
  snap to isn't in the chord), and stretches where the pitch never settles, are faded out (fast
  runs and leaps that settle on each note, up to ~7 notes a second, are kept); a phrase
  that's mostly off is muted. Everything cut is listed with its time and reason (click to hear it as
  sung). *Never / Only way off / Strict* sets how picky this is.
* **Mixes the song.** Vocal chain: high-pass, two-stage compression, de-esser, presence, reverb and a
  dotted-8th echo synced to the tempo. Background vocals are panned left / right / wide and sit 7 dB
  behind the lead. The beat dips 1.5 dB under the lead. Mastered to −14 LUFS, peaks under −1 dBTP.

Listen to *Song*, *Vocals, tuned*, *Vocals as sung* and *Instrumental* at the same spot, then
download the song (WAV, FLAC, MP3) or the vocals alone. The beat's tempo and key are shown; if the
tempo is read at half or double speed, fix it with ×2 / ÷2. Runs on your Mac, free.

## Distribution

Put Beat Maker versions and Singing Studio songs together as a release (single, EP or album) that is ready to upload to
RouteNote's free plan, which sends it to Spotify, Apple Music and the other stores.

* **Lengths.** Each song is shortened by taking whole phrases out of its middle between two bar
  lines that sound alike, joined with a beat-matched crossfade, so it keeps its own intro and ending,
  or by ending early on a bar line. The lengths follow these rules: all at least 3 s apart, every one
  between 2:40 and 7:00, at most one at 6:55 or longer, and the ★ favourite among the longest (a song
  can't get longer than it is, so 3-minute songs stay between 2:40 and their own length). *Re-plan*
  gives a new set; each track's length can also be picked from a menu of its best cuts.
* **Trim or keep.** Each track has a switch: *App trims it* (the rules above) or *Keep as is* (its own
  length, outside the length rules; only "no two lengths the same" still applies to it). Finished
  Singing Studio songs can go on a release too; they start as *Keep as is*, since cutting would
  chop the lyrics. Trim the beat in the Singing Studio before singing instead.
* **Endings.** A track that ends early, or a song whose own ending stops abruptly, gets a real ending
  instead of a cut-off: over the last 2 bars the music eases down about 6 dB and darkens (a closing
  low-pass), stops on a downbeat, and that last hit rings out in a reverb tail that reaches silence
  exactly at the track's end. The length doesn't change. Songs that already end naturally keep their own ending.
* **Order.** Chosen for flow: compatible keys and tempos between neighbours, matching end/start
  levels, an energy arc that builds to about two thirds of the way, the favourite in the first three.
  *Keep my order* and the ↑/↓ buttons override it.
* **Files.** 16-bit / 44.1 kHz stereo FLAC (RouteNote takes FLAC or 320 kbps MP3, not WAV), every
  track at −14 LUFS with peaks under −1 dBTP, tagged.
* **Cover.** Upload a picture (cropped and resized to 3000 × 3000) or design one in the app from
  backgrounds or your photo, with only the title and artist name as text.
* **Upload kit.** A checklist (titles stores reject, lengths, loudness, cover, release date…), a zip
  with numbered FLACs, the cover and “Release info.txt”, and a step-by-step RouteNote guide with copy
  buttons. Uploading itself is done by you on RouteNote's site: it has no public upload API, and
  Spotify creates your artist profile from the release (claim it in Spotify for Artists).

## Vocal Remover

Removes the singer from songs **or videos**: each upload becomes an **instrumental** and a
**vocals-only** track (the two add back up to the original exactly). Runs **on your computer** –
no Kaggle, no account, free – and works on several files in a row. Switch between Original /
Instrumental / Vocals in the player (the position is kept, for quick A/B), download either as
MP3, WAV or FLAC with your own cover art, or send the instrumental to a Remix project.

| Quality | Model | Speed | Notes |
|---|---|---|---|
| **Best** | BS-RoFormer (viperx, 12.97 dB vocal SDR on MUSDB18-HQ) via PyTorch | Mac GPU (MPS); falls back to the CPU | ~640 MB model, downloaded once |
| **Fast** | MDX-Net Inst HQ 4 (Ultimate Vocal Remover) via ONNX Runtime | CPU, ~1× real time on 4 cores | ~60 MB model, downloaded once |

`run.sh` installs ONNX Runtime with the other libraries and PyTorch as an optional extra step on
Apple-silicon Macs (if PyTorch can't install, only Fast is offered). Models come from the UVR model
repository on GitHub and are stored in `data/models/`. On a mix with known stems (test below)
Best measured 19.2 dB / Fast 17.7 dB vocal SDR. Heavy reverb or wide backing vocals can leave faint
traces. The RoFormer code (`roformer.py`) is a trimmed copy of ZFTurbo's MIT-licensed
implementation; separation logic is in `separation.py`, storage/jobs in `vocal_remover.py`.

## Clean Up

Fixes the vocal on a finished song (or a vocal on its own) without changing the music. Drop a file,
say whether it is **a full song** or **a vocal only**, and pick a strength.

* **How the music stays untouched.** A full song is first split into vocal and music with the Vocal
  Remover's engine (the two add back up to the original exactly). The result is
  *original + (repaired vocal − vocal)*: wherever nothing was fixed, the song is the original
  sample for sample.
* **Music that leaked into the vocal is set aside first.** A split vocal always carries some of the
  drums and music. Clean Up works out how much (per frequency, from the moments nobody sings),
  takes that out, repairs only the voice, and puts the leak back exactly as it was. Fixes are also
  limited to moments where someone is singing.
* **What singing does on its own is left alone**: "t"/"k" (the voice closes, then a burst of air),
  "s"/"sh" hiss, "n"/"m" (the voice's resonances change), sung slides between notes, and quick
  notes in a run (in a hard-tuned voice those snap like a crack, so small jumps only count as a
  crack when they are shorter than any sung note).
* **What it fixes** (each step only touches the moments it finds):
  * *Choppy spots*: the voice suddenly drops (5–25 dB) for 10–150 ms in the middle of a note and
    comes straight back, including fast on/off chopping. A chop is the same sound turned down (every
    harmonic drops by the same amount), so it is turned back up millisecond by millisecond. When
    nothing of the voice is left, the moment is rebuilt like a gap.
  * *Flickering notes*: a held note whose level stutters down and up 7.5–20 times a second (a
    glitchy export or stream, an overdone gate, a cheap auto-tune breaking up). Each trough is
    lifted to the level around it; vibrato's own small level wobble, words and music that pumps the
    same way are left alone.
  * *Gaps*: the voice cuts out mid-note. Filled by continuing the voice from both sides, lined up
    to its pitch periods.
  * *Voice cracks*: the pitch breaks away and snaps back. The snap is measured in the waveform (a
    crack flips within a cycle or two, a sung slide takes tens of ms). Flips up an octave, which a
    pitch tracker can't see, are found from the harmonics (every other one disappears). Cracks are
    shifted back onto the note (TD-PSOLA); octave flips up to 150 ms are rebuilt from the voice
    either side instead, which sounds more natural.
  * *Clicks*: the clicked samples are rebuilt from the waveform around them (least-squares
    autoregressive interpolation), so the whole click goes, not just its crackle.
  * *Jumpy auto-tune* (Strong only): where the pitch snaps between notes, the step is smoothed so
    it glides. Vibrato and sung slides are kept.
  * *Harsh "s" sounds*: the band above 5.5 kHz is turned down a little only while it hisses.
* **Measured** with `tools/cleanup_bench.py`: 48 synthetic songs of sung words (vowels,
  consonants, slides, vibrato, fast runs, a third of the singers hard-tuned) over beats, with a
  leaky split and planted faults. Tuned on 24 songs, checked on 24 others. See TESTING.md.
* **What it can't fix**: a voice that is garbled, metallic or robotic all the way through (common in
  AI-made vocals) has no clean voice left to restore; no clean-up can rebuild it.
* **Strength**: *Light* (only obvious faults), *Medium* (default), *Strong* (smaller slips, more
  smoothing). Redo at another strength without separating again.
* The result shows every fix with its time (click to hear it), a Before / After switch that keeps
  the position, and downloads as MP3 (320k), WAV or FLAC.
* Limits: it repairs, it doesn't re-sing. A voice crack that the pitch tracker can't follow (very
  noisy or breathy), or a dropout longer than 80 ms, stays as it is. On a full song, the vocal is
  only as clean as the separation, so heavy reverb can limit what it finds.

## Remix

**Two styles.** **Remix** (default): the real songs at normal speed, chopped into 8–45 s
phrases and recombined like a DJ set – beat-matched crossfades over whole bars (the incoming song's
tempo nudged by at most ±6 % so beats line up), quick phrase handoffs, filter builds, loops,
echo-outs where songs clash, and remixed reprises (filter sweeps); no time-stretched textures, only
an optional faint layer (−24 dB) in breakdowns. **Ambient**: longer passages joined by
time-stretched atmospheric textures and bridges (now defaulting to the subtle intensity).

**Full songs.** Set *Play* to *Full songs* and the Remix plays whole songs back to back, each one
mixed into the next (beat-matched where the tempi allow, otherwise a filter blend, handoff or
echo-out). The app picks the order with the best transitions (how each song's ending fits the next
song's opening, plus a bonus where the beats can be matched). Every song plays once before any comes
back; when the length asks for more, the next round plays them all again in a new order, never the
same song twice in a row, and preferring transitions not heard yet. Silence at the start and end of
each song is left out, so a mix never overlaps silence, and the mix starts at the incoming song's
first note and finishes at the outgoing song's last, so nothing is cut. The plan ends on the song
boundary closest to the chosen length, so the result can be a little over or under it. In the plan,
songs can be moved or removed (they stay whole). *Follow my track order* plays them in your order.

It runs entirely locally, with no paid API. AI services are optional plug-ins (see
[AI providers](#ai-providers-research-and-integration)).

---

## 1. Run it locally

Requirements: **Python 3.11+**, **Node 18+**, **FFmpeg** (`apt install ffmpeg` / `brew install ffmpeg`).

```bash
cd ambient-composer
```

```bash
./run.sh
```

`run.sh` checks the required programs, creates `.venv`, installs `backend/requirements.txt` (pre-built packages only, never compiling), builds the frontend when it changed, logs to `startup.log`, and serves
app + API at <http://127.0.0.1:8000>. Manual equivalent:

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
```

```bash
(cd frontend && npm install && npm run build)
```

```bash
.venv/bin/uvicorn composer.api:app --app-dir backend --port 8000
```

Frontend development with hot reload (proxies `/api` to port 8000):

```bash
(cd frontend && npm run dev)
```

Tests (generate their own copyright-free test soundtrack; ~3 min):

```bash
.venv/bin/python -m pytest -q
```

No music to try it with? Generate the synthetic 7-cue test soundtrack (keys, tempi, two
leitmotifs, ground truth in `ground_truth.json`):

```bash
.venv/bin/python tools/make_test_soundtrack.py ./test-ost
```

Environment variables (all optional) are listed in `.env.example`; `run.sh` loads `.env`.
Projects, uploads and renders are stored in `ambient-composer/data/` (or `COMPOSER_DATA`).

## 2. Using the app

1. **Recordings** – drop 3–20 audio files (MP3, WAV, FLAC, M4A, AAC, OGG, AIFF) **or videos
   (MOV, MP4, M4V, MKV, WebM, AVI)** – from a video only the sound is used, and a lossless FLAC of
   it is kept instead of the video. Files with odd or missing extensions are accepted if FFmpeg
   can read them. Each recording has **↓ MP3 / ↓ WAV** buttons, so the app also works as a
   video-to-audio converter. Each shows duration, size, format, waveform,
   decoding and analysis status, and can be played (click the waveform to seek), replaced,
   removed or reordered. Originals are stored unmodified.
2. **Analysis** – tempo, key, harmony, timbre, melodic activity, dynamics, sections with role,
   energy, mood and key, recurring themes, and seamless-extension points. Every estimate shows
   a confidence; heuristic labels are marked as such.
3. **Compatibility** – recording × recording matrix (click a cell for the harmonic, rhythmic,
   timbral and atmospheric breakdown), the strongest section transitions, and pairs the
   planner avoids.
4. **Composition plan** – choose duration, ambient intensity, melodic preservation, variation,
   transition style and effects; generate a plan. The plan shows each act, every passage with
   its source timestamps and duration, the transition technique and why it was chosen, theme
   returns, the energy arc (target vs planned) and the material mix. You can reorder (drag or
   ↑↓), remove, change treatment, swap the source section, trim originals, set texture lengths,
   exclude recordings, regenerate variants, **preview any transition** (rendered on demand,
   ~24 s), fit to the target length, then **approve**.
5. **Listen & export** – render (a 60-min piece takes ~3 min on 4 CPU cores), play with
   waveform, section navigation, ±30 s and volume, download WAV (24-bit/44.1 kHz), FLAC
   (lossless) or MP3 (320 kbps), and see the automatic quality report. **Cover art & tags:** add a
   JPG/PNG plus title and artist; they are embedded in MP3 (ID3) and FLAC downloads at download
   time, so changing them needs no re-render. WAV has no standard artwork field, so WAV files
   carry no cover.

## 3. How it works

Three kinds of processing are kept strictly apart, and the UI labels them:

| Category | What it does here | Where |
|---|---|---|
| **Traditional audio processing (DSP)** | crossfades, loop edits, time-stretch textures, reverb, delay, EQ, stereo width, loudness, limiting | `dsp.py`, `render.py` |
| **AI-assisted / signal analysis** | tempo, key, chords, structure, melody, themes, compatibility, planning | `analysis.py`, `compat.py`, `planner.py`, optional Gemini listener |
| **AI-generated material** | new audio continuing a passage – **off by default**, only via a configured provider | `providers/stable_audio.py` |

Without an AI provider, **no new musical material is invented**. Long durations come from the
original passages, seamless internal extensions, varied reprises and time-stretched textures,
all derived from the uploaded recordings and all described as such in the plan.

### Analysis (`backend/composer/analysis.py`)

| Measurement | Method | Reliability shown |
|---|---|---|
| Tempo | onset autocorrelation peaks with a cinematic prior (~95 BPM) + octave check; librosa beat tracking for beat positions | pulse prominence → confidence; "No clear pulse" for free-time music instead of a made-up BPM; half/double alternatives |
| Key | Krumhansl–Schmuckler correlation on harmonic-component chroma | correlation + margin → confidence; relative-key ambiguity listed |
| Chords | major/minor triad templates + Viterbi smoothing, roman numerals | template match → confidence (triads only) |
| Structure | multi-scale Foote novelty on a self-similarity matrix (timbre, harmony, loudness, percussiveness, onsets), boundaries snapped to beats/onsets | boundary strength |
| Section role | intro / theme / development / climax / atmospheric / ending from position, project-relative energy, melodic activity, theme membership | role confidence |
| Melody & themes | predominant-pitch tracking (harmonic summation on a CQT) → note intervals (key- and tempo-invariant) → Smith–Waterman local alignment across and within recordings → clustered spans | match score per occurrence |
| Timbre / mood | heuristics from spectral centroid, percussive ratio, low-end ratio, flatness; arousal/valence from energy, onsets, mode, brightness | labelled *heuristic*, low confidence |
| Extension points | best internal jump (≥ 8 s apart) by feature similarity, bar-aligned when pulsed | similarity; only used ≥ 0.9 |

Checked against the synthetic ground truth: **7/7 keys**, tempo correct or flagged on all cues
(one octave error, 70 vs 140 BPM, reported with 140 as alternative), both leitmotifs found in
the right recordings (one cue's theme statement masked by brass/drums was missed).

### Compatibility (`compat.py`)

For a junction A → B the score combines what actually sounds at the junction (last 3 s of A,
first 3 s of B) and the sections' character:
harmonic (circle-of-fifths relation incl. relative/parallel keys + junction chroma cosine),
rhythmic (tempo ratio incl. 2:1, beat-sync feasibility, density – down-weighted when there is no
clear pulse), timbral (MFCC distance) and atmospheric (energy and brightness step, mood
distance). Each score comes with notes ("relative keys", "melodies active on both sides", …).

### Planner (`planner.py`)

* **Arc scaled to the duration** – 15 min: 4 acts; 30: 5; 45/60: 6 (establish → introduce →
  develop → deep ambient → return → resolution); 90/120: 9 acts adding a variations interlude, a
  second ascent and a nocturne, so longer pieces get new development rather than more repeats.
* Plans over **passages** (1–5 consecutive sections, ≤ ~110 s), keeping the original flow.
* Every candidate (original / extended / varied reprise / texture) is scored on transition
  compatibility, fit to the act's target energy, role fit, theme policy (main theme early,
  themes kept out of the deep-ambient act, returns – preferably another recording's statement of
  the theme – in the return act, a quiet reprise at the end), repetition (count + recency, scaled
  by *variation*; an unvaried original never recurs within max(3 min, 8 % of the length)),
  recording coverage and material balance; a one-step lookahead avoids dead ends.
* Natural ending passage + coda texture land the piece on the exact requested length.

### Transitions (`transitions.py`, `render.py`)

Chosen per junction – never one fixed crossfade:

| Technique | When |
|---|---|
| Continuous | next section of the same recording (no edit) |
| Beat-aligned crossfade (1–4 bars) | both pulsed, tempi within 3 % (or 2:1), compatible; bar count limited so drift stays < 1/8 beat |
| Equal-power crossfade (6–17 s) | compatible; longer for drops in energy and for large level changes (long swell) |
| Phrase handoff (3.5 s) | melodies active on both sides: no long melodic overlap |
| Reverb tail | moderate compatibility: outgoing dissolves into reverb, next enters beneath |
| Gradual instrumental blend | style option: outgoing low-passes, incoming opens from a high-pass |
| Atmospheric blend | either side is a sustained texture |
| Atmospheric bridge (26–34 s) | low compatibility, harmonic clash, or two near-silent edges: time-stretched tail of A morphing into B's opening colour, dipped when keys clash |

Crossfades are centred on the junction using real pre/post-roll from the recordings, so the
incoming section reaches full level where it musically begins. At a recording's very start/end a
short time-stretched "freeze" stands in for missing roll so overlaps never collapse into silence.

### Ambient transformation

| | Subtle | Moderate | Strong |
|---|---|---|---|
| Texture stretch | ×4 | ×6 | ×9 |
| Share of textures | lower | baseline | higher |
| Reverb on originals / textures | 12 % / 32 % | 20 % / 42 % | 30 % / 52 % |
| Delay (textures, reprises) | light | medium | more |
| Stereo width | 1.08 | 1.18 | 1.30 |

Varied reprises use one of three DSP treatments (distant, intimate, veiled), optionally with a
sustained harmonic bed. Effects can be switched off individually.

### Rendering and mastering

Blocks are rendered and streamed into a float32 pre-master, so memory is bounded by the longest
block, not the composition (120 min works on a laptop). Each block is gain-staged to a
loudness derived from its energy and the arc, and adjacent blocks are kept within 4 LU. Mastering is one
static gain to **−16 LUFS integrated**, a look-ahead limiter on **4× oversampled true peak**
(ceiling −1.2 dBTP), 24-bit WAV, then MP3 320 kbps CBR from that WAV. The QA report checks exact
duration (sample-accurate), sample rate/channels, loudness, true peak, clipped samples, ≥ 3 s
near-silent gaps, and loudness changes at every transition.

## 4. AI providers: research and integration

Researched November 2026. Pricing is from public/partner listings and may change.

| Model / service | Upload audio? | Continue/extend existing audio? | Preserves melodies? | Max length | Cost | Rights | Status here |
|---|---|---|---|---|---|---|---|
| **Stability Stable Audio 2.5** (API; also via fal, Replicate) | yes (audio-to-audio, inpaint) | yes – inpainting a masked region after the context | timbre/harmony yes; exact melody not guaranteed | ~190 s | ≈ $0.20 per generation | licensed training data per Stability; you are responsible for rights in the input | **integrated, off by default, untested** (no key) |
| Stable Audio 3 inpainting (partners) | yes | yes | not verified | not verified | not verified | as above | not integrated; same interface would fit |
| **ElevenLabs Music** (v2 / v2.5) | upload + inpainting **enterprise only**; uploads are scanned for copyrighted material | via composition plans | n/a for copyrighted soundtracks | – | same as generation | blocks copyrighted uploads | not integrated (unsuitable for soundtrack input) |
| **Google Lyria 3 / 3.5** (Gemini API) | no – text or image prompts only | no audio continuation | no | ~clip / song length | per-generation pricing | Google terms | not integrated: cannot be conditioned on the uploaded score |
| **Gemini audio understanding** | yes | – (analysis only) | – | – | free tier; ≈ $0.0003–0.001 per 30 s excerpt | audio sent to Google | **integrated as optional AI listener**; live test failed in this environment (the configured key was rejected) |
| **Meta MusicGen (melody)** | yes (melody conditioning) | short continuations | loosely | ~30 s per call | free, self-hosted GPU | CC-BY-NC weights (non-commercial) | not integrated (licence, quality at 32 kHz mono) |
| **Demucs htdemucs** | local | – (stem separation) | n/a | – | free; ≈ $0.02/run hosted | MIT | **integrated as optional local stems** (`pip install demucs`); untested here |

Conclusion: no available model can reliably continue a copyrighted orchestral recording while
preserving its melodies. The composer therefore produces its result from the original audio and
DSP by default, and treats generation as an optional extra for texture passages only. Never
expose keys in the frontend: providers read `GEMINI_API_KEY`, `STABILITY_API_KEY` server-side.

Adding a provider: implement `providers/base.Provider` (`kind` = `listener` | `extension` |
`stems`, `available()`, and `listen()` / `extend()` / `remove_drums()`), then add it to
`providers.ALL`. The renderer falls back to the DSP texture if an extension call fails.

## 5. Costs

Running locally without AI providers costs nothing beyond compute (60 min render ≈ 3 min of 4
CPU cores; ≈ 0.6 GB WAV + 140 MB MP3 per hour of output, last 3 renders kept per project).
Optional: Gemini listening ≈ $0.01 per 7-track project; Stable Audio extension ≈ $0.20 × number
of texture passages (≈ 10–25 for 60 min → ≈ $2–5 per render).

## 6. Known limitations

* **I could not listen to the output.** Development had no audio playback, so quality was judged
  from spectrograms, loudness curves, automated QA and the plan logic (`tools/qa_plot.py`
  draws these). Listening tests on real soundtracks are the next step.
* Tests use a **synthetic additive-synthesis soundtrack**, not real orchestral recordings. Real
  mixes (reverb-heavy, dense orchestration) are harder for melody/theme extraction and section
  detection.
* Theme detection depends on the melody being the loudest upper voice; themes buried in dense
  textures (e.g. under brass and drums) can be missed. Tempo can be off by an octave (alternatives
  are shown).
* Timbre and mood labels are heuristics. Real instrument recognition needs the optional AI
  listener or a trained classifier.
* With little source material (e.g. 10 min → 60 min) a large share is time-stretched texture and
  passages recur more often (the plan warns about this). 20+ minutes of source gives much more variety.
* No pitch-shifting or time-stretching of melodic passages (it degrades orchestral audio), so
  passages in remote keys are joined by bridges rather than transposed.
* Stem separation and AI extension are implemented but **not verified** here; AI listening
  is implemented but its live call could not be verified (rejected key).
* Vocal Remover "Best" speed on Apple GPUs was not measured (no Mac here); on 4 CPU cores it runs at
  ~6× real time, so the GPU is what makes it practical. Fast runs at ~1× real time on 4 cores.
* Single-user local app: no authentication; do not expose the server publicly.
* Copyright: recomposing commercial soundtracks is for personal use; distributing the result
  needs rights to the original recordings.

## 7. Test results

Summary (details in [`TESTING.md`](TESTING.md)): 27 automated tests pass (DSP, analysis vs
ground truth, planner for all six durations, render/master/QA, API with 3 and 7 recordings),
plus a full browser walkthrough. Full renders from 7 recordings (9:23 of source): 15, 30, 60 and
120 min all sample-exact, −16.0 LUFS, −1.2 dBTP, 0 clipped samples, 0 gaps; a 60-min piece
renders in ~3 min on 4 cores.

![60-minute composition: spectrogram, plan blocks and loudness](docs/qa-60min-overview.png)

## 8. Project layout

```
ambient-composer/
  backend/composer/   audio_io, analysis, compat, planner, transitions, dsp, render,
                      service, store, jobs, api, providers/,
                      beats, kaggle_live (Beat Maker), album (Distribution),
                      separation, roformer, vocal_remover (Vocal Remover),
                      editor (Editor: beat grid, sessions, export)
  backend/tests/      pytest suite (generates its own test soundtrack)
  frontend/src/       React + TypeScript UI (Vite); editor/ holds the Editor's
                      instruments (synth.ts), playback and export (engine.ts)
  tools/              make_test_soundtrack.py, qa_plot.py
  run.sh, .env.example
```
