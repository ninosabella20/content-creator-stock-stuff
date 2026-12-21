---
name: "routenote-upload"
description: "Fill in a new RouteNote release (free plan) from a release made in Nino's local Music Studio app (Distribution), via Claude in Chrome. Asks him to attach each file and stops before the final Submit."
---

# RouteNote upload from Music Studio

Nino makes releases (single, EP or album) in his local Music Studio app, in the **Distribution**
tool (http://127.0.0.1:8000/#/albums). The app makes the FLAC files, the cover and the release
details. You copy that release into RouteNote's release form so it goes to Spotify, Apple Music
and the other stores. He is already signed in to routenote.com in Chrome.

## Hard rules

- **Never press the final Submit / Distribute / Send for review button.** Stop on the last review
  page and summarise; Nino submits himself.
- **Free plan only.** Whenever there is a plan or tier choice, pick the free one. Never pick a paid
  plan, upgrade, pre-save, promotion, YouTube Content ID add-on or anything else that costs money,
  and never enter card, bank, PayPal or tax details. If a step can't go on without that, stop and
  tell him.
- Never type, change or ask for passwords, and don't touch account settings.
- **Files:** don't try to open files on his Mac yourself. When a step needs a file, tell him exactly
  which one to attach (for example `03 - Night Drive.flac`, or `cover.jpg`), which button to use,
  and wait until he says "done". Then check on the page that it attached, with the right name, and go on.
- Copy titles, artist name and credits **exactly**: same spelling, capitals, punctuation and
  "(feat. …)" parts.
- If a page errors, looks different from these steps, or asks something not covered here, stop and
  describe it (quote the exact text) instead of guessing. Never retry a failing step more than once.

## Steps

1. **Get the release from the app.** Open http://127.0.0.1:8000/api/albums in a new tab: a list
   of releases (id, title, artist, number of tracks), newest first. If there is more than one, and
   Nino didn't say which, ask him which title. Then open
   `http://127.0.0.1:8000/api/albums/<id>/release-info.txt` and read it. It has every field:
   release title, primary artist, release type, primary and secondary genre, release date, label,
   (P) and (C) lines, language, explicit, the AI disclosure, and for each track its title, file
   name, instrumental yes/no and composer/producer.
   - If the app isn't running (the page doesn't load), ask Nino to start it (`./run.sh`) or to paste
     the contents of `Release info.txt` from the upload kit.
   - Check `http://127.0.0.1:8000/api/albums/<id>`: if `rendered` is empty, the files aren't made
     yet. Tell him to press *Make the files* in Distribution and download the upload kit first.
   - Remind him to have the **unzipped upload kit** ready (Distribution → *Download upload kit*):
     the numbered FLACs and `cover.jpg` are in it.
   - **Release date:** RouteNote wants time to review. If the date is less than about 2 weeks away,
     tell him before going on (he can change it in the app, or you can set a later date on
     RouteNote if he says so).

2. **Start the release on RouteNote.** In a tab on routenote.com (signed in), go to his
   dashboard / Distribution and create a new release ("Create release", "New release", "Upload").
   Choose the **free** plan when asked.

3. **Release details.** Fill in from the release info: title, primary artist, release type
   (Single / EP / Album), primary and secondary genre (closest option in their list if the exact one
   isn't there; tell him what you picked), release date, label, (P) line, (C) line, language,
   explicit = No. If the form asks whether AI was used or which tools, answer with the "AI
   disclosure" text. If a field isn't in the release info (for example a version / subtitle, or a
   "various artists" switch), leave it empty / off. UPC: leave empty, RouteNote assigns one.

4. **Cover art.** Ask him to attach `cover.jpg` from the kit (3000 × 3000). Check it was accepted.

5. **Tracks, in order.** For each track, in the order of the release info:
   - ask him to attach its file (the kit's files are numbered `01 - …`, `02 - …`);
   - set the track title exactly as listed;
   - Instrumental: as listed ("yes" for beats, "no (vocals)" for songs with singing; if there is
     a lyrics language field for a vocal track, use the release language);
   - Explicit: No;
   - ISRC: leave empty (RouteNote assigns one);
   - composer / songwriter / producer credits: the name listed (if the form asks for first and last
     name separately and the listed name doesn't split clearly, ask him);
   - leave featured artists, remixer etc. empty unless the title says "(feat. X)": then add X as a
     featured artist and ask him if the title should keep the "(feat. X)" part (stores often
     want it only in the featured-artist field).
   After the last track, check every track is there, in order, with no upload still processing.

6. **Stores and territories.** Select all stores / platforms and worldwide, unless an option costs
   money (leave those off). Don't sign up for anything extra.

7. **Stop at the final review page.** Don't submit. Give Nino a short summary:
   - every release field as entered;
   - each track: number, title, length if shown, instrumental yes/no;
   - anything you couldn't fill, any choice you made for him (genre match, etc.) and any warnings
     RouteNote shows;
   - then tell him to check it and press Submit himself, and that RouteNote reviews it (usually a few
     days to a couple of weeks) and emails him; once it's live on Spotify he can claim his profile at
     artists.spotify.com.

## If RouteNote rejects or flags something

Read out the exact message. Common fixes: a title with extra info (versions, "prod. by", emoji, all
caps) → use the plain title; a cover with text other than the title / artist, or blurry → make a new
one in the app; a release date too soon → pick a later one; audio rejected → re-download the kit
(the files are 16-bit / 44.1 kHz FLAC, which RouteNote accepts). Suggest the fix and let him decide.
