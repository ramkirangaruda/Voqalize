# Stops near bars, and advice the driver did not follow

What the fleet owner asked for: *"if the driver stops near an MRP (liquor) shop or a bar the
owner should get a notification about the stops, and if the driver ignored a recommendation
from the system."*

Code: `backend/app/watch.py` (stops and advice), `pois.py` (places from OpenStreetMap),
`advice.py` (what is said to the driver), `owner.py` (rules and alerts), `owner_api.py`
(endpoints), `frontend/static/stops.js` (the fleet panel). Tests: `backend/tests/test_stops.py`.

## What the owner gets

| Alert | When | Default |
|---|---|---|
| **Stopped near a bar or liquor shop** (high) | a stop of 5 min or more during a trip, with a bar, pub, liquor or wine shop within 75 m | on |
| **Moved on** (info) | when that truck drives off, with the total time | on |
| **Long unplanned stop** (medium) | 45 min standing anywhere that is not the trip's start or end, a rest area, a toll plaza or a stop Saathi suggested | on |
| **Skipped a break** (high) | Saathi asked for a break and no stop of 20 min followed within 30 min | on |
| **Kept speeding** (medium) | Saathi asked to slow down and the truck was still over the limit 60 s later | on |
| **Drove past a restriction** (high) | Saathi rerouted around a low bridge, weight limit or truck ban and GPS then shows the truck passing it | on |
| **Left the suggested route** | any GPS departure from the route | **off**: drivers leave a route for good reasons too |

Every number above is a rule the owner can change on the fleet page (**Stops & advice →
Rules**), or with `PUT /api/owner/rules`. Repeats of the same "not followed" alert reach the owner
at most once per half hour per truck; every one is still saved and listed.

Each alert names the driver, the truck, the place, the distance to it, how long the stop has
lasted, the trip's destination and, where there was one, the break Saathi had suggested. It
reaches the owner three ways:

1. **On the fleet page at once**: a card and a chime, over the same push channel the driver
   alerts use (`/api/owner/stream`, server-sent events; Redis when it is set, so it works with
   several servers). A desktop notification too, if the owner allows it.
2. **On the owner's phone, free**: set `OWNER_PUSH_URL` to an [ntfy](https://ntfy.sh) topic
   (free, open source, no account), for example `https://ntfy.sh/saathi-<long random words>`,
   and subscribe to the same topic in the ntfy app. Anyone who knows a topic name can read it,
   so make it long and random, or run your own ntfy server. The push names only the truck;
   `OWNER_PUSH_DETAILS=1` adds the driver, place and reason.
3. **In the list**: every stop, alert and piece of advice is kept (Stops & advice panel,
   `GET /api/owner/stops`, `/api/owner/notices`, `/api/owner/advice`). The owner can mark a
   stop *OK*, *Explained* (with a note) or *Follow up*.

The fleet desk also answers by voice or text: "which trucks stopped near a bar?",
"कौन शराब की दुकान के पास रुका?".

## How a stop is found

From the phone's GPS (or the simulator's clock for simulated trucks), during a trip only:

- slower than 5 km/h, and staying within 50 m (plus the phone's accuracy) for 5 minutes, is a
  stop. Short halts at a light or a toll queue are not.
- a phone that goes quiet and comes back in the same place was parked the whole time (up to
  30 min of silence).
- if the truck kept inching forward during the "stop" (a jam or a queue), it is saved as
  **slow traffic** and no bar or long-stop alert is sent.
- planned: within 300 m of the trip's start or destination, held before a restriction, or at
  the place Saathi suggested for a break.

## How the place is found

OpenStreetMap places, fetched from the public Overpass API one map square (about 2 km) at a
time, and kept in the database (`pois`, `poi_tiles`) for 14 days. The squares along a route are
fetched when a trip starts, and the squares around a stop at once, so a stop is usually looked
up within seconds and works offline after that. If the square arrives after the alert would
have gone, the stop is looked at again and the alert goes then ("found after the map lookup").
One request every 6 s at most, 400 a day, with back-off when the server is busy.
`POIS_ONLINE=0` (or `PLACES_ONLINE=0`) turns lookups off.

| Category | OpenStreetMap |
|---|---|
| bar or liquor shop | `shop=alcohol`, `shop=wine`, `amenity=bar`, `pub`, `biergarten`, `nightclub`; a restaurant with `bar=yes`; or a name that says so: *wine shop*, *English wine*, *beer*, *bar & restaurant*, *theka*, ठेका, शराब, TASMAC, MSIL, BEVCO |
| fuel | `amenity=fuel` |
| dhaba or restaurant | `amenity=restaurant`, `fast_food`, `cafe`, `food_court` (a name with *dhaba* is a dhaba) |
| rest area | `highway=rest_area`, `services`, truck parking (`amenity=parking` + `hgv`), public toilets |
| repair | `shop=car_repair`, `tyres`, `truck_repair` |
| toll | `barrier=toll_booth` |

The demo network has seven **sample** places (an Alipur wine shop, dhabas, fuel stations, a
lay-by), labelled "(sample)" wherever they show.

## Advice and whether it was followed

| Advice | Given when | Followed | Not followed |
|---|---|---|---|
| Take a break | 4.5 h of driving without a 20 min stop (Motor Transport Workers Act, 1961, s.13: a half-hour rest within five hours), or the driver says they are sleepy. Names the first rest area, fuel station or dhaba within 20 km ahead, never a bar | a 20 min stop within 30 min (15 min when sleepy) | no such stop; asked again an hour later |
| Slow down | over the truck limit (80 km/h on highways and expressways, 60 elsewhere, from the MoRTH notification of April 2018; plus 5 km/h) for 15 s | back under within 60 s | still over after 60 s |
| Keep off a restricted road | the co-pilot warns that a restriction blocks this truck | trip ends without passing it | GPS passes within about 40 m after a reroute. If no other route existed, it counts as *could not be checked*, not as ignored |
| Suggested route | always | | a GPS departure (saved; owner alert off by default) |

The driver hears the break and speed advice in their language (Hindi, Tamil, Kannada,
English), like any other alert.

## Fairness and honesty, on purpose

- **Near is not in.** Every alert says "being near a place is not proof of going in", and
  names the closest place too: a truck parked at a fuel station with a liquor shop 70 m away
  reads differently from one parked at the shop door.
- **The map is incomplete.** Many liquor shops, bars and dhabas are not on OpenStreetMap, and
  some that are have closed. A stop next to nothing we know is "a place not on the map", and
  one not looked up yet says so.
- **Traffic is not a stop**, and the depot or customer is not news even if a bar is next door.
- **Only trips are watched.** Nothing is tracked when no trip is running.
- **Drivers should know.** Tell drivers that stops and speed during trips are shared with the
  fleet owner, and why. A tool that drivers feel is spying on them gets switched off; one that
  also suggests their rest stops and dhabas is one they keep.
- The owner can mark any stop as explained, and that note stays with it.

## Try it

```bash
cd backend && uvicorn app.main:app --port 8000          # open /fleet
curl -X POST localhost:8000/api/trucks/T2/start
python tools/replay_gps.py --truck T2 --route --stop-at-km 9.1 --stop-min 8 --warp --rate 40
```

T2 drives the demo route and parks for 8 minutes next to the sample Alipur wine shop: after 5
minutes the fleet page shows "T2 stopped near a liquor shop", then "moved on after 8 min".
Add `--speed 26` (94 km/h) to see speed advice spoken on the driver page and, a minute later,
"kept over the speed limit" on the fleet page. `--warp` replays a long stop in seconds; use it
on a demo server only. With simulated trucks, pausing a truck for long enough makes a stop too.

## Not done, and not measured

- Not tried with a real phone in a real truck. The thresholds are reasoned defaults, not tuned
  on real stops.
- Overpass was not reachable from the build machine, so live lookups were tested with a recorded
  answer, not against the real server. Coverage of liquor shops in OpenStreetMap India is not
  measured.
- Speed limits are by road class only (highway or not); OpenStreetMap `maxspeed` is not read
  per road yet, and state limits differ.
- Phone push (ntfy) is tested against a fake server, not a real phone.
