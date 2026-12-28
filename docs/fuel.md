# Fuel: before-and-after photos, a trip estimate, and checks against scams

Diesel is a truck owner's biggest running cost, and the usual ways it goes missing are well known:
fuel siphoned from a parked truck, a pump bill for more litres than went into the tank (the driver
and the pump attendant split the difference), a rate per litre above the pump's, the same bill
sent twice, and side runs with the app off. Highway Saathi gives the owner three free tools
against these. Code: `backend/app/fuel.py` (model and checks), `fuelread.py` (photos),
`elevation.py` (climb), `fuel_api.py` (web API), `frontend/static/fuel-driver.js` and
`fuel-fleet.js` (screens).

## What the driver does

* **Before a trip.** When the driver presses Start and there is no fuel photo from the last six
  hours, a sheet asks for one: **Photo** or **Short video** of the fuel gauge (the phone opens its
  camera, not the gallery, where it allows). A free vision model reads the level and the slider is
  set to it ("Saathi reads 5/8. Move the slider if that is wrong."). The driver confirms or
  corrects it, says whether the truck is empty, half or fully loaded, and can type the odometer
  (read from the photo when it is sharp). "Start without photo" is allowed; the owner sees it.
* **On the way.** The route card shows the fuel and cost for the trip before Start: "About 16 L of
  diesel (14–18) · ₹1,452 · climbs 49 m", and whether the tank (from the last photo) is enough.
* **At a pump.** Fuel tile (or the menu) > Log a refuel: a photo of the pump bill fills in litres,
  amount, rate and the pump's name; an optional gauge photo after filling; "Filled to full".
* **At the end.** The arrival card asks for a gauge photo.

A video gives three frames (at 35, 65 and 92 % of the clip) to the reader; the video itself is not
uploaded or kept. All text is in Hindi, Tamil, Kannada and English (non-native wording, to review).

## What the owner sees (Fleet desk > ⛽ Fuel)

* **Alerts**, newest first, with the photos behind them and a plain explanation, for example:
  "T1 lost about 88 l while parked. Gauge 3/4 at 21:10, 1/2 at 05:40, and the truck moved 0 km in
  between. Two gauge readings can differ by up to about 49 l on their own, so this is more than
  reading error. Check for siphoning." Each can be marked **Explained** (with a note) or
  **Looks fine**. New alerts pop up on the page and as a browser notification, and appear in
  Recent activity. The Fuel button shows the count of open alerts.
* **Per truck**: last gauge level and photo, the estimate for the trip it is on, each trip's check
  ("Adds up", "Look at it", "Doesn't add up", "Can't tell"), how many trips started without a fuel
  photo, and the mileage it has learned from full tanks.
* **Settings**: diesel price, each truck's tank size and rated km/l.

## The estimate

Per km on open road, a fully loaded truck uses `1 / rated km/l` litres (the spec-sheet figure; the
demo trucks have made-up ones). Then:

| Part | Rule | Why |
|---|---|---|
| Load | an empty truck uses 70 % of the loaded figure, linear in between | rolling resistance grows with weight, air drag does not |
| Road type | ×1.30 on roads slower than 25 km/h, ×1.15 below 40 km/h | stop-and-go and low gears |
| Climb | weight × g × metres climbed ÷ (35.8 MJ per litre × 36 % engine and gearbox efficiency) | lifting 31 t by 500 m costs about 12 l |
| Descent | gives back half of that, never more than 15 % of the road fuel | less throttle going down, but brakes waste the rest |
| Idling | 8 % of the driving time at 2 l an hour | toll queues, dhaba stops with the engine on |
| Learned | after three full-tank fills, the median of actual ÷ model, kept within 0.85–1.20 | each truck, driver and tyre set is different |
| Band | ±12 % | how far a real trip usually strays from any estimate |
| Cost | litres × the owner's diesel price, plus toll km × about ₹5.5 (2 axles), ₹6 (3 axles), ₹8.6 (multi-axle) per km | NHAI fee-rule base rates with the yearly revisions, roughly |

The climb comes from the free **Terrain Tiles** open dataset on AWS (SRTM-based, no key), read
every 200 m along the route, smoothed over a kilometre, with wiggles under 4 m ignored so noise
does not add up to hills. If the tiles cannot be fetched the estimate says "climb not known".

**Diesel price.** There is no free official live feed of Indian pump prices (the oil companies'
sites have no API, and the free community scrapers we found are unmaintained), so the owner sets
the price on the fleet page; it starts at ₹90. The last price on a logged bill is shown beside it.

## The checks

| Check | When | Flags when |
|---|---|---|
| Trip by gauge | after the trip's "after" photo | used (before + filled − after) is more than the estimate, prorated to the km driven, by more than the band and the gauge error combined, and by at least 10 l and 8 % |
| Full tank to full tank | each fill marked "Filled to full" | litres bought since the last full tank are more than the km driven should take (same rule, much smaller error) |
| Parked drop | each gauge photo | the level fell by more than two readings' error + 5 l with under 3 km driven (GPS trips or the odometer) |
| More than the tank could hold | each refuel | bill litres > tank − last level (from a photo in the last 3 h) + a tenth of the tank |
| Rate | each refuel | rate is more than 5 % off the owner's price (over 10 % above is "Check", otherwise "Look") |
| Bill arithmetic | each refuel | litres × rate is not the amount, by more than 2 % |
| Bill photo vs typed | each refuel with a bill photo | the bill reads different litres (by over 3 %), another vehicle number, a date over 18 h away, or not diesel |
| "Full" that is not | refuel with a gauge photo after | marked full but the photo reads under 80 % |
| Changed reading | each gauge photo | the model was confident (≥ 0.6) and the driver set a level 2/8 or more away |
| Same photo again | each photo | its 256-bit difference hash is within 8 bits of an earlier photo's (catches resent or re-photographed pictures) |
| Old photo | each photo | the camera time in the file is more than 3 h before it was sent (a gallery photo) |
| Odometer | trips and fill-to-fill with odometer readings | the odometer shows over 15 % more km than the tracked trips (driven with the app off) |
| Too thirsty | after full tanks | the truck has used over 15 % more than its rated mileage over its last fills (spec too hopeful, or a little goes missing every time) |

Nothing is decided by a model alone: the model's reading and the driver's number are both kept,
and every alert shows the photos so the owner can look for themselves.

## How accurate is it? (the honest part)

* **A gauge photo is coarse.** An analogue truck gauge read to the nearest eighth, with a float
  sender that is not linear and fuel sloshing on a slope, is good to about a tenth of the tank per
  reading. Between two readings that is about ±14 % of the tank: **±49 l on T1's 350 l tank,
  ±23 l on T2's 160 l tank**. So gauge checks catch big losses (a third of a tank overnight), not
  20 litres. This is a limit of the gauge, not of the photo reader.
* **Full tank to full tank is good to a few litres** (±2 % of the tank per fill: auto shut-off
  against filling to the brim), so it catches steady small losses. It needs drivers to fill to
  full and log every fill.
* **The photo reader is not measured yet.** Gemini Flash-Lite and Groq's free vision model read
  dials and printed bills well in general, but nobody has tested them on real Indian truck
  dashboards (glare, night, dirty glass, bar gauges, gauges that read only with the ignition on).
  `tools/fuel_gauge_eval.py` measures it with a key and a folder of labelled photos; please run it
  on 30 to 50 real photos before relying on the readings. The driver confirms every reading, so a
  wrong reading costs a slider move, not a false alert; the "changed reading" note only fires when
  the model was confident.
* **The estimate is a model.** Expect about ±12 % on a real trip until a truck has three full-tank
  fills, then better. Rated km/l of the demo trucks are made up.
* **The same-photo threshold is not tuned on real photos.** Recompressed copies differ by 0 to 3
  bits; we flag at 8 of 256. Two hand-held photos of the same dashboard a day apart should differ
  by far more, but this is untested.
* **What a phone cannot see.** Whether the engine is on while parked, fuel taken by hose from the
  tank between photos taken minutes apart, and anything done while the app is off. The real fix
  for exact theft detection is a fuel level sensor in the tank (about ₹8,000–15,000 a truck), which
  is outside a free build.

## Not done

* Reading the gauge needle with classic image processing on the phone: truck dashboards differ too
  much (needles, bar gauges, LCDs) for one free method without calibrating each truck.
* A live diesel price feed (none free and reliable; see above).
* The video's own recording time (MP4 header) and checking that frames come from a live camera.
* Voice: "diesel bharwaya 120 litre" is not understood yet; the driver taps.
* A driver identity check on the photo (another thread does in-cab identity photos).

## Data and privacy

Photos are stored downsized (~100 KB JPEG, at most 1024 px) in the database with the truck, time
and GPS position, and deleted after `FUEL_PHOTO_DAYS` (120). They are sent to the free vision
model only to be read; note that Google's free Gemini plan may use what it is sent to improve its models.
The three sample cases on the fleet page are drawn pictures, labelled "sample", and survive
"Reset demo".
