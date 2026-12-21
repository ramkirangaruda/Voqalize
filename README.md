# Highway Saathi

A voice-first co-pilot for Indian truck drivers, plus a fleet desk the manager can
talk to. Built with [Voqalize](https://voqalize.com) in-app agents for the Voqalize
Buildathon.

Drivers speak Hindi, Tamil or English. Saathi:

- **Keeps a truck off roads it cannot pass.** It knows each truck's height and
  weight and routes around low underpasses, weight limits and closed roads.
- **Turns a spoken hazard report into a shared pin.** "यहाँ साढ़े तीन मीटर का पुल
  है" becomes a structured restriction at the truck's location, read back for a
  yes, saved once, and shown on every driver's map.
- **Reroutes the trucks a report affects, in their own language.** A 3.6 m truck
  behind the reporter hears a Tamil warning and gets a new route; a 3.4 m truck
  that fits carries on.
- **Warns about lane drift** (simulated signal) with a local chime and a short
  spoken line.
- **Answers the fleet manager** by voice: trips, distance, estimated diesel,
  warnings, driver reports, where each truck is. The dashboard filters as it speaks.

## Try it

```bash
cd backend
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000. With no Voqalize keys set, every page runs in **text
mode**: the same co-pilot code answers typed lines and chips, and the browser can
read replies aloud. Set the keys below for real voice calls.

### The two-truck demo

1. Open `/driver?truck=T2`, `/driver?truck=T3` and `/fleet` side by side.
2. T2 (Ramesh, Hindi): "सफ़र शुरू करो". Once T2 is past Alipur, start T3
   (Murugan, Tamil): "பயணம் தொடங்கு".
3. T2: "यहाँ साढ़े तीन मीटर का पुल है", then "हाँ". The pin drops on every map.
4. T3 is 3.6 m tall: its co-pilot warns in Tamil and reroutes via the Outer Ring
   Road and Rohtak Road. The fleet desk logs the report and the reroute.
5. T1 (Gurpreet, 4.2 m, 31 t): "start trip". It avoids the 4.0 m underpass on
   UER-II and the 25 t flyover from the start and takes the KMP Expressway.
6. Fleet desk: "which trucks had warnings?", "डीज़ल कितना लगा?".

"Reset demo" on the fleet desk clears driver reports and sends every truck back
to Kundli.

## Turning on voice

1. **Claim credits.** The Voqalize account needs credits before an agent can take
   calls (the Buildathon credit is claimed from app.voqalize.com).
2. **Create the agent** with the Voqalize MCP server
   (`claude mcp add --transport http voqalize https://app.voqalize.com/mcp/`):
   `create_agent` returns the agent id and an `sk_` key.
3. **Connect the brain**, either way:
   - *Cortex (recommended, no public URL needed):* `create_agent_credentials`
     returns `cortex_url` and `agent_secret`. Set `VOQALIZE_CORTEX_URL` and
     `VOQALIZE_AGENT_SECRET`; the server dials out on start.
   - *Inbound:* `update_agent(brain_url="wss://<your-host>/brain")`.
4. Set `VOQALIZE_AGENT_ID` and `VOQALIZE_SECRET_KEY` so `/api/voice/start` can call
   `sessions.connect` server-side. The mic button switches to a live call.

See `.env.example` for every variable.

## How it works

```
 browser (driver / fleet page)            this server (FastAPI, one process)
 ┌──────────────────────────┐   REST    ┌──────────────────────────────────────┐
 │ Leaflet map, trip card,  │──────────▶│ Store: restrictions (SQLite), events,│
 │ chips, confirm card      │◀──────────│ trips, live truck simulation          │
 │                          │  poll 1s  │ Router: Dijkstra over a truck graph   │
 │ Voqalize client (WebRTC) │           │ CoPilot: intents → reply + actions    │
 └────────────┬─────────────┘           │ CoPilotBrain (voqalize-agent-sdk)     │
              │ audio + RTVI            └──────────────▲───────────────────────┘
              ▼                                        │ text in, speech + actions out
        Voqalize voice runtime ─────────────────────────┘ (Cortex relay or wss:///brain)
```

- **One brain, two roles.** `sessions.connect` carries `init = {role, truck_id,
  lang}`. The same `CoPilotBrain` serves drivers and the manager.
- **The screen moves with the voice.** Replies carry typed Voqalize `Action`s
  (`show_route`, `show_warning`, `confirm_report`, `add_hazard_pin`,
  `fleet_filter`, …) that reach the page as RTVI `ui-command`s.
- **Speaking up unprompted.** A Voqalize agent normally speaks only after the user
  does. The page watches the shared state; when the server raises an alert (a
  restriction ahead, a lane drift) it plays a local chime at once and sends the
  event as a typed turn (`[sensor] alert 12`), so the agent explains it aloud.
- **Languages.** Speech recognition runs `audira-multi` over Hindi, Tamil and
  English, with Rohan's voice for all three. When the reply language changes, both
  legs move together in one `configure`. Hindi and Tamil replies spell numbers
  as words ("साढ़े तीन", "மூன்றரை") so the voice reads them naturally.
- **Deterministic safety logic.** Intents are keyword rules in all three languages
  (with greetings, small talk and a fallback that lists what you can say), not a
  language model, so a restriction check or a reroute is repeatable and
  testable. Reports are idempotent (a retried turn does not save twice).
- **Optional LLM fallback.** If `LLM_API_KEY` is set, lines the rules can't place are
  answered in words by an OpenAI-compatible model. It cannot reroute, save or change
  fleet data.
- **Text mode is the same code.** `/api/chat` runs the identical `CoPilot` and
  returns the same actions as JSON.

Map tiles are the standard OpenStreetMap tiles (no key), which is fine for a demo.

## The shared hazard knowledge (retrieval, honestly)

Every hazard is one record in SQLite: kind, limit, location, the road it is on, the
driver's own words, **how many drivers confirmed it**, how many said it is gone, and
when. This is retrieval, not generation, and it is not embedding search: with a few
dozen reports on one corridor, place and kind matter far more than semantics, and a
ranker you can explain is easier to trust on a road.

- **Write.** A spoken report is read back, then saved on "yes". A report of the same
  kind (and the same limit) within 1 km of an active one *confirms* it instead of
  adding a second pin. Saving is idempotent, so a retried turn cannot duplicate it.
- **Vote.** Near a driver-reported hazard the agent asks "still there, or gone?"; the
  map popups and the bottom card have the same buttons. More "gone" than
  "confirmed" removes it from every route and map.
- **Retrieve.** `app/retrieval.py` ranks reports for a question by kind match, word
  overlap with the driver's words, being on the truck's route ahead (nearer is
  better) or near the truck, number of confirmations, and recency.
- **Use.** Routing reads the active reports and avoids what this truck cannot pass.
  The agent answers "what has been reported on my route?" (also "any police checks
  reported?") from the top hits, with distances and "confirmed by N drivers".
  `GET /api/reports?truck=T2&q=...&kind=...` returns the same ranked hits.

Not done: embeddings or free-text semantic search, and expiring old reports.

## What is real and what is simulated

- Real: the Voqalize voice pipeline (once keys are set), the multilingual intent
  handling, the truck-aware router, the shared restriction store, rerouting, and
  the dashboard numbers computed from the store.
- Simplified: the road network is 14 junctions and 17 roads hand-traced along real
  Delhi NCR highways (NH44, Outer Ring Road, Ring Road, NH48, NH9, UER-II, Dwarka
  Expressway, KMP Expressway). It is not survey data.
- Illustrative: the four preloaded restrictions are samples, not verified on the
  ground.
- Simulated: truck movement (sped up, adjustable), the lane-drift signal, and the
  previous week of trips on the dashboard. Diesel is an estimate from assumed
  mileage per truck and ₹90 per litre.
- Hindi and Tamil wording should get a native speaker's review before a public demo.

## Layout

```
backend/
  app/geo.py        road graph, trucks, restriction rules, router
  app/store.py      shared state, SQLite, simulation, fleet stats
  app/lang.py       language detection, number parsing and number words
  app/copilot.py    the conversation: intents, replies, screen actions
  app/actions.py    Voqalize Action classes (the page contract)
  app/brain.py      the Voqalize Brain
  app/main.py       FastAPI: pages, API, /brain, Cortex, sessions.connect
  tests/            co-pilot tests and wire tests with the SDK's VoqalizeDriver
frontend/
  index.html, driver.html, fleet.html
  static/           page scripts, styles, vendored Leaflet and the voice bundle
  build/            rebuilds static/vendor (npm install && npm run build)
```

## Tests

```bash
cd backend && python -m pytest -q
```

The wire tests run the real brain over a socket with the SDK's conformance
driver. The SDK's own suite also passes on what applies to a real brain:
`python -m voqalize.conformance --brain-url ws://127.0.0.1:8000/brain --no-auth`
(with `VOQALIZE_ALLOW_UNVERIFIED=1` on the server).

## Deploy

`render.yaml` deploys the server as one Render web service (Python 3.12). A
`Dockerfile` is included for any other host. With Cortex the host needs no inbound
WebSocket. On a free tier that sleeps when idle, open the site a minute before a
demo so the brain reconnects.
