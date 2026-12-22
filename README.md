# Highway Saathi

A voice-first co-pilot for Indian truck drivers, plus a fleet desk the manager can
talk to. Built with [Voqalize](https://voqalize.com) in-app agents for the Voqalize
Buildathon.

Drivers speak Hindi, Tamil, Kannada or English. Saathi:

- **Takes a truck to any destination, and re-plans when the destination changes.**
  The driver types or says a place ("take me to Hosur", "जयपुर जाना है",
  "ಮೈಸೂರಿಗೆ ಹೋಗು"), even half-way through a trip, and the route is rebuilt from where
  the truck is.
- **Keeps a truck off roads it cannot pass.** It knows each truck's height, weight
  and axle load and routes around low underpasses, weight limits, truck bans and
  closed roads, using real OpenStreetMap roads (see below).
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

## Real roads, any destination

Out of the box the app runs on a small hand-drawn Delhi NCR network so it works with no
downloads. For real roads, build the road file once (it needs the internet only for this
step) and the app uses it from then on, offline:

```bash
python tools/fetch_osm.py             # Delhi NCR and Bengaluru, with the highways around them
python tools/fetch_osm.py --regions blr   # only Bengaluru (about 40 requests to Overpass)
```

This downloads highways and main roads from OpenStreetMap through the public Overpass API
(one small tile at a time, politely rate-limited, every answer cached in `tools/.osm_cache`
so a re-run downloads nothing twice) and writes `backend/data/roads.json.gz`. Commit that
file to deploy it. Restart the server and `/healthz` shows `"roads": "osm"`.

| Area | Detail | What is downloaded |
|---|---|---|
| Delhi NCR | city and surroundings | motorway, trunk, primary, secondary and tertiary roads |
| Bengaluru | city, Peenya, Whitefield, Electronic City, Hosur Road, Tumkur Road, Mysore Road, Bellary Road, NICE Road, ORR, Hoskote, Nelamangala, Dobbaspet, Bidadi, Jigani | same, in detail |
| Highways around both | Jaipur, Agra, Chandigarh, Rohtak, Meerut; Tumakuru, Mysuru, Hosur and Krishnagiri, Kolar | motorway, trunk and primary |

**What the router uses from OpenStreetMap:** `maxheight`, `maxweight`, `maxaxleload`,
`hgv=no` and `hgv=destination`, `hgv:conditional` time windows, road class (for speed),
`maxspeed`, `surface`, `lanes`, `toll`, `bridge`, `tunnel`, `oneway`. Each of these that
turns up on a road becomes a pin on the map ("From OpenStreetMap") that drivers can confirm
or dispute with "still there / gone", exactly like a driver report. Driver reports fill the
gaps; they never need OpenStreetMap to have the tag first.

**Honest gaps.** OpenStreetMap is volunteer-mapped. In India, height, weight and truck-ban
tags exist on only a small share of roads, and most low bridges and city timings are not in
it at all. The router therefore knows more than a car map but far less than a surveyed truck
atlas: treat a route as a good first guess and let drivers' reports correct it. The first
download prints how many roads carry each tag, so you can see the coverage.
Speeds are planning averages for trucks, not measurements, and travel time ignores traffic.

**City truck-entry hours.** `backend/data/local_rules.json` holds city rules (for example
"heavy trucks kept off inner roads 06:00-22:00"). The two that ship are *sample* rules, marked
unverified: the router avoids those roads while the window runs, still uses them if there is
no other way, and says so out loud. Edit the file with the real notification of your city.

**Destinations.** A built-in list of about 80 places in Delhi NCR and Bengaluru (with Hindi,
Tamil and Kannada names) answers instantly and offline. Anything else goes to OpenStreetMap's
Nominatim search (one request per second, cached, with a real User-Agent, as its usage policy
asks). Set `PLACES_ONLINE=0` to stay fully offline. A destination must be within 25 km of a
downloaded road, otherwise the agent says it does not have roads there yet.

## Android app (work in progress)

`android-app/` wraps the web pages in a Capacitor app with native GPS that keeps running
with the screen off, a keep-awake screen, and the phone's own text-to-speech. Right now it
holds a **phone test page** (GPS, microphone, Voqalize voice call, phone voices) that
produces a report. The full driver app joins it next.

- Build the APK for free: GitHub, Actions tab, "Build Android APK", Run workflow. The file
  is attached to the run. Install it on the phone (allow "install unknown apps").
- Point the app at a server over https. For a test from your laptop:
  `cloudflared tunnel --url http://localhost:8000` and paste the address into the app.
- Not verified on more than one phone yet (Android 15, one device).

Alerts reach the page two ways: pushed over `/api/stream` (server-sent events) the moment
they are raised, and by the 1 s poll as a backup. The page chimes at once, speaks one
alert at a time (danger first, stale ones dropped) and falls back to the phone's voice if
the voice call does not answer. Every alert is timed: `GET /api/alert-stats` gives the
measured delay (on the same machine the push arrives in about 1 ms against 350 to 520 ms
for the poll; real network time comes on top).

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
- **Languages.** Speech recognition runs `audira-multi` over Hindi, Tamil, Kannada
  and English, with Rohan's voice for all of them. When the reply language changes, both
  legs move together in one `configure`. Hindi, Tamil and Kannada replies spell numbers
  as words ("साढ़े तीन", "மூன்றரை", "ಮೂರೂವರೆ") so the voice reads them naturally.
- **Deterministic safety logic.** Intents are keyword rules in all four languages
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
  handling, the truck-aware router, the shared restriction store, rerouting, place
  search, and the dashboard numbers computed from the store.
- Real, once you run `tools/fetch_osm.py`: the roads, and every restriction that
  OpenStreetMap records (see the gaps above). Without that file the app uses a
  hand-drawn 14-junction Delhi NCR network that is not survey data.
- Illustrative: the preloaded sample reports (four on the demo network, three in
  Bengaluru) and the two city truck-hour rules. They are labelled "sample" on screen.
- Simulated: truck movement (sped up, adjustable), the lane-drift signal, and the
  previous week of trips on the dashboard. Diesel is an estimate from assumed
  mileage per truck and ₹90 per litre. Axle loads and the Bengaluru truck T4 are made up.
- Approximate: built-in place coordinates are town or area centres, good enough to pick
  a road, not a loading dock.
- Hindi, Tamil and Kannada wording should get a native speaker's review before a public demo.

## Layout

```
backend/
  app/geo.py        road graph, trucks, restriction rules
  app/roadnet.py    OpenStreetMap graph builder, nearest road, A* truck router, city rules
  app/places.py     destination search: built-in list + Nominatim
  app/store.py      shared state, SQLite, simulation, fleet stats
  app/lang.py       language detection, number parsing and number words
  app/copilot.py    the conversation: intents, replies, screen actions
  app/actions.py    Voqalize Action classes (the page contract)
  app/brain.py      the Voqalize Brain
  app/main.py       FastAPI: pages, API, /brain, Cortex, sessions.connect
  tests/            co-pilot tests and wire tests with the SDK's VoqalizeDriver
tools/fetch_osm.py  downloads and caches the road data
backend/data/       roads.json.gz (you build it), local_rules.json (city truck hours)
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
