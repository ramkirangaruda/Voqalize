# Music for the road

Truck and bus drivers spend 10 to 12 hours a day alone in a cab. Music they like makes that
easier, and singing along helps a little against boredom on a long night stretch. Highway
Saathi can put on music the driver likes, chosen for the moment of the trip, without the
driver touching the phone while moving.

## Is there a free music API for recommendations? (checked 28 December 2026)

Short answer: **no API that a free app for Indian drivers can rely on.** What exists:

| Service | What a new, free app gets | Fit |
|---|---|---|
| **Spotify Web API** | Recommendations, Related Artists, Audio Features and Spotify's own playlists were closed to new apps in November 2024. Since February 2026 a development-mode app also needs a Premium account and is limited to five users, and Search returns at most 10 results. Extended access is for established businesses. | No. Nothing to recommend with, and five users. |
| **YouTube Data API v3** | Free, 10,000 units a day, with searches limited to about 100 a day per project. Its terms do not allow separating the audio from YouTube's own player. | No for a fleet; fine for one person's hobby project. |
| **ListenBrainz / MusicBrainz** (open source, free) | Open data and an API. Recommendations are built from a user's own listening history on ListenBrainz, which drivers do not have. Coverage of Indian film and folk music is thin. | Not for this. |
| **Last.fm API** | Free for non-commercial use with a key; "similar artists" and tag charts. Data is dominated by Western listeners. | Weak for Hindi, Tamil, Kannada, Bhojpuri. |
| **Jamendo** | Free, Creative Commons music, non-commercial key. | Independent artists only, not the film songs drivers ask for. |
| **JioSaavn, Gaana, Wynk** | No public API. The "JioSaavn APIs" on GitHub scrape the app's private API, against its terms. | No. |

So Saathi recommends with its **own small, rule-based recommender** and plays nothing itself.
It opens the pick in the driver's own music app with an ordinary search, which needs no key,
no account and no permission, and cannot break when an API changes.

Sources: [Spotify, Nov 2024 changes](https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api),
[Spotify, Feb 2026 developer access update](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security),
[Spotify, Feb 2026 migration guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide),
[YouTube Data API quota costs](https://developers.google.com/youtube/v3/determine_quota_cost),
[ListenBrainz API](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html).

## How it works

- **The catalogue** (`backend/app/music.py`, `CATALOGUE`): 33 stations, each a search the
  music apps understand ("Ilaiyaraaja hits", "Dr Rajkumar Kannada songs", "Punjabi bhangra
  hits", "morning bhajans Hindi"), with its language, kind (film, devotional, folk, ghazal, sufi,
  classical, dance, pop), era, energy (1 quiet to 5 lively) and whether most drivers know the
  words. Hindi, Tamil, Kannada, Telugu, Punjabi, Bhojpuri, Malayalam, Marathi and English.
  A singer we have no station for still works: their name becomes the search.
- **Taste**, said or tapped: "I like old Tamil songs, no devotional", "मुझे भजन पसंद नहीं",
  "ನನಗೆ ಹಳೆಯ ಕನ್ನಡ ಹಾಡುಗಳು ಇಷ್ಟ", the music app they use ("I use Spotify"). Stored per truck
  (`music_prefs`, migration 0014), with what they played, liked, disliked and skipped
  (`music_events`). Nothing about a driver's music is shown on the fleet desk.
- **The trip** decides how lively: a night drive (10 pm to 5 am) or a driver who says they are
  sleepy gets lively songs they can sing along to, never ghazals, kirtan or flute; a long
  drive (2.5 hours or more) gets familiar songs; the last 12 km get something calmer; early
  morning favours devotional for drivers who like it. A sleepy driver is first told to stop at
  the next dhaba for tea and rest: music does not make a sleepy driver safe.
- **Variety**: something played in the last three hours gives way; a "not this" keeps a station
  away for 30 days; a "like" brings it up; the few picks shown are not all the same kind.
- **Playing**: in the Android app, Android's "play from search" (the request voice assistants
  send) asks YouTube Music or Spotify to start playing the search at once, and Saathi's map is
  brought back to the front after 2.5 seconds. "Next song", "gaana band karo" and "phir se" are
  sent as media keys to whatever is playing. In a browser, the pick is a big button that opens
  the search link (a browser will not open a tab without a tap).
- **Voice, in any of the four languages**: "गाने लगाओ", "Kishore Kumar ke gaane lagao",
  "பாட்டு போடு", "ಹಾಡು ಹಾಕು", "next song", "something else", "बढ़िया गाना". A bare "gaana" is
  asked about first ("Should I put on some music?"). A bare "stop" is always the trip's pause,
  never the music's; stopping music needs a music word. With a free model key set, the model
  can also call `play_music`, `music_preference` and `music_control`, with every argument
  checked.
- **While moving**, the music panel shows one pick with one big button and nothing to read or
  set; changing taste is refused by the server (`409`) until the truck is stopped.

## API

| Call | What it does |
|---|---|
| `GET /api/music/catalogue?lang=` | every station, the apps, the languages, kinds, eras and moods |
| `GET /api/music/{truck}?lang=&hour=` | picks for now (one while moving), the driver's taste, app names and Android package names |
| `PUT /api/music/{truck}/prefs` | set taste (`{"prefs": {...}}`); 409 while driving |
| `POST /api/music/{truck}/prefs/say` | `{"text": "I like old Tamil songs"}` read into the taste |
| `POST /api/music/{truck}/feedback` | `{"station", "kind": played, like, dislike or skip}` |

## Not tried yet

- On a phone: play-from-search in YouTube Music, Spotify and JioSaavn (JioSaavn may only open
  its search; its search link format is not confirmed), media keys, and whether Android lets
  Saathi come back to the front after opening the music app. If it does not, the driver taps
  back once; the music keeps playing.
- During a Voqalize voice call the phone is in call mode, so Android pauses or lowers other
  music while the call is on. Music and a voice call at the same time, through the loudspeaker,
  also means the microphone hears the music. A Bluetooth headset helps; this needs the cab test.
- Station wording in Hindi, Tamil and Kannada is by non-native speakers, like the rest of the app.
