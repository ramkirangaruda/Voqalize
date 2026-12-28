# Driver photo checks: is the assigned driver really driving?

A fleet owner hands a truck to one driver. Sometimes someone else drives it: a cousin, a
"helper", a driver who is not on the books. Ride-hailing apps solve the same problem with a
selfie at random times. Highway Saathi does the same, on free software only, with the driver's
consent and without ever distracting a moving driver.

## What happens

1. **Consent.** The first time the driver screen opens while the truck is standing still, it
   explains in the driver's language what is taken, when, who sees it and for how long. The
   driver chooses **I agree**, **No** or **Later**. Nothing is captured without "I agree". "No"
   (or **Stop photo checks** in the menu later) deletes the enrolment, and the owner sees that the
   driver said no.
2. **Enrolment.** Three photos: looking straight, head a little left, head a little right. They
   must each show one clear face, and the same face. The owner then **approves** the enrolment on
   the fleet desk, so a stranger cannot enrol in the driver's place unnoticed.
3. **Checks at random times.** One when a trip starts, then one at a random moment 1 to 3 hours
   after the last, at most 8 a day. The time is drawn by the server with a secure random number
   and never shown, not even to the owner. The owner can also press **Check now**.
4. **Never while moving.** A check that falls due while the truck moves waits. The phone shows
   it only when the truck has stood still for 60 seconds (real GPS, speed under about 5 km/h), or
   is paused or held (simulated trucks). The phone also checks its own GPS every second while the
   camera is open: if the truck starts moving, the camera closes at once and the check waits for
   the next stop. The server refuses photos from a moving truck too.
5. **Two photos.** "Look at the camera" (a 3-second countdown), then "turn your head a little to
   your left/right". The first is compared with the enrolment; the second shows that a real head
   turned. If a photo is too dark, too far or blurred, the driver is told what to fix (for
   example "switch on the cabin light") and tries again, up to 3 times. The driver hears "Thank
   you", never the score or the verdict.
6. **The owner decides.** A clear match ends quietly. Everything else goes to **Driver checks**
   on the fleet desk, with the enrolment photo next to the two check photos, and the owner marks
   it **It's the driver** or **Not the driver**:

   | Result | When |
   |---|---|
   | Different face | similarity below 0.25 |
   | Unsure | similarity 0.25 to 0.363, or a match but no head turn seen, or the two photos look like different people |
   | No clear face | 3 tries without a usable face |
   | Missed | shown but not answered in 5 minutes, shown 3 times with the truck moving off each time, shown and not answered before the trip ended, or due for 30 minutes with the driver app not open |
   | Look at photo | automatic matching was not available (the photos are kept for the owner) |

   Nothing here stops the truck or accuses anyone by itself. A score is a hint; the owner looks
   and calls the driver.

## How the face is matched

Two free models from the OpenCV model zoo, run by OpenCV on our own server. No photo goes to any
other company or cloud service.

- **YuNet** (MIT licence, 0.2 MB) finds faces and five points: eyes, nose tip, mouth corners.
- **SFace** (Apache 2.0, int8 version 10 MB) turns the aligned face into 128 numbers. Two photos
  are "the same person" when the cosine similarity of their numbers is at least **0.363**,
  OpenCV's published threshold. On the LFW benchmark SFace scores 99.40% (int8: 99.32%).

The models are downloaded at build time by `tools/get_face_models.py` and checked against pinned
SHA-256 sums. On the free 512 MB host they run in a short-lived helper process (about 120 MB
while it works, a third of a second per photo on a laptop), which exits after a minute idle, so
the road graph keeps its memory.

## Honest limits

- **Accuracy is measured on benchmarks, not on cabs.** LFW photos are mostly good daylight
  portraits. In a cab at night, with a phone on the dashboard, glare or a turban or helmet,
  scores will be lower. That is why there is a wide "unsure" band that goes to the owner instead
  of a hard "different face". On a handful of sample photos here, the same person scored 0.75 to
  0.98 and different people 0.00 to 0.27. A field test with real drivers (below) is needed.
- **Spoofing.** The head-turn check stops the easy trick: a printed photo or a still picture on a
  phone held up to the camera. Tilting a flat picture moves the nose and the eyes together, so it
  never looks like a turn (tested on a photo tilted up to 30%). It does **not** stop a video of the
  driver turning their head played on a second phone, a mask, or a modified app that sends old
  photos. Real liveness detection needs depth or infrared cameras or paid services. The owner
  sees every doubtful photo, and the random time makes planning a trick harder.
- **The second photo's direction is not enforced.** Any clear turn counts, left or right,
  because the sign of a turn in a front-camera image has not been checked on real phones yet.
- **Look-alikes and twins** can pass. So can a driver who sits at the wheel for the check and
  hands over afterwards; random repeated checks make that harder, not impossible.
- **Identical lighting matters for enrolment.** Enrol in reasonable light; a bad enrolment photo
  makes every later check "unsure". The owner can **Reset enrolment** and the driver enrols again.
- **Wording** in Hindi, Tamil and Kannada was written by non-native speakers and needs the same
  review as the rest (`docs/wording-review/`).

## Privacy

- Consent is asked first, in the driver's language, and can be withdrawn from the menu at any
  time; withdrawing deletes the enrolment photos and their numbers.
- Photos are encrypted at rest when `FACE_PHOTO_KEY` is set (Render generates one). Without it
  they are stored as plain base64 and the fleet desk says so.
- A matched check's photos are deleted after 24 hours (`FACE_KEEP_MATCH_H`), and once the owner
  says "It's the driver"; every other check photo after 30 days (`FACE_KEEP_DAYS`). Scores and
  decisions stay.
- Set `FLEET_KEY` so only someone with the key can see the photos on the fleet desk (the page asks
  for it once). Without it, anyone who knows the fleet page's address can see them, and the page
  says so.
- India's Digital Personal Data Protection Act 2023 applies to employee face photos. This feature
  follows its spirit (notice, consent, purpose, limited retention), but it is not legal advice;
  a real fleet should get its consent text checked.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `FACE_CHECKS` | `1` | `0` turns photo checks off |
| `FACE_ENGINE` | `process` | `inline` (in the server), `off` (photos only, the owner looks) |
| `FACE_MODEL` | `int8` | `fp32` for the 39 MB float SFace |
| `FACE_MATCH` / `FACE_UNSURE` | `0.363` / `0.25` | similarity thresholds |
| `FACE_TURN` / `FACE_LIVENESS` | `0.15` / `1` | head-turn size; `0` skips the head-turn check |
| `FACE_CHECK_AT_START` | `1` | a check when a trip starts |
| `FACE_GAP_MIN_MIN` / `FACE_GAP_MAX_MIN` | `60` / `180` | random gap between checks, minutes |
| `FACE_MAX_PER_DAY` | `8` | per truck, owner's "Check now" not counted |
| `FACE_STOPPED_S` | `60` | real GPS: seconds standing still before the phone asks |
| `FACE_PHOTO_KEY`, `FLEET_KEY` | unset | encryption key, fleet desk key |

## Demo

1. Open `/driver?truck=T2` (Agree, then enrol: three photos) and `/fleet` → **Driver checks** →
   **Approve enrolment**.
2. **Check now** for T2. The driver screen asks for the two photos. Point the camera at a printed
   photo instead and the check lands on the fleet desk as **Unsure: no head turn seen**.
3. Start the trip on the driver screen and press **Check now**: nothing appears while the truck
   drives. **Pause** shows it; un-pause mid-check and the camera closes.

## Field test still to do

On a real phone in a parked truck, day and night, with 3 or more drivers: enrol each, run 10
checks each against their own enrolment and 10 against another driver's, and record the scores.
That gives real numbers for the two thresholds in a cab. Also check the camera permission prompt
on Android, and that the front-camera head turn is detected when the phone sits on the dashboard
mount.
