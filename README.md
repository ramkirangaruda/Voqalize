# Highway Saathi

**A voice co-pilot for Indian truck drivers that turns one driver's spoken warning into a
safer route for every truck behind them.** Built on [Voqalize](https://voqalize.com) in-app
voice agents for the Voqalize Buildathon (December 2026 to January 2027).

> यहाँ साढ़े तीन मीटर का पुल है।
> *"There's a three-and-a-half metre bridge here."*
>
> One Hindi sentence from Ramesh near Bawana becomes a pin on every map. Moments later
> Murugan's 3.6 m truck, behind him on the same road, hears a warning in Tamil and is
> rerouted before he reaches the bridge. Ramesh's own 3.4 m truck fits, so he carries on.

## Why this matters

- India recorded **4,80,583 road accidents and 1,72,890 deaths in 2023**, the highest
  ever, and national highways carried 35.8% of fatal crashes
  ([MoRTH, Road Accidents in India 2023](https://morth.nic.in/sites/default/files/Road-Accident-in-India-2023-Publications.pdf),
  [summary](https://www.business-standard.com/india-news/road-accidents-up-4-2-in-2023-172k-lives-lost-despite-safety-push-125082901336_1.html)).
- Truck drivers work about **12 hours and 417 km a day**, and almost half say they drive
  while sleepy ([SaveLIFE Foundation survey of 1,217 drivers, 2020](https://www.autocarpro.in/news-national/most-truck-drivers-in-india-are-sleep-deprived-compromise-road-safety-savelifeshardhitting-report-55710)).
  A driver like that cannot read a screen or type, and many prefer their own language to
  English.
- Car maps do not know a truck's height or weight. Low bridges, weight limits and city
  truck-entry hours are mostly missing from open map data in India, and the people who know
  where they are are the drivers who just passed them.

Highway Saathi gives those drivers a co-pilot they talk to, in Hindi, Tamil, Kannada or
English, and gives what they say back to every other truck on the road.

## What makes it different

1. **Voice is the input, not just the output.** The headline feature is crowd reporting by
   voice: a spoken sentence in any of four languages becomes a structured restriction (kind,
   limit, location), is read back for a yes, saved once, and shown on every map. Nobody types.
2. **One report, many trucks, many languages.** The report is stored once. Each affected
   truck is checked against its own height, weight and axle load, and only the trucks that
   cannot pass are warned and rerouted, each in its driver's language.
3. **The agent speaks up first.** A Voqalize agent normally answers only after the user
   speaks. Saathi's page watches the shared state and, when a restriction appears ahead,
   plays a chime and hands the agent a typed event so it explains the danger out loud
   without being asked.
4. **The screen moves with the voice.** Every reply carries typed Voqalize actions
   (`show_route`, `show_warning`, `confirm_report`, `add_hazard_pin`, `fleet_filter`) so
   the route, the pin and the warning card appear as the agent says them.
5. **One brain, two roles.** The same agent is the driver's co-pilot and the fleet
   manager's desk ("which trucks had warnings?", "डीज़ल कितना लगा?"), filtering the
   dashboard as it answers.
6. **Safety logic is not left to a language model.** Restriction checks, rerouting and
   saving are deterministic rules that are tested and repeatable. An optional language
   model only fills in small talk and can never reroute or save.

## What it does today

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
- **Asks passing drivers to keep reports honest.** Near a driver-reported hazard it asks
  "still there, or gone?", and enough "gone" votes take the pin off every map.
- **Checks street photos for signs the maps miss.** Along every route a truck is offered,
  it looks up the height-limit, weight-limit, axle-limit and no-trucks signs that Mapillary's
  image recognition found in free street-level photos. Signs that OpenStreetMap and the
  drivers' reports already explain are dropped; the rest show as **unverified** "?" pins and
  are spoken as unverified ("a street photo shows a height limit sign in 1.2 km, it's not on
  our map, so your route stays the same; is the sign there?"). The driver answers by voice
  ("yes, 4.2 metres" or "no sign") or with a tap, and the fleet desk can check the photo and
  confirm or dismiss it. A confirmed sign becomes a normal restriction that routing respects.
- **Tells the owner who was driving and why for every chalan.** The owner pastes the
  e-challan SMS (or types the chalan and adds a photo) on the fleet desk's **Chalans** panel.
  It names the driver (from the shifts recorded when another driver takes a truck, else the
  assigned driver), the trip, where the truck was and how fast by GPS against the national
  goods-vehicle limit for that road, Saathi's warnings in the 30 minutes before (and whether
  they were about that spot), and the restrictions and city truck hours in force. It says
  whether the trip data backs the offence on the chalan, suggests who usually pays, and flags
  doubts: GPS far from the chalan place, a plate that is not in the fleet, or a payment link
  that is not a government site (a known scam).
- **Tells the owner when a truck stops near a bar or liquor shop, and when advice is
  ignored.** From the GPS it notices every stop during a trip, looks up what is next to it in
  OpenStreetMap (bar, liquor or "MRP" wine shop, fuel, dhaba, rest area, repair, toll) and
  alerts the fleet page at once (and the owner's phone, free, through ntfy): "T2 stopped
  8 min, 56 m from a liquor shop; being near is not proof of going in". It also tracks the
  advice it gives (take a break after 4.5 h, slow down, keep off a restricted road) and
  reports what the driver did. Rules are the owner's to set; traffic jams, depots and
  suggested rest stops do not raise alerts. See `docs/stops-and-advice.md`.
- **Keeps diesel honest.** Before and after each trip the driver photographs (or films a few
  seconds of) the fuel gauge; a free vision model suggests the level and the driver confirms it.
  Refuels are logged with the pump bill, read from its photo. Before Start the route card shows
  the trip's diesel and cost ("About 16 L (14–18) · ₹1,452 · climbs 49 m"), from the route's
  roads, climb (free elevation data), load and the truck's mileage, learned from full tanks.
  After the trip the owner is told when fuel does not add up: more used than the trip should take,
  a tank that dropped while parked, a bill for more than the tank could hold or at a high rate,
  the same photo or bill sent twice, odometer km no trip explains. Each alert shows the photos and
  how sure we are. Details and accuracy limits: [docs/fuel.md](docs/fuel.md).
- **Checks who is driving, at random times.** With the driver's consent, the driver app
  asks for two quick selfies at random moments, only when the truck is stopped, and compares
  the face with the driver's enrolment photo using free open models on our own server. A
  different face, an unsure score, a photo of a photo (no head turn) or no answer goes to the
  fleet desk with the photos, and the owner decides. Details: [docs/driver-identity.md](docs/driver-identity.md).
- **Puts on music the driver likes, safely.** "किशोर कुमार के गाने लगाओ", "இளையராஜா பாட்டு போடு",
  "ಹಳೆಯ ಕನ್ನಡ ಹಾಡು ಹಾಕು", or just "gaane lagao": the co-pilot picks a station from what the driver
  has said they like (language, film, devotional, folk, era, singers, things they don't want) and
  from the trip (a night drive or a tired driver gets lively songs to sing along to and a "stop
  for tea" first; nearly there, something calmer), then opens it in the driver's own music app
  (YouTube Music, Spotify, JioSaavn or YouTube). In the Android app it plays straight away by
  Android's "play from search"; "next song", "gaana band karo" and "something else" work by
  voice. While the truck moves the music panel shows one pick and nothing to set. No music API
  and no key: see [docs/music.md](docs/music.md) for why.
- **Finds cheap, good places to eat on the way.** Along every route it lists the dhabas,
  restaurants and tea stalls next to the road (from OpenStreetMap, built offline), and scores
  them for what a truck driver cares about: cheap, room to park a truck, open when the truck
  gets there, veg or non-veg as the driver likes, on this side of the road, and what other
  drivers said about it. Near meal times it speaks up first ("Lunch stop in 28 km, about 30
  minutes: Punjabi Dhaba, on your left. Cheap, truck parking."), each route choice shows its
  food stops, and the driver can ask "कहाँ खाना खाऊँ?" or "veg dhaba kitni door hai?". After a
  stop of ten minutes or more it asks how the food was; "four stars, thali was eighty rupees,
  parking yes" is read back, saved on a yes and used for every other truck. A driver can add a
  dhaba the map does not have by voice or with a tap. The fleet desk sees each truck's next food
  stop, where drivers stopped to eat and for how long, and the best-rated places.
- **Warns about lane drift** (simulated signal) with a local chime and a short
  spoken line.
- **Answers the fleet manager** by voice: trips, distance, estimated diesel,
  warnings, driver reports. The dashboard filters as it speaks.
- **Navigates like a phone maps app, for a truck.** The driver screen (`/driver`, and the
  Android app) is a full-screen map that turns and tilts with the truck: a search bar, a
  choice of truck-legal routes with time, distance, tolls and reports on each, then a big
  next-turn card ("Turn left onto Hosur Road", with the turn after it), spoken turn prompts
  in Hindi, Tamil, Kannada or English, speed, arrival time, re-centre, compass, and a day
  and night look. Our own design on free OpenStreetMap maps (MapLibre GL with OpenFreeMap
  vector tiles, no API key); not a copy of any other app. The tiles along a route are kept
  on the phone, so the map still shows when the signal drops.
- **Runs on a phone.** The Android app (Capacitor, built free on GitHub Actions) carries the
  same driver screen, sends real GPS with the screen off, holds a Voqalize voice call and
  speaks with the phone's own voice as a fallback.

## Submission material

- Demo video script and shot list: [docs/demo-script.md](docs/demo-script.md)
- Native-speaker wording review (Hindi, Tamil, Kannada):
  [docs/wording-review/](docs/wording-review/)
- What is real and what is simulated: [below](#what-is-real-and-what-is-simulated)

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
- The app talks to the hosted server, `https://highway-saathi.onrender.com`, out of the box
  (see `docs/DEPLOY.md`). To use your laptop instead, run
  `cloudflared tunnel --url http://localhost:8000` and paste that address into the app's
  server box; **Use the live server** switches back.
- Every APK is signed with the same debug key (`android/app/saathi-debug.keystore`), so a
  new one installs over the old one and keeps its settings.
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
- **Free speech in a noisy cab.** A driver can say anything, in any mix of Hindi,
  Kannada, Tamil and English. A free language model (Gemini Flash-Lite, or Groq; no card)
  reads each line with the conversation so far and *chooses the co-pilot's tool* and its
  arguments, expecting misheard words ("pool" for pul, "for meter" for four metres). The
  keyword rules read the same line in parallel and answer alone when the model is slow,
  out of free quota or offline. Noise turned into text and the agent's own voice coming
  back through the mic are dropped. Details: [docs/noisy-cab.md](docs/noisy-cab.md).
- **One safety gate, whoever understood.** The model only picks a tool; the co-pilot's
  own code runs it. Unsure readings are asked about ("Should I start the trip?", with
  Yes/No on screen), an unclear yes is asked again, and anything every driver will see (a
  new hazard, "it's gone") is read back and needs a yes, every time. Restriction checks
  and rerouting stay deterministic and testable. Reports are idempotent.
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

We would rather a judge trust a smaller claim than doubt a bigger one.

| Part | Status |
|---|---|
| Voqalize voice call (speech in, speech out, screen actions) | **Real**, once the Voqalize keys are set. Without keys the same code runs in text mode. |
| Understanding Hindi, Tamil, Kannada and English | **Real.** With a free model key set, free speech is read by the model (it picks the tool); without one, or when it is slow or out of quota, keyword rules in all four scripts plus romanised Hindi answer. Tested on synthetic noisy text, **not yet on real cab audio**. |
| Truck-aware routing (height, weight, axle load, truck bans, time windows) | **Real** code, A\* over a road graph. |
| Roads | **Real OpenStreetMap roads** after `tools/fetch_osm.py` has been run. Without that file the app uses a hand-drawn 14-junction Delhi NCR network that is not survey data, and the Bengaluru truck (T4) is not available. |
| Restrictions from OpenStreetMap | **Real tags**, but sparse: most Indian low bridges and truck bans are not mapped. |
| Driver reports, voting, retrieval, rerouting other trucks | **Real**, stored in SQLite and shared between all pages. |
| Preloaded sample reports (four in NCR, three in Bengaluru) and the two city truck-hour rules | **Illustrative**, labelled "sample" on screen. |
| Truck movement on the demo | **Simulated** (sped up). The Android app and `tools/replay_gps.py` feed real or recorded GPS instead. |
| Stops near bars and liquor shops, advice followed or ignored | **Real** logic on real or replayed GPS, tested with replayed traces. Places are **real OpenStreetMap data** (looked up online, then cached), but many Indian liquor shops and dhabas are not on the map; the demo network uses seven **sample** places. Not yet tried in a real truck. |
| Lane drift | **Simulated** signal. There is no camera or lane detection. |
| Fleet history (last week's trips, km, warnings) | **Simulated**. Diesel is an estimate from assumed mileage per truck and ₹90 a litre. |
| Chalans | **Real analysis** of whatever trip, GPS and warning data was recorded at that time; entered by the owner (paste the SMS or type it), since the e-challan portal has no free API for fleets. Speeding is checked against the national goods-vehicle limits (MoRTH 2018: 80 km/h on expressways and four-lane divided roads, 60 elsewhere), not local signboards; load is not recorded, so overloading cannot be checked. The SMS reader was written from typical message wording, **not yet tried on many real messages**. The two preloaded chalans are **samples**. |
| Fuel gauge and pump-bill reading from photos | **Real** with a free Gemini or Groq key, **not yet measured** on real truck dashboards (`tools/fuel_gauge_eval.py`). The driver always confirms the level. Without a key the level is set by hand and the photo is kept. |
| Fuel checks (trip, full-to-full, parked drop, bills) | **Real** rules. A gauge photo is only good to about ±14 % of the tank between two readings, so gauge checks catch big losses; full tank to full tank is good to a few litres. The three fuel cases preloaded on the fleet page are **samples** (drawn gauges). |
| Trip fuel and cost estimate | **Model with assumed numbers** (rated km/l, 70 % when empty, climb physics, idling, tolls per km), about ±12 % until a truck has three full-tank fills. Climb from free SRTM elevation tiles. Diesel price is set by the owner (no free live price feed). |
| Truck dimensions, drivers and the T4 axle load | **Made up** for the demo. |
| Place coordinates | **Approximate**: town or area centres, good enough to pick a road, not a loading dock. |
| Hindi, Tamil and Kannada wording | Written by non-native speakers, **not yet reviewed**. The review sheet is in `docs/wording-review/`. |
| Android app | **Working test build**, tried on one phone (Android 15). Not tested in a moving truck yet. |
| Turn-by-turn steps | **Real**, worked out from the route's road pieces (junctions, slip roads, name changes). No lane data, and OpenStreetMap junction detail in India is uneven, so an odd "U-turn" or a missed slight turn is possible. |
| Map tiles | **Real** OpenStreetMap data drawn from OpenFreeMap's free tiles; plain OpenStreetMap tiles are the fallback if those cannot be reached. |
| Street-photo signs (Mapillary) | **Real data** once a free Mapillary token is set; off without one. Coverage on Indian roads is patchy and photos can be years old; Mapillary's sign types do not include the number on the sign, so whoever confirms one supplies it. Shown only as **unverified** until a person confirms it. |
| Driver photo checks | **Real** face matching (OpenCV YuNet + SFace, free models, 99.3% on the LFW benchmark), on our server. **Not yet measured in a cab** or on more than sample photos; the head-turn check stops a held-up photo, not a replayed video. The owner reviews every doubtful check. |
| Music for the road | **Real picks, no streaming.** A hand-made catalogue of 33 well-known stations, scored on the driver's taste and the trip; opened as a search in the driver's own music app. Play-from-search, media keys and returning to the map after opening the music app are written but **not yet tried on a phone**. |
| Food stops (dhabas, restaurants) | **Real OpenStreetMap places** once `food.json.gz` is downloaded (`tools/get_roads.py`) or built (`tools/build_food.py`); without it only the places drivers add. Prices, ratings and truck parking are mostly **not in OpenStreetMap for India**: "cheap" is guessed from the kind of place and its name until drivers rate it, and "truck parking" is often a guess from a nearby fuel pump or parking area (shown as "likely"). Opening hours are used only when mapped. |
| Cab noise | **Mitigated, not measured.** The Android app opens the mic in phone-call mode (the phone's echo canceller and noise suppressor), prefers a Bluetooth or wired headset, and drops noise and echo lines; misheard words are handled as above. How well this works over a real engine needs the field test in docs/noisy-cab.md. |

## Layout

```
backend/
  app/main.py       FastAPI: pages, API, /brain, Cortex, sessions.connect
  app/brain.py      the Voqalize Brain
  app/actions.py    Voqalize Action classes (the page contract)
  app/copilot.py    the conversation: intents, the safety gate, replies, screen actions
  app/understand.py free speech: the language model picks the tool, rules as the floor
  app/llm.py        free model providers (Gemini, Groq, ...), quotas, fallback
  app/hearing.py    noise and echo lines, misheard-word repair
  app/lang.py       language detection, number parsing and number words
  app/geo.py        road graph, trucks, restriction rules
  app/roadnet.py    OpenStreetMap graph builder, nearest road, A* truck router, city rules
  app/guidance.py   turn-by-turn steps for a route
  app/livegps.py    phone GPS fixes -> position on route, off-route detection
  app/places.py     destination search: built-in list + Nominatim
  app/retrieval.py  search over the shared driver hazard reports
  app/signs.py      Mapillary street-photo sign check (unverified signs along a route)
  app/chalans.py    chalan log: who was driving (driver shifts), likely reason, SMS reader
  app/chalan_api.py the chalan and driver-shift endpoints
  app/fuel.py       fuel: trip estimate, gauge and refuel log, the checks, owner alerts
  app/fuelread.py   fuel photos: shrink, same-photo hash, camera time, free vision reading
  app/elevation.py  climb along a route from free elevation tiles
  app/fuel_api.py   /api/fuel/... (driver photos and refuels, fleet panel, settings)
  app/identity.py   driver photo checks: consent, enrolment, random checks, owner review
  app/identity_api.py  their HTTP API (/api/identity/...)
  app/faces.py      face detection and matching (OpenCV YuNet + SFace), helper process
  app/music.py      music for the road: taste, trip-aware picks, links to the driver's music app
  app/mvt.py        small Mapbox Vector Tile reader used by signs.py
  app/food.py       food stops along a route: OSM places, scoring, meal timing, driver ratings
  app/foodtalk.py   food by voice: where to eat, rate after a stop, add a dhaba, veg or non-veg
  app/store.py      shared state, simulation, trips, fleet stats
  app/watch.py      stops during trips, advice followed or ignored, owner alerts
  app/pois.py       OpenStreetMap places near the road (bars, liquor shops, fuel, dhabas)
  app/advice.py     advice wording for drivers and owners
  app/owner.py      the owner's rules and alerts (page push, ntfy phone push)
  app/owner_api.py  /api/owner/... endpoints
  app/db.py         database layer: PostgreSQL + PostGIS in production, SQLite locally
  app/live.py       live state (truck positions, alert queue, trips): Redis or in memory
  app/keepawake.py  self-ping so a free host does not sleep
  migrations/       numbered SQL migrations (*.pg.sql run on PostgreSQL only)
  tests/            co-pilot tests and wire tests with the SDK's VoqalizeDriver
backend/data/       roads.json.gz and food.json.gz (downloaded or built), local_rules.json (city truck hours)
tools/              road data (get_roads, fetch_osm, osm_from_pbf, slim_roads, load_roads_db, build_food),
                    smoke_test.py, replay_gps.py, noisy_eval.py, mapillary_coverage.py,
                    fuel_gauge_eval.py, get_face_models.py
frontend/
  index.html, driver.html, fleet.html
  static/           page scripts and styles: driver (navmap, navstyle, navtext, tilecache, foodui),
                    fleet, chalans (the chalan panel), stops (owner alerts panel),
                    fuel-driver / fuel-fleet (fuel panels), idcheck / idfleet (driver photo
                    checks), alerts, agent (voice), music, base (which server); vendored
                    MapLibre,
                    Leaflet and the voice bundle
  build/            rebuilds static/vendor (npm install && npm run build)
android-app/        Capacitor Android app (GPS, offline queue, call audio, music); APK built by
                    the "Android APK" workflow
```

## Tests

```bash
cd backend && python -m pytest -q
```

The wire tests run the real brain over a socket with the SDK's conformance
driver. The SDK's own suite also passes on what applies to a real brain:
`python -m voqalize.conformance --brain-url ws://127.0.0.1:8000/brain --no-auth`
(with `VOQALIZE_ALLOW_UNVERIFIED=1` on the server).

## Security

Every call for data needs a sign-in: the owner's fleet key, or a phone the owner connected to one
truck. On your own computer (`http://localhost:8000`) nothing is asked while `FLEET_KEY` is empty.
How it works, how to set it up and what it does not cover: [docs/SECURITY.md](docs/SECURITY.md).

## Deploy

Free hosting, no card: the server on Render (Singapore), live state in Render Key Value,
PostGIS on Neon, and the OpenStreetMap roads published by the **Build road data** workflow.
`render.yaml` sets it all up; **[docs/DEPLOY.md](docs/DEPLOY.md)** has the one-time steps
(about 20 minutes), the free-plan limits and a plan B for demo day. With Cortex the host needs
no inbound WebSocket, and the server pings itself so the free plan never puts it to sleep.
Check any running server from outside with `python tools/smoke_test.py https://<address>`.
A `Dockerfile` is included for any other host.
