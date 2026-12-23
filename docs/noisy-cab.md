# Free speech in a noisy truck cab

A driver should be able to say anything, the way they would to a person sitting next to
them, in any mix of Hindi, Kannada, Tamil and English, over the engine. This page says how
Highway Saathi handles that, how to switch the free language model on, what has been
tested, what has not, and how to test it in a real truck.

## What happens to one thing the driver says

1. **The microphone** (Android app). The call opens the phone's microphone in *phone call*
   mode: the phone maker's own echo canceller (so Saathi does not hear itself from the
   speaker), noise suppressor and gain control. The WebView asks for the same three in
   software. A Bluetooth or wired headset, if one is connected, is used for both the
   microphone and the voice; that is the single biggest improvement possible in a cab,
   because a headset mic is centimetres from the mouth. Without a headset the voice plays
   on the loudspeaker (the phone is on the dashboard, not at the ear). The driver screen
   shows what was chosen, for example "🎙 Bluetooth Rockerz 255 · call noise filter on".
   Code: `android-app/android/.../SaathiAudioPlugin.java`, `frontend/static/agent.js`.
2. **Speech to text** is Voqalize (`audira-multi` over hi, ta, kn, en). We wait a little
   longer through pauses (patience 8), since drivers speak in bursts.
3. **Drop what nobody said** (`backend/app/hearing.py`): empty lines, fillers ("uh"),
   tags such as "[noise]", a stray letter, and the agent's own last reply coming back
   through the microphone. These get silence, not "sorry, say that again".
4. **Two readings at once** (`backend/app/understand.py`):
   - a **free language model** reads the line with the trip state, what Saathi is waiting
     for ("yes or no to saving a low bridge report", "the height in metres") and the last
     few lines, and **chooses which of Saathi's tools to call**, with arguments and how sure
     it is. It is told to expect recogniser mistakes ("pool"/"pull" for pul, "for meter"
     for four metres, "tan" for ton) and to never invent a number;
   - the **keyword rules** read the same line, also with common mishearings repaired.
   The model's choice wins. If both agree, Saathi is surer. If the model is unsure but the
   rules saw a clear keyword, the rules' reading is used, as an unsure one. If the model is
   slow (over 2.5 s), out of free quota or offline, the rules answer alone.
5. **One safety gate** (`CoPilot.act` in `backend/app/copilot.py`), the same whoever
   understood the words:

   | What the tool does | Sure (0.7+) | Unsure (0.4 to 0.7) | Very unsure (below 0.4) |
   |---|---|---|---|
   | Answers a question (what's ahead, how far, reports) | answers | answers | "Do you want to know ...?" |
   | Changes this trip or the call (start, reroute, pause, resume, destination, language) | does it | "Should I ...?" | "Should I ...?" |
   | Changes what every driver sees (new hazard, "it's gone") | reads it back, waits for yes | "Did you say ...?", waits for yes | same |

   Also: a yes or no that was itself unclear is asked again ("Sorry, was that a yes or a
   no?"); a "did you mean" is forgotten after 45 s and a waiting report after 90 s, so a
   stray "ok" from the radio later cannot save anything; a destination change while
   driving is confirmed unless the driver said it plainly; a height over 10 m or a weight
   under 1 t is asked for again. Every question also appears on screen with Yes / No
   buttons, so in a loud cab the driver can tap.
6. **Saathi's own code does the work** (routing, saving, voting) and speaks a reply
   written in advance in all four languages. The model writes words only for chat the tools
   don't cover, and is told never to state road facts or claim it did something.

This is what makes the agent agentic: the model plans from free speech (which tool, which
arguments, two tools when the driver asks for two things), while everything it can trigger
is something a button on the screen could trigger, behind the same checks.

## Switching the free language model on (owner, about 5 minutes)

Nothing here costs money or needs a card. Without any key, everything still works on the
keyword rules alone.

1. Open https://aistudio.google.com, sign in with a Google account, click **Get API key**,
   then **Create API key**. Copy it. (Some new accounts are asked to verify a phone number.)
2. Optional second provider, used when Gemini is busy: https://console.groq.com, sign in,
   **API Keys**, **Create API Key**. Copy it.
3. In the Render dashboard, open the **highway-saathi** service, **Environment**, add
   `GEMINI_API_KEY` (and `GROQ_API_KEY` if you made one), **Save, rebuild and deploy**.
   Locally: put them in `.env` and restart the server.
4. Check: open `https://highway-saathi.onrender.com/api/understanding`. It should say
   `"enabled": true` and list the providers. After a few spoken lines, `calls` and `ok`
   go up; `last_error` says why if not.

Free limits (December 2026, they change without notice): Gemini Flash-Lite about 15
requests a minute and 500 a day per Google project; Groq `gpt-oss-20b` 10 a minute and 100
a day. Saathi keeps under them by itself (`GEMINI_RPM=14`, `GEMINI_RPD=480`, `GROQ_RPM=9`,
`GROQ_RPD=95`), and short exact commands ("start trip", "haan", "how far") never use the
model. A day of driving is well under 500 lines; a long demo session plus a field test
might come close, after which the keyword rules carry on.

**Privacy, plainly.** On free plans Google may use what is sent to improve its products,
and human reviewers may read it (Google's Gemini API terms for unpaid services; Groq's
free plan has its own terms). What Saathi sends: the driver's words, the last few lines of
the conversation, the truck's height and weight, the trip status and destination name. Not
GPS coordinates, phone numbers or the driver's account. For a real fleet this should move
to a paid plan with no training on data; for the buildathon demo the free plan is fine.

## What has been tested

- **155 automated tests pass** (`cd backend && python -m pytest -q`), 76 of them new in
  `tests/test_noisy_speech.py`: junk lines, echo, misheard-word repair (and ordinary words
  left alone), every rule of the safety gate, expiry of waiting questions, the language not
  flipping on one stray word, and the model layer with a stand-in model (free speech to a
  tool, two requests in one line, a "sure" model still getting a read-back, nonsense tool
  arguments becoming a question, radio ignored, model down so rules answer, short commands
  skipping the model). The provider chain is tested against fake servers: a 429 rests that
  provider and the next answers, our own per-minute cap stops before the provider refuses,
  a bad key rests an hour, JSON written as text is still read.
- **Synthetic noisy-speech benchmark** (`cd backend && python ../tools/noisy_eval.py`):
  31 things drivers say in the four languages, each made noisy 12 ways (sound-alike words,
  swapped letters, a lost word, filler and radio words mixed in), 403 lines. With the
  **keyword rules only** (no model): clean lines 100% right; noisy lines 84% right, 14% did
  nothing and asked, 2% answered a different *question*, and **0 wrong trip changes**.
  Nothing is ever shared with other drivers without a yes. Two different random seeds gave
  the same picture. Honest caveats: I wrote both the noise and the repair rules, so the
  repair rules are partly tuned to this noise; the noise is mostly on Latin-script words;
  and it is text, not audio.
- **The Android app builds** (0.6.0, with the call-audio plugin) and the driver page shows
  the Yes / No card for a "Should I ...?" question (checked in a headless browser).

## What has NOT been tested (and needs you)

- **No live language model has been called.** There was no key in my workspace. The model
  layer is tested with a stand-in that returns tool calls. The first real check is step 4
  above, then the benchmark with the model on:
  `cd backend && GEMINI_API_KEY=... python ../tools/noisy_eval.py --model --limit 120`
  (120 lines uses a quarter of one day's free quota). The model name
  `gemini-3.5-flash-lite` is taken from current listings; if Google answers "model not
  found", set `GEMINI_MODEL` to the Flash-Lite name AI Studio shows.
- **How often the recogniser mishears a real driver over a real engine.** Nothing in
  software tells us that; only a cab does.
- **The call-audio plugin on real phones.** Android makers implement call mode and
  Bluetooth routing differently, and the WebView also changes audio mode when its
  microphone opens (the app re-applies the route right after the call connects). Tested to
  build, not on a phone.
- **Latency over a phone network.** Expected: rules-only turns as before; model turns add
  about 0.6 to 1.5 s (Voqalize's own short acknowledgement covers part of that). Measure it.
- **Native-speaker wording** of the new questions ("सफ़र शुरू करूँ?", "வேறு வழி தேடட்டுமா?",
  "ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸಲೇ?" and the rest). Add them to the wording review sheet.

## Field test checklist (one truck, about an hour)

Before: install APK 0.6.0 over the old one; set `GEMINI_API_KEY` on Render; check
`/api/understanding` says enabled; phone in a dashboard holder; one run **with** a
Bluetooth headset, one **without**. Keep a second person in the cab to note results.

1. **Route check.** Start a voice call. Does the screen line say Bluetooth (with headset)
   or loudspeaker (without)? Does Saathi's voice come out of the right place?
2. **Echo.** Without headset, volume high: ask "aage kya hai". Does Saathi answer once,
   and not then react to its own words? (Look for "dropped echo" in the server log.)
3. **Idle noise.** Drive 5 minutes without speaking, radio on low. Count any reply Saathi
   gives that nobody asked for. Target: none.
4. **Twenty sentences, said naturally**, ten while idling, ten at highway speed, windows
   as the driver likes them. Mix: start trip, what's ahead, how far, another route, a
   destination name, a low bridge with a height, a police check, an accident, a yes, a no,
   one sentence in a second language, one question the app can't answer. For each write:
   what was said, what the screen showed as heard (the chat line), and what Saathi did:
   right / asked / said again / wrong.
5. **Safety.** Count any trip change or saved report that the driver did not want. Target:
   zero. Every report must be read back.
6. **Two things at once.** "Chalo shuru karo aur batao kitna time lagega."
7. **Model off.** Temporarily set `LLM_MODE=off` on Render (or remove the key) and repeat
   five of the sentences: the rules must still answer.
8. **Timing.** With a stopwatch, five times: end of the driver's sentence to Saathi's first
   word. Note the network (4G bars).
9. **Afterwards**: save the server log for the drive (`turn:` lines show each line heard,
   the tools chosen, rules or model, and milliseconds) and `/api/understanding`.

Send me the sheet and the log; the misheard words that show up become the next round of
repairs, prompt hints and tests.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL` | none, `gemini-3.5-flash-lite` | first provider |
| `GROQ_API_KEY`, `GROQ_MODEL` | none, `openai/gpt-oss-20b` | second provider |
| `CEREBRAS_API_KEY`, `CEREBRAS_MODEL` | none | third provider (both needed) |
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | none | any OpenAI-compatible endpoint, last |
| `LLM_MODE` | `assist` | `assist`: model for anything but short exact commands; `always`; `off` |
| `LLM_BUDGET_S`, `LLM_TIMEOUT` | 2.5, 2.0 | give up on the model and use the rules |
| `GEMINI_RPM`/`RPD`, `GROQ_RPM`/`RPD` | 14/480, 9/95 | our own caps under the free limits |
