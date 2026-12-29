# Deploying Highway Saathi for free

This puts the server on a stable `https://` address that the Android app, the web pages and
the Voqalize voice agent can all reach. Everything here is on free plans that do not ask for
a card. Nothing costs money, and nothing turns into a paid plan by itself.

**Status (23 Dec 2026): live** at <https://highway-saathi.onrender.com>, with the Neon
database (project `voqalize`, Singapore, PostGIS on), Render Key Value
`highway-saathi-live`, and both regions' roads (120,853 road pieces). `/healthz` answers
`"version": "0.4.0", "roads": "osm", "database": "postgres", "live": "redis"`. The Android
app uses this address by default. Steps 1 to 4 below are done; they stay here in case it
ever has to be set up again.

| Piece | Where | Free plan | Why this one |
|---|---|---|---|
| Server (FastAPI, brain, roads) | Render web service, Singapore | 512 MB, 0.1 CPU, 750 h a month | No card for free instances, `https`, WebSockets and server-sent events work, deploys on every push |
| Live state (positions, alert queue) | Render Key Value, Singapore | small (about 25 MB), lost on restart | Same private network as the server, no command limit |
| Database (PostGIS: roads, reports, trips, GPS history) | Neon Postgres, Singapore | 100 CU-hours a month, 1 GB storage, sleeps after 5 idle minutes | Free and does not expire; Render's free Postgres is deleted after 30 days |
| Road data (`roads-slim.json.gz`) | GitHub release `road-data` | free for public repos | Built by a workflow from Geofabrik's OpenStreetMap extracts, downloaded while the server builds |
| Wake-up pings | the server itself, plus a GitHub workflow | free | Render stops a free server after 15 idle minutes |

Not chosen: Fly.io, Railway, Koyeb, Google Cloud Run, Azure and Oracle want a card or give
only a short trial. Hugging Face Spaces started marking Docker Spaces as paid for some new
accounts in 2026. Upstash Redis is free but allows 500,000 commands a month, which the live
state would use up in about a week.

## What you do by hand (about 20 minutes, once)

You need: the GitHub account that owns this repo, and the Voqalize agent values you already
use locally (in your `.env`).

### 1. Road data (already done; only again if the regions change)

GitHub, this repo, **Actions**, **Build road data**, **Run workflow**. It takes about 5
minutes: it downloads Geofabrik's India extracts of OpenStreetMap, cuts out the Delhi NCR and
Bengaluru areas, and publishes `roads.json.gz` (full detail) and `roads-slim.json.gz` (for
the 512 MB server) under **Releases**, `road-data`. It also refreshes itself on the 1st of
each month. It ran successfully on 22 Dec 2026.

### 2. Database on Neon

1. Go to <https://neon.com> and **Sign up** with GitHub. If any page asks for a card, stop
   and tell Claude: the server works without a database (it then keeps data in memory).
2. Create a project: any name (ours is `voqalize`), Postgres **17**, region **AWS Asia Pacific
   (Singapore)**.
3. On the project dashboard click **Connect**. Turn **Connection pooling off** (the server
   keeps one direct connection) and copy the connection string. It looks like
   `postgresql://neondb_owner:...@ep-...ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   Keep it secret: it is the database password.

You do not need to create tables or turn on PostGIS: the server does both when it starts.

### 3. Server on Render

1. Go to <https://render.com> and **Get Started** with GitHub. Allow Render to see the
   `Voqalize` repo (all repos or just this one).
2. **New**, **Blueprint**, choose `ramkirangaruda/Voqalize`, branch `main`. Render reads
   `render.yaml` and shows two free resources: the web service `highway-saathi` and the Key
   Value `highway-saathi-live`.
3. It asks for the secret values. Paste:
   - `DATABASE_URL`: the Neon string from step 2 (leave empty to run without a database).
   - `VOQALIZE_AGENT_ID`, `VOQALIZE_SECRET_KEY`, `VOQALIZE_CORTEX_URL`,
     `VOQALIZE_AGENT_SECRET`: the same values as your local `.env`. Leave them empty for
     text mode only; you can add them later under the service's **Environment** tab.
4. **Apply** (or **Deploy Blueprint**). If Render asks for a card at this point, stop and tell
   Claude rather than entering one. The first build takes about 3 to 5 minutes.
5. Your address is shown at the top of the service page, for example
   `https://highway-saathi.onrender.com` (Render adds a few letters if the name is taken).

### 4. Check it

Open `https://<your-address>/healthz`. You want `"ok": true` and `"roads": "osm"`. Then, on
your laptop in the repo folder:

```bash
FLEET_KEY=<the key> python tools/smoke_test.py https://<your-address>
```

Every line should say `ok`. Open `https://<your-address>/driver?truck=T2` and
`https://<your-address>/fleet` in the browser.

### 5. Voice

Nothing to change in Voqalize: with the two Cortex values set, the server dials out to
Voqalize's relay itself, exactly as on your laptop. The service log (Render, **Logs**) shows
`brain: dialing Cortex`. Only one brain should dial in with the same agent secret at a time,
so stop the laptop server (or remove the Cortex values from your local `.env`) when the hosted
one is live. If the Voqalize dashboard has a list of allowed web origins for the agent, add
your Render address to it.

### 6. The Android app

The app already has `https://highway-saathi.onrender.com` as its server (set in
`android-app/app/index.html` as `LIVE`, and in the phone test page). It checks the server
when it opens and should say "Connected. Version 0.4.0, roads: osm, database: postgres". If
the server was asleep, the check waits about a minute and says so.

To point it somewhere else (a laptop tunnel, or a new address if the Render service is ever
recreated under another name), type the address in the server box and tap **Check server**.
The app remembers it; **Use the live server** goes back to the default. If the hosted address
itself changes for good, change `LIVE` in those two files and build a new APK.

Get the APK: GitHub, **Actions**, **Build Android APK** (it runs by itself on every push that
changes `android-app/` or `frontend/`), open the latest run, download **highway-saathi-apk**
at the bottom, unzip it and install `app-release.apk` (allow "install unknown apps"). APKs from
version 0.3.0 on are all signed with the same key, so later ones install over it as an
update, unless you switch to a private signing key ([SECURITY.md](SECURITY.md)): then uninstall the
old app once. Versions before 0.8.0 cannot sign in, so they stop working with this server. An older APK (0.2.0 or before) was signed with a random key: uninstall it first.

### 7. The backup wake-up ping (one minute)

GitHub, this repo, **Settings**, **Secrets and variables**, **Actions**, **Variables** tab,
**New repository variable**: name `SAATHI_URL`, value `https://highway-saathi.onrender.com`
(a variable, not a secret: the workflow reads `vars.SAATHI_URL`). The
**Keep server awake** workflow then pings it every 10 minutes. Check it once: **Actions**,
**Keep server awake**, **Run workflow**; the run's log should end with the `/healthz` answer. Before a demo you can also run
that workflow by hand to wake the server.

### 8. Street-photo sign check (optional, free, five minutes)

The server can look at Mapillary's street-photo data along every route a truck is offered and
warn about height, weight, axle and no-trucks signs that nothing else we know explains. These
warnings are always marked **unverified** and never change a route until a driver or the fleet
desk confirms them. Without a token this check is simply off.

1. Open <https://www.mapillary.com/dashboard/developers> and sign up or log in (free, no card).
2. **Register application**. Name: `Highway Saathi`. Website and Callback URL:
   `https://highway-saathi.onrender.com`. Allowed: **Read** only.
3. Copy the **Client Token** (it starts with `MLY|`).
4. Render, the `highway-saathi` service, **Environment**, **Add Environment Variable**:
   `MAPILLARY_TOKEN` = the token. **Save, rebuild and deploy**.
5. Check: `/healthz` says `"sign_check": "on"`, and `/api/signs/status` shows tiles being
   checked a minute after a driver page is opened.

To measure what Mapillary has on the demo routes (coverage and sign types), run on your laptop
with the road file: `cd backend && MAPILLARY_TOKEN='MLY|...' ROADS_FILE=data/roads.json.gz python ../tools/mapillary_coverage.py > coverage.md`.

What it costs the free server: it asks for at most two Mapillary requests a second, at most
3,000 map tiles and 2,000 sign details a day (Mapillary allows 50,000 tiles a day), from a
background thread, and keeps every tile for 30 days in the database. A route of about 75 km
needs about 50 tiles, so a normal day uses a few hundred.

## How it stays awake

Render stops a free server after 15 minutes with no visits, and the voice brain's outgoing
connection to Voqalize does not count as a visit. So the server visits itself: with
`KEEP_AWAKE=1` (set in `render.yaml`) it requests its own public `/healthz` every 10 minutes.
An always-on server uses about 744 of the 750 free hours in a month, so keep only **one**
Render service running in this Render account. `/healthz` never touches the database, so the
pings do not stop Neon from sleeping.

If it ever does sleep, the first visit takes about a minute while it starts again. Reload
the page (or run the **Keep server awake** workflow) and wait for it.

## Updating

Every push to `main` that changes the server redeploys it automatically (about 3 minutes).
Changes only to the Android app, docs, tests or workflows do not redeploy. During a restart
voice calls drop for about a minute, and live positions come back from Key Value only if it
did not restart too. So **do not push during a demo**.

To change a secret: Render, the service, **Environment**, edit, **Save, rebuild and deploy**.

## Free-plan limits to know

- **Render web**, measured in a container held to the same 0.1 CPU and 512 MB, with both
  regions' roads:
  - Memory about 370 MB. That is with `roads-slim.json.gz` (road shapes simplified to 5 m,
    same network, lengths and routes). The full-detail file needs about 575 MB and gets the
    server killed, so keep `ROADS_URL` on the slim file.
  - Start-up about 2 minutes (loading 120,853 road pieces), so a restart is not instant.
  - Planning a new route takes 4 to 7 seconds (Peenya to Hosur, Delhi to Jaipur). The page
    poll takes about 0.1 s.
  - Bandwidth: 5 GB a month. An open driver page polls about 6 KB a second (compressed;
    the map pins are sent only when they change), roughly 22 MB an hour, so about 200
    page-hours a month. The fleet page still gets the full list, about 12 KB a second. Close pages you are
    not using. Without a card, Render pauses the service if the 5 GB runs out, until the
    next month.
  - Build minutes: 500 a month; a deploy takes about 3.
- **Render Key Value**: data is lost when it restarts or Render does maintenance. The app treats
  live state as losable: only "resume the trip I was on" is lost.
- **Neon**: 100 CU-hours a month. The page tick and the page poll never touch the database,
  and GPS history is written in batches every 30 s, so the database can sleep when nobody is
  driving. 5 GB of data
  transfer a month. If the limit is ever hit, Neon pauses the database until the next month
  and the server keeps running from memory.
- **GitHub Actions**: free and unlimited for public repositories. Scheduled workflows stop
  after 60 days without commits; GitHub emails you first.

## Safety

The address is public, but the data is not: the fleet page needs the fleet key, and a driver
screen needs a code from the fleet page. After the first deploy, read `FLEET_KEY` in Render under
**Environment**, sign in on `/fleet`, and make codes or an invite link for judges under
**Phones**. [SECURITY.md](SECURITY.md) has the steps, and what is still not covered.

The Voqalize secret key was visible in a screenshot earlier: create a new
key in Voqalize, put the new one in Render and your local `.env`, and delete the old one.

## Plan B for demo day: run it from your laptop

If Render is down or slow, run the server locally as usual and give it a public `https`
address with a free Cloudflare quick tunnel (no account needed):

```bash
cloudflared tunnel --url http://localhost:8000
```

It prints an address like `https://something.trycloudflare.com`; paste that into the app. The
address changes every time you start the tunnel. Set `FLEET_KEY` in `.env` first: without it the
server answers only the laptop itself.

## Other hosts

The `Dockerfile` runs the same server on any container host:

```bash
docker build -t saathi .
docker run -p 8000:8000 --env-file .env saathi
```

It downloads the road data while building (`--build-arg ROADS_URL=off` to skip). Run exactly
one copy: the simulation and the text chats live in the server's memory.

## Settings reference

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | empty (memory) | `postgresql://...` for Postgres with PostGIS |
| `REDIS_URL` | empty (memory) | `redis://` or `rediss://` for live state |
| `ROADS_URL` | `roads-slim.json.gz` in the `road-data` release | where `tools/get_roads.py` downloads roads from while building; `off` to skip |
| `ROADS_FILE` | `backend/data/roads.json.gz` | the road file to load; `demo` forces the small demo network |
| `FLEET_KEY`, `FACE_PHOTO_KEY` | made by Render | the owner's password; the key that encrypts photos ([SECURITY.md](SECURITY.md)) |
| `KEEP_AWAKE` | off | `1` to ping the server's own public `/healthz` |
| `KEEP_AWAKE_URL` | `RENDER_EXTERNAL_URL` | the public address to ping |
| `KEEP_AWAKE_EVERY` | `600` | seconds between pings |
| `VOQALIZE_*` | empty | voice; see `.env.example` |
| `MAPILLARY_TOKEN` | empty (off) | free Mapillary client token (`MLY|...`); turns on the street-photo sign check |
| `SIGN_CHECK` | `1` | `0` turns the sign check off even with a token |
