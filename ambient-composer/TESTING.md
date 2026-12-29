# Test results

Environment: Linux container, 4 CPU cores, 15 GB RAM, Python 3.13, librosa 1.0.1, FFmpeg,
Chromium (Playwright). Date: 30 Nov 2026.

## Test material

No real soundtrack recordings were available, so `tools/make_test_soundtrack.py` synthesises a
copyright-free 7-cue "score" with known ground truth: keys D minor / F major / D minor / A minor
/ C minor / B♭ major / D minor; tempi 90 / 112 / 66 / free-time 60 / 140 / 72 / 80 BPM;
orchestral-like additive strings, pads, brass, piano, harp, choir, percussion and an electronic
pulse; two leitmotifs (A and B) restated across cues in different keys, tempi and
instrumentation; mixed WAV/MP3/FLAC files; 0:51–2:12 per cue (9:23 in total). It is a sketch
orchestra, not a stand-in for a real recording – see limitations.

## Automated tests (`python -m pytest -q`) – 117 passed, 2 skipped

(In one full run `test_album_flow_to_upload_kit` failed once with the plan still empty right after
its job reported done, and passed when run again on its own: a timing race under load in the album
flow, which this round didn't touch.)

| Area | What is verified |
|---|---|
| Ingestion | WAV/MP3/FLAC decode; non-audio and silent files rejected with a message |
| DSP | streaming BS.1770 loudness equals pyloudnorm (< 0.01 LU); limiter ceiling; equal-power curves sum to constant power; time-stretch length/level; reverb tail |
| Analysis | ≥ 6/7 keys correct (actual: 7/7); tempo of the pulsed cue ±4 BPM and any reported tempo equals the truth or an octave of it; sections tile each recording; every section has role/energy; a theme spanning ≥ 2 recordings; compatibility scores bounded and explained |
| Planner | exact length for **15, 30, 45, 60, 90, 120 min**; contiguous timeline; correct number of acts per duration; themes introduced early and returning late; no unvaried original repeated within 3 min; ≥ 3 different transition techniques and lengths; excluded recording unused; settings change the material mix; edited plans (move/remove/change treatment) rebuild and fit exactly |
| Render | 15-min render: sample-exact length, 44.1 kHz stereo 24-bit WAV, 0 clipped samples, true peak < −0.5 dBTP, −16 ± 0.6 LUFS, no silent gaps, MP3 320 kbps with correct duration, smooth start |
| API | full workflow with **3 recordings** (analysis refused below 3, render refused before approval, render, MP3 download, HTTP range request) and with **7 recordings** (8th rejected, 7×7 matrix, 60-min plan using ≥ 6 recordings, removal invalidates plan, reorder) |

## Browser test (Playwright, Chromium)

Upload 5 files → reorder → analyse → compatibility (cell breakdown) → 15-min plan → transition
preview → remove a block → apply → fit → approve → render → play → next-section navigation.
**No console errors.** Also checked at phone width (390 px) after fixing a horizontal-overflow bug.
Screenshots: `docs/ui-plan.png`, `docs/ui-player.png`.

## Full-length renders (7 recordings, 9:23 of source material)

| Duration / settings | Render time | Length | Loudness | True peak | Clipped | Gaps | QA |
|---|---|---|---|---|---|---|---|
| 15 min, defaults | 0.8 min | 900.000 s | −16.0 LUFS | −1.2 dBTP | 0 | 0 | pass |
| 30 min, subtle / gradual blending / high preservation | 2.1 min | 1800.000 s | −16.0 | −1.2 | 0 | 0 | pass |
| **60 min, defaults** | **3.2 min** | **3600.000 s** | −16.0 | −1.2 | 0 | 0 | pass |
| 120 min, strong / atmospheric / high variation | 9.6 min | 7200.000 s | −16.0 | −1.2 | 0 | 0 | 1 note* |

MP3 durations matched within 0.05 s (encoder padding). *One deliberate 20-s swell from a quiet
to a loud passage measured 10.4 LU over a 6-s window.

`docs/qa-60min-overview.png` shows the 60-min result: spectrogram, plan blocks and short-term
loudness. The establish → develop → deep ambient (30–40 min, sparser and darker) → return →
fading resolution arc is visible, and loudness stays within roughly −13 to −20 LUFS.

## Remix: full songs

Automated (`tests/test_render_api.py::test_full_songs_remix`, the 7 test cues, 15 min):
* every block is a whole song; within each round every song plays exactly once, never the same
  song twice in a row, and rounds 2+ appear when the songs are shorter than the length;
* each song's mix-in starts at its first note and its mix-out ends at its last (silence trimmed);
* round 1's order is the best of all 5,040 orders by transition score (within 0.05);
* the render matches the plan length with no clipping and no silent gaps;
* moving a song in the plan keeps the new order and the songs whole.
On the same cues the chosen order scored 2.86 against 2.19 for the average of 200 random orders
(best random 2.68). Browser: the *Play* switch hides *Chopping* and the breakdown layer, the plan
shows "Full song" / "Full song (again)" rows with no section or trim controls, no console errors,
no sideways scroll at phone width.

## Clean Up

Benchmark (`tools/cleanup_bench.py`): 48 synthetic 16-s songs. The singer sings words (vowels with
moving resonances, "t"/"k" closures and bursts, "s"/"sh", nasals), slides between notes, vibrato,
fast runs of 100–130 ms notes; every third singer is hard auto-tuned (notes snap). Over a trap, house
or boom-bap beat (a quarter are vocals on their own), split with a leaky separation (0.05–0.25 of
the hi-hats/snares and 0.01–0.06 of the whole beat in the vocal). Planted faults: chops
(5–24 dB, 20–150 ms), fast on/off chopping, gaps (10–80 ms), cracks (3–12 st, 40–200 ms, octave
flips included), clicks. Settings were tuned on songs 0–23; results on songs 24–47 (never used for
tuning), previous version → this one:

| Medium | before | now |
|---|---|---|
| false fixes per minute of singing | 17.7 | 0 |
| change outside faults (vs the song) | −16 dB | none |
| change to the same songs without faults | −18.5 dB | none |
| faults found | 78% | 83% |
| how much closer each fault gets to the clean song (avg) | 5.4 dB | 8.3 dB |
| chops / gaps / cracks / clicks found | 88 / 81 / 50 / 85% | 89 / 90 / 65 / 87% |
| chops / gaps / cracks / clicks fixed by | 5.3 / 8.1 / 1.7 / 6.1 dB | 10.0 / 9.3 / 2.1 / 10.2 dB |

Light: 0 false fixes (was 5.1/min), nothing outside faults changed (was −14 dB). Strong: 0.5–0.7
false fixes/min (was 25), finds 88% (was 83%); its auto-tune smoothing changes clean singing by
about −15 dB (was −11), only where notes snap. Most of the old false fixes were consonants being
"filled" (a "t", "k" or "s" smeared into the vowel) and drum leak taken for clicks. A 3-minute
song takes about 21 s to repair (plus separation).

Automated (`tests/test_cleanup.py`):
* Synthetic 9-s vocal (10 notes with vibrato; 2 cracks, 5 chops of 9–12 dB, 3 gaps, 4 clicks):
  Medium finds exactly those; chops lifted to within 3.5 dB of the voice around them, gaps filled
  to within 6 dB, cracks back within 0.6 st, click crackle more than 12 dB down.
* The same voice without faults: no fixes at any strength.
* Sung words ("t", "s", "k", "sh", "n") and quick neighbour notes, natural and hard-tuned: no fixes
  at Light or Medium.
* Strong smooths a hard auto-tune that snaps 2 st every 150 ms and keeps a 5.5-Hz vibrato; Medium
  smooths neither.
* Four benchmark songs at Medium: no false fixes, nothing else changed, ≥75% found, ≥6.5 dB better.
* Full flow through the API with a leaky split: all 14 faults found; wherever nobody sings the song
  is the original; a clean song with leak in its vocal stem comes back unchanged at Strong; redo
  reuses the split; MP3/WAV/FLAC downloads; *vocal only* skips the split; delete works.
* The pitch shifter now locks back onto the original voice wherever it isn't shifting (measured
  −150 dB difference), which also makes the Singing Studio's tuning cleaner at its edges. All 10
  Singing Studio tests still pass.
* Browser: upload as *vocal only*, fix list, Before/After, MP3 download, redo at Strong, home card and
  top bar, phone width with no sideways scroll, no console errors.
* Flickering notes (`test_a_flickering_note_is_evened_out`): a held note with vibrato, gated 10 dB
  down and up 12 times a second for 0.6 s, is found and its level ripple drops by more than 5 dB; the
  same note without the gating gets no fixes.
* Benchmark, flickering notes (planted as level gating on held notes), Medium: on the 24 held-out
  songs found 82% → 100% and brought 9.0 → 10.6 dB closer to the clean song; on the tuning songs
  60% → 100%, 1.7 → 4.0 dB. False fixes, change outside faults and change to clean songs stay at 0 on
  the held-out songs (the worst tuning song changes −29.5 dB just outside its flicker). Light: 40%,
  1.2 dB (unchanged, it is stricter on purpose). Strong: 100%, 5.3 dB.
* Not verified: real recordings (none available here) and the real separation engine in this flow
  (the Vocal Remover's engine is tested on its own).

## Editor

- **Beat grid** (`find_grid`): trap 140, house 124 and boom-bap 90 bpm test songs × 3 seeds × silence
  of 0 / 0.37 / 1.05 s before the first hit. Tempo within 0.5 bpm and bar 1 within 25 ms in 27 of 27
  (2–15 ms typical). Before the fixes: trap was read at half time (70 bpm, now doubled under 75),
  the grid sat ~30 ms late (now aligned to the onsets), and house found bar 1 on beat 3 (now the
  downbeat also uses where the chords change). In `test_editor.py` (3 cases).
- **API** (`test_editor.py`): upload, tracks kept to range (bpm 500 → 220, velocity 2 → 1), bad
  tracks refused, list, no download before an export, a too-loud float WAV mix turned down 2.9 dB
  instead of clipping, MP3/WAV/FLAC downloads, duplicate, delete, opening a Beat Maker version.
- **Browser (Playwright, Chromium)**: upload a 45-s boom-bap MP3 (tempo read 90.03); add a piano,
  place notes and a chord (with *Keep in key* in C major they landed on D, and F–A–C); arpeggio;
  add a drum kit with *Basic groove*; play (the clock moved 1.3 → 1.4 at 90 bpm); stop; undo/redo;
  autosave; export. No console errors.
- **Song parts** (`test_editor.py`): trap, house and boom-bap test songs of 90 s with a 0.3-s lead-in,
  a 4-bar chords-only intro, parts A and B (other chords, louder), A again and a 4-bar outro: every
  part boundary found on exactly the right bar, named Intro / A / B / A / Outro. (First version:
  the A→B change landed 2 bars late or was missed, because the silent lead-in and tail bars squashed
  the loudness differences; scaling is now robust to them.) Cuts are saved sorted and merged; a bad
  grid is refused.
- **Removing parts in the browser** (Playwright, Chromium, a 61-s trap beat): the strip showed
  Intro / A / B / Outro; clicking B chose bars 21–31; *Remove* showed the song going 1:01 → 0:42;
  playing from bar 20 jumped straight to bar 32; *Keep only these* on A gave 0:27, and undo put it
  back; the choice was saved. The export was 42.44 s (the beat minus exactly those 11 bars):
  identical to the beat up to the join (max difference 2e-5) and lined up with bar 32 after it, no
  level dip at the join. No console errors, no sideways scroll at phone width.
- **Export timing**: the export minus the beat leaves only the added instruments; their hits start
  within ~1 ms of their grid positions (drums 0.0–1.1 ms on 18 of 20 hits; the other two had
  overlapping sounds the onset measure could not separate).
- **Every instrument** rendered in one export (a chord or bass line each, no beat): all 15 make
  sound, no NaNs, levels between −17 and −36 dB RMS (the pluck is short by design), peaks below
  −1.7 dB. The piano was then lowered 4 dB.
- **The sound library** (every instrument at a low, middle and high note, and every kit hit, rendered
  offline in Chromium): none silent, no NaNs. Pitch, by autocorrelation: plucked strings 0–3 cents
  from true pitch at all three notes. Before the fix, high notes on the harp, koto, sitar and banjo
  were up to 47 cents flat, because the string loop ran a sample long; it is now an integer delay
  plus an allpass for the fraction. Bells, glasses, cups, glock and pans put a pure sine exactly at
  the note, with deliberately inharmonic partials above it (which confuse the autocorrelation
  reading, not the ear). Levels: loudness over each note's first half second was compared with the
  original instrument of its family, and 41 new instruments and 15 kit hits were trimmed (choir
  ×4, accordion ×3, handpan ×0.55, 909 snare ×0.65…). The vowels' formants now widen on high notes,
  where they had missed every harmonic and the choir dropped 10 dB.
- **Your sounds** (`test_editor.py`): a 1250 Hz cup tap with 0.7 s of silence on each side comes
  back pitched as D♯6 (87), trimmed to 0.3–0.8 s and levelled to ~0.89 peak; a short clap is
  unpitched; rename, re-tune, delete, a silent file refused. Clips under a second are accepted.
- **Browser (sounds)**: search "cup" finds *Tapped cups* and *Kitchen & desk*; ▶ previewed every
  sound in every group; added Kitchen & desk with *Boom bap* (knock, desk slap and cup taps); uploaded
  a cup tap (heard as D♯6) and played it as an instrument and as *Your kit*; switched the kit track to
  World percussion with its groove kept (65 hits, none dropped); played; exported. No console errors.
  Picker checked at phone width.
- **Not verified**: how the instruments sound to a listener (they were checked by measurement
  only), recording from a real microphone (the upload path it uses was tested), and Safari (FLAC
  decoding in the browser needs Safari 14.1 or later).

## Defects found by testing and fixed

1. **Fragmented arrangement** (121 blocks, a cut every ~15 s) → planning over multi-section
   passages that keep the original flow.
2. **Near-silent gaps** (QA + spectrogram): bridges and textures stretched a recording's fade-out
   into 40 s of near-silence → textures use the loudest window with quiet edges trimmed.
3. **Holes at recording boundaries**: a natural ending meeting a start from silence left a dip to
   −60 LUFS (+24 LU jump) → missing pre/post-roll is synthesised as a short freeze; near-silent
   junctions get a bridge; large level differences get long swells. Max 1-s loudness step in the
   60-min piece: 23.8 → 9.3 LU.
4. **Inter-sample peaks** at −0.49 dBTP → 4× oversampled true-peak limiting (now −1.2 dBTP).
5. **Unvaried repeats too close together** with very little material → hard minimum interval.
6. Tempo octave errors and false pulse confidence on sustained cues, theme detection fooled by
   accompaniment harmonics, a chord-numeral integer overflow, a mobile layout overflow.

## Vocal Remover

* `tests/test_vocals.py`: chunk crossfading is sample-exact, model downloads resume, the full API
  flow (upload → separate → stems sum to the original → MP3/WAV/FLAC downloads with title, artist
  and cover → send to Remix → redo → delete), bad uploads, songs interrupted by closing the app,
  separation errors. The real-engine tests (RoFormer architecture, MDX-Net on audio) skip when
  PyTorch / the model are not installed and were run separately with them.
* Real models on real music: the BS-RoFormer checkpoint loads with every parameter matched
  (159.8 M). Spleeter's example song (10.9 s, with vocals): both engines find the same vocals
  (−18.8 dB). Known-answer mix (those vocals over a different instrumental clip):
  Best 19.2 dB vocal / 19.7 dB instrumental SDR, Fast 17.7 / 18.2 dB. On 4 CPU cores Best takes
  ~6× real time, Fast ~0.8×. Crossfade-only chunk overlap was 45 % faster than half overlap
  with the same SDR (19.3 → 19.2 dB).
* Browser: upload through the page, a real Fast separation, stem switching, download names,
  phone width without horizontal scrolling, no console errors.

## Distribution

Automated (`tests/test_album.py`, full-length synthetic songs from `tools/make_test_beats.song`):
tempo locks to the generated BPM; downbeats are found from chord changes (a four-on-the-floor kick
alone can't show the bar line); every cut lands within 60 ms of a bar line and keeps 16 s of intro
and outro; the rendered length matches the plan, loudness is −14 ± 0.3 LUFS and peaks stay under
−1 dB; the original ending survives the edit; lengths follow every rule (2:40–7:00, one at most at 6:55+,
all different, favourite among the longest) over several plans with 3:20–7:00 test songs, and
re-planning varies them; endings (an early ending, and a song that stops dead mid-bar) stop exactly
on a bar line, ring for at least 2.5 s, never drop more than 8 dB per 100 ms while audible, fall by
over 20 dB, and reach silence at the last sample, with the planned length kept; the rule checker catches each broken rule; the favourite lands in the first
three; the API flow covers adding songs (no duplicates), titles with banned words, a rule-breaking
length blocking the files, 16-bit 44.1 kHz stereo FLAC with tags, a small non-square cover becoming
3000 × 3000 with a warning, the release info and the kit zip, and a manual reorder. Checked end to end
in a browser at desktop and phone width (no console errors). **Not verified:** how the cuts sound on
real ACE-Step songs (only synthetic ones here), and RouteNote's current upload form.

## Singing Studio

Benchmark (`tools/tune_bench.py`, `SHIFTER=psola` for the old shifter): 12 synthetic sung lines
(vowels, consonants, glides, vibrato, drift), every note 5–55 cents off, tuned at three strengths and
compared with the same singer rendered exactly in tune. Old shifter (TD-PSOLA) → new one:
* noise between the harmonics (harmonics-to-noise drop against the ideal): 4.2–5.0 dB → 0.24–0.91
  dB, i.e. the rough, buzzy layer is gone; even a 2-cent shift with PSOLA scored worse than the new
  shifter's full corrections
* level dips (the choppy sound): 0.01/s both; notes land within 0.8–2.2 cents of the target
* singing wrongly cut as "never settles": 0.71% → 0.12% of the sung audio (fast runs used to be cut)
* Where nothing is corrected the output is bit-identical to the input.


Automated (`tests/test_singing.py`; synthetic singer from `tools/make_test_beats.singer`: a harmonic
voice with formants and vibrato singing chord tones, every note a known amount out of tune):
* PSOLA moves notes 35–45 cents off to within 15 cents and keeps the length and level.
* The new shifter tunes within 10 cents, keeps the level within 0.5 dB, adds under 3 dB of noise
  between the harmonics (PSOLA adds 3+ dB more), and leaves untouched stretches bit-identical.
* A fast run with leaps (100-ms notes, 30–50 ms glides) is not cut as "never settles" (the old
  code cut 5–9 of its 11 notes at any speed); runs faster than ~7 notes a second still can be.
* A note a semitone outside the key is cut, but kept and tuned to it when the backing plays that
  note; a note that never settles is cut; nothing is cut with cutting set to *Never*.
* Tracker slips (25 dropouts of 1–5 frames and octave jumps planted in an 8-note line, hard tuning,
  cutting on): nothing is cut, it stays ≤ 10 notes, the level never drops 6 dB below the input inside
  the line, and every note ends within 15 cents. (Before the fix, a 4-voice benchmark with such slips
  lost 17% of the sung audio to wrong cuts; after it, none.)
* Placement without bleed: a full take with 120 ms latency is placed within 20 ms; a 30-s take
  recorded on its own lands at the right spot (39.5 s) or among the offered alternatives.
* Bleed: the beat in the recording (through a simulated room) gives the exact lag (1.234 s, within
  1 ms); a clean vocal shows no bleed.
* Tightening pulls a phrase sung 45 ms late back by 30–60 ms; vocals already on the grid aren't moved
  (checked for trap, house and boom-bap).
* Whole flow through the API: tempo and key of an uploaded beat with no BPM given (124 BPM, C major),
  lead placed within 20 ms (80 ms latency), background vocal at 0, exactly the two planted bad notes
  cut among ~100, −14 LUFS, peaks under −1 dB, tuned vocals typically under 12 cents off, all
  downloads; a manual nudge marks the song out of date and the next make uses it; removing a vocal.

* Trim the beat (`test_trim_the_beat_before_the_vocals`): a 5-minute beat offers only cuts between
  2:40 and its own length; the trimmed beat is within 1 s of the length picked and rings out to
  silence; trimming again starts from the full beat; a vocal locks it (400 "before adding vocals");
  *Use the full beat* restores it.
* A finished song goes on an album as *Keep as is* and the plan keeps its real length (within 1.5 s).
  Album rules with kept tracks (`test_kept_as_is_tracks_are_outside_the_length_rules`): a kept 2:10
  and 7:35 pass, trimmed tracks still follow 2:40–7:00 and stay 3 s away from every kept one.
* Browser: Trim panel on a 5:01 beat (16 cuts, 2:41–5:00), trimmed to 4:14 (16 bars out), locked
  once a lead was added; song added to an album through "Songs with vocals", switch toggled both
  ways, phone width 390 without sideways scrolling, no console errors.

Defects found and fixed: the beat grid ran 26–29 ms late (onset-detector lag), so it's now fitted
as one straight line and phased on the same 10 ms detector as the vocals; uploaded beats were read at
2/3 or 4/5 of their tempo (busy hi-hats), so the tempo now also has to fit chord changes on bar lines
(78–160 BPM, with ×2 / ÷2 in the page); a wobbling note was split into short "notes" that each looked
steady, so pitch speed over 250 ms is now checked too; a silent lead-in was reported as "cut".

Browser (beat with a 0.7-s-late lead that has the beat bleeding into it, plus a harmony): bleed found
and lined up exactly, beat taken out, hard tuning, cut list merged into stretches, nudge marks the song
out of date, phone width without sideways scrolling, no console errors. **Not verified:** real
recorded vocals over a real beat, by ear (only separated vocals from one real song were tracked: a
professional singer got 0 cuts with the Best separation and 1 with Fast). The synthetic voice through
the separator came out fragmented; real voices separate far better, but a take with a loud beat
bleeding in is the hardest case, so headphones give the cleanest result.

## Beat Maker run list

Automated (`tests/test_beats.py`, simulated Kaggle): Generate with no session adds the beat to the
run list; Run all starts a session and sends every build in one upload; the simulated notebook runs
them in order and each beat gets its versions; downloaded builds are taken off the session's list so
the notebook deletes their files; with the session up, Regenerate goes straight to it; a build
cancelled before it starts never runs; a long line of builds ahead doesn't time out as long as they
keep finishing, while a silent session gives up after 40 minutes. Checked in a browser at desktop and
phone width (no console errors). **Not verified on Kaggle yet:** the notebook's new idle timer (30 min
after the last build) and its file tidying, and 4–7 minute versions (ACE-Step 1.5 supports up to
10 min; T4 memory for a 7-minute song is untested, and versions that long are made one at a time).

## Editor: write a part for me

Automated (`tests/test_editor.py::test_harmony_finds_each_bars_chord`): on the trap and house test songs
(Am–F–G–Em in the intro and A part, F–G–C–Am in the louder B part, one chord per bar) every bar's chord
comes back right and the B part reads louder than A. Browser (Playwright, a 90-s house beat): picking
Piano adds a track with a whole-song part and starts playback straight away; Bass line, Melody, Arpeggio,
Busier and Try another each rewrite it (161 / 56 / 340 / 644 notes); an 808 kit gets a drum part
(392 hits); Keep it closes the panel; no console errors; phone width without sideways scrolling. Checked
in the notes themselves: bass on each bar's root, chords voiced close to the last chord, melody notes on
the beat sitting on the bar's chord, the melody only in the loud B part, nothing before bar 1.
**Not verified:** by ear, and on real beats with dense or ambiguous chords (only synthetic songs had
known answers); bars where the chord changes mid-bar get one chord.

## Beat Maker sound quality (tag prompts, song form and hook, XL model, best take, mastering)

Automated: `tests/test_beat_quality.py`. On trap, house and boom-bap test songs the take score ranks the
clean beat above copies with dropouts, hiss, hard clipping, a 1.2 kHz low-pass, heavy reverb smear and
flipped phase (each at least 3 points lower; measured margins 5–25), and a copy that loops one
8-bar idea for two minutes scores 0 on structure and 14–20 points lower overall. Silent and NaN takes are marked
broken and never win. Mastering lands within 1 LU of −12 LUFS with true peak at or under −1 dBTP, the
sides below 80 Hz near zero, no top-end cut on a normal take and one on a hissy take. The generated
notebook compiles and carries the scorer. `tests/test_beats.py`: the caption's tag order, no "BPM" or
"No vocals" text, song forms per genre family and length, arrangement section changes ("Hook+" only on
the last hook), the hook instrument in the sections, pop/rock forms in verse → pre-chorus → chorus →
bridge → final chorus order, numbered verses, the takes setting (1–3, default 2) reaching the job with each version's sections.
Simulated Kaggle runs (`test_beats.py`, `test_live.py`) import versions through the mastering, keep
`raw.flac` and score versions locally when the notebook sent no score.

**Not verified:** (1) **by ear**: I can't listen here, so whether the new prompts, song forms, hooks and
mastering *sound* better is untested; the scorer's thresholds were set on synthetic beats, not real
model output. (2) **On Kaggle**: the XL model on a T4 in half precision (fits on paper with offloading,
per ACE-Step's GPU table it is "marginal" on 16 GB; the automatic fallback to the standard model is
the safety net), the XL download time, the take times, and progress updates while a build runs.

## Beat Maker reference tracks

* `tools/make_test_beats.py` makes trap (140 BPM, half-time clap, 16th hats with rolls, 808),
  house (124, kick on every beat, clap on 2 & 4) and boom-bap (90, swung 8ths at 66 %) patterns over
  an Am–F–G–Em loop. `tests/test_reference.py`: tempo within 2 BPM, the right top genre for each,
  half-time / four-on-the-floor / swing (measured 0.655 vs 0.66) detected, chord loop exactly
  Am–F–G–Em, key A minor or its relative C major.
* `tests/test_live.py`: the reference fills the form, its 30-s clip travels with the jobs to the
  simulated Kaggle tab, the model's description is stored and added to the caption without its
  vocal parts, generation with and without the clip, removing the reference.
* Browser: upload → panel with measurements and filled form, phone width, no console errors.
* Real songs: only two short clips were available here; an 11-s clip read 55 BPM (now doubled to
  110 below 60). Genre rules on dense real mixes are less certain than on the synthetic patterns.

## Not verified

* **Listening.** I had no audio playback, so musical quality was judged from spectrograms,
  loudness, QA and the plan structure, not by ear. Before trusting the defaults, listen to
  renders made from real soundtracks, especially transitions, textures and reprises.
* Real orchestral, electronic and hybrid scores (only the synthetic set was available).
* Gemini AI listening: implemented; the live request was rejected because the environment's
  API key was invalid.
* The Kaggle side of reference tracks (the model describing the clip, reference audio during
  generation) uses ACE-Step's own functions (`convert_src_audio_to_codes`, `understand_music`,
  `reference_audio`) but has not run on Kaggle yet.
* Vocal Remover Best on an Apple GPU (MPS): speed and memory on the 8 GB M1 are untested; if the
  GPU fails it falls back to the CPU automatically.
* Stable Audio extension and Demucs stems: implemented behind the provider interface, never
  executed (no key; model weights not downloadable here).
