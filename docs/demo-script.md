# Demo video: script and shot list

**Length:** 3:00 (a 2:00 cut is marked at the end). Check the Buildathon submission form for
its length limit before you record.
**Story in one line:** one driver's spoken warning, in Hindi, reroutes a different truck,
in Tamil, before it reaches a bridge it cannot pass.
**What the judges score:** creativity, unique use of the agent, real-world impact. Every
shot below says which one it serves.

Every spoken line below was produced by the app's own code on 22 Dec 2026 (text mode, the
same code the voice call runs), so the subtitles match what the agent will say. If the
wording changes after the native-speaker review, re-run the lines in text mode and update
the subtitles.

---

## Before you record (pre-flight)

Do these in order, on the machine you will record on.

1. **Pull and restart.** `git pull`, then restart the Python server (only static files
   update on refresh). Open `http://localhost:8000/healthz` and check the version.
2. **Real roads.** `/healthz` should show `"roads": "osm"`. If it does not, run
   `python tools/fetch_osm.py` once (needs internet, takes a while, cached after) and
   restart. Once the "Build road data" GitHub workflow has published the file,
   `python tools/get_roads.py` downloads it ready-made instead. Without this file the Bengaluru truck (T4) does not exist and shot 8 cannot be
   filmed. Shots 1 to 7 work either way, but say "demo network" in the captions if you film
   them without real roads.
   **Sign-in.** On this computer nothing is asked while `FLEET_KEY` is empty. Filming with a
   phone or the live server: sign in on `/fleet` and connect each phone under **Phones** before you
   start ([SECURITY.md](SECURITY.md)). Never film the fleet key or a code.
3. **Voice on.** The four `VOQALIZE_*` variables are set and the mic button starts a live
   call. Test one Hindi line end to end.
4. **Reset.** On `/fleet` press **Reset demo**. Every truck goes back to Kundli and driver
   reports are cleared.
5. **Windows.** Three browser windows, same size, no bookmarks bar, zoom 100%:
   - left: `/driver?truck=T2` (Ramesh, Hindi, 3.4 m)
   - right: `/driver?truck=T3` (Murugan, Tamil, 3.6 m)
   - a third tab or window: `/fleet`
6. **Two voices, two microphones.** If T2 and T3 both hold live calls on one laptop, both
   agents hear whoever speaks. Pick one:
   - **Best:** open T3 on a phone (Chrome, through `cloudflared tunnel --url
     http://localhost:8000`, which is free) in a dashboard holder, and mirror it into the
     recording with [scrcpy](https://github.com/Genymobile/scrcpy) (free). The phone has
     its own mic and speaker, which also shows the judges it runs on a phone.
   - **Simple:** keep T3 on the laptop in text mode (no call). The browser reads its
     replies aloud. Add the caption "T3 in text mode" so nobody thinks it is hidden.
7. **Speakers.** A Hindi speaker for Ramesh, a Tamil speaker for Murugan (one line), a
   Kannada speaker for Manjunath (one line). Each line is short; they can read it off a card.
8. **Quiet room**, phone on Do Not Disturb, notifications off on the laptop.
9. **Recording:** [OBS Studio](https://obsproject.com) (free), 1920x1080, 30 fps, desktop
   audio and mic on separate tracks so the agent's voice can be raised in the edit.
   Edit and subtitle in [Shotcut](https://shotcut.org) or DaVinci Resolve (both free).

### Rough edges to keep off camera

Found while preparing this script (they are reported to the developers):

- "where is Murugan" on the fleet desk gives his week's numbers, not where he is. Ask
  "which trucks had warnings?" instead.
- "any police checks reported?" answers with everything ahead, not just police.
- A nonsense destination can match a real place through online search. Only say
  destinations from the built-in list (Manesar, Gurugram, Hosur, Mysuru, Tumakuru...).
- "take me to Dwarka" is not in the built-in list and may not be found.
- After the reroute, Murugan's Tamil line names UER-II again ("via Dwarka Expressway and
  UER-II") because the new route still uses another stretch of it. It is correct but sounds
  odd; if it bothers you, cut after "a 3.5 metre low bridge on UER-II".
- In Kannada, Delhi road and place names are spoken in English letters (UER-II, Bawana).
  Film the Kannada scene in Bengaluru, where names have Kannada spellings.

---

## Shot list

Times are targets. "VO" is a voice-over you record afterwards in English (or Hindi with
English subtitles). Quoted lines in other languages are subtitled in English.

### 1. Hook (0:00 to 0:12) · impact

**Screen:** T2 driver page, full screen, map moving. Ramesh presses the mic.

**Ramesh (Hindi):** यहाँ साढ़े तीन मीटर का पुल है।
*Subtitle: "There's a three-and-a-half metre bridge here."*

**Saathi:** नीचा पुल, साढ़े तीन मीटर, बवाना के पास। सभी ड्राइवरों के लिए सेव करूँ?
*"Low bridge, three and a half metres, near Bawana. Save it for all drivers?"*

Freeze on the confirm card. **Title:** *Highway Saathi: what one driver sees, every truck knows.*

### 2. The problem (0:12 to 0:30) · impact

**Screen:** title cards over slow footage of the map (or free stock highway footage from
Pexels, credited).

**VO:** "India lost more than 1.7 lakh people on its roads in 2023, more than a third of
fatal crashes on national highways. Truck drivers work twelve hours a day. They can't read
a screen while driving, and car maps don't know that a truck is four metres tall. The
people who know where the low bridges are, are the drivers who just passed one."

**Caption (small):** Sources: MoRTH Road Accidents in India 2023; SaveLIFE Foundation 2020.

### 3. Meet the trucks (0:30 to 0:45) · creativity

**Screen:** `/fleet`, the map with T1, T2, T3 at Kundli. Zoom on the truck cards.

**VO:** "Three trucks leave Kundli for Manesar. Gurpreet's is 4.2 metres tall, Murugan's
3.6, Ramesh's 3.4. Each driver talks to Saathi in his own language. It knows his truck."

### 4. A truck-safe route from the start (0:45 to 1:00) · unique use of the agent

**Screen:** T1 driver page. Gurpreet: "start trip" (or "सफ़र शुरू करो").

**Saathi (Hindi):** सफ़र शुरू। आपका ट्रक चार दशमलव दो मीटर ऊँचा है और यू ई आर टू पर
पुल चार मीटर का है, इसलिए वो रास्ता छोड़ रहे हैं। के एम पी एक्सप्रेसवे से चलेंगे…
*"Trip started. Your truck is 4.2 metres tall and the bridge on UER-II is 4 metres, so
we're avoiding it. We'll take the KMP Expressway…"*

**Notice on screen:** the warning card and the route drawn as he speaks (Voqalize screen
actions).

### 5. Two more trucks set off (1:00 to 1:12)

**Screen:** split: T2 left, T3 right.

**Ramesh:** सफ़र शुरू करो। → **Saathi:** सफ़र शुरू। मानेसर इकहत्तर किलोमीटर है, यू ई आर
टू और द्वारका एक्सप्रेसवे से, लगभग बयासी मिनट।
*"Trip started. Manesar is 71 km, via UER-II and the Dwarka Expressway, about 82 minutes."*

Cut (or speed ramp) until Ramesh's marker is past Alipur, then:

**Murugan (Tamil):** பயணம் தொடங்கு। → **Saathi:** பயணம் தொடங்கியது. மானேசர் எழுபத்தி ஒன்று
கிலோமீட்டர்…
*"Trip started. Manesar is 71 km…"*

**Caption:** "Truck movement is simulated and sped up."

### 6. The report (1:12 to 1:40) · creativity, unique use of the agent

**Screen:** T2 full width, then the three windows side by side.

**Ramesh:** यहाँ साढ़े तीन मीटर का पुल है। → confirm card (as in shot 1).
**Ramesh:** हाँ।
**Saathi:** सेव हो गया। अब सभी ड्राइवर इसे देख सकते हैं। धन्यवाद। पीछे के एक ट्रक का रास्ता
बदला जाएगा।
*"Saved. Every driver can see it now. Thank you. One truck behind you will be rerouted."*

**Notice:** the pin appears on all three maps at once. Ramesh keeps his route: his truck
fits.

**VO (short):** "No typing. One sentence, read back, confirmed, saved once."

### 7. The warning nobody asked for (1:40 to 2:05) · unique use of the agent, impact

**Screen:** T3 (phone via scrcpy, or right window). Chime, red card.

**Saathi (Tamil, unprompted):** ஒரு டிரைவர் தெரிவித்தார், யு இ ஆர் டூ இல் மூன்றரை மீட்டர்
தாழ்வான பாலம். உங்கள் லாரி மூன்று புள்ளி ஆறு மீட்டர். …புது வழி, ஒன்பது நிமிடம் கூடுதல்.
*"A driver reported a 3.5 metre low bridge on UER-II. Your truck is 3.6 metres. New
route… nine minutes extra."*

**Notice:** the old route fades, the new one is drawn.

**Optional, Murugan:** ஏன்? *("Why?")* → Saathi repeats the reason.

**VO:** "Murugan never heard Ramesh. He doesn't speak Hindi. Saathi warned him in Tamil,
on its own, because his truck is ten centimetres too tall."

### 8. Bengaluru, in Kannada (2:05 to 2:25) · impact (second city, third language)

Only with real roads (pre-flight step 2). If you cannot film it, use the lane-drift shot
(8b) instead.

**Screen:** `/driver?truck=T4` (Manjunath, Peenya, 3.8 m).

**Manjunath (Kannada):** ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು। *("Start the trip.")* → Saathi answers in
Kannada with the route to Hosur.
**Manjunath:** ಮೈಸೂರಿಗೆ ಹೋಗು। *("Go to Mysuru.")* → the route is rebuilt from where the
truck is.

Write the subtitles from what Saathi actually says on your machine: these replies depend on
the downloaded roads and could not be produced in advance.

**8b. Lane drift (fallback):** on T2 the lane-assist panel (marked *simulated*) fires.
**Saathi:** ध्यान दीजिए, गाड़ी बाईं ओर जा रही है। लेन में रहिए।
*"Careful, the truck is drifting left. Stay in your lane."*
**Caption:** "Lane signal simulated."

### 9. The fleet desk (2:25 to 2:45) · unique use of the agent (one brain, two roles)

**Screen:** `/fleet`. The manager speaks.

**Manager:** "Which trucks had warnings?" → the dashboard filters.
**Saathi:** "3 trucks had warnings. Most: Murugan, 11, 5 of them lane drift."
**Manager:** डीज़ल कितना लगा? → **Saathi:** अनुमानित डीज़ल: … लीटर, लगभग … रुपये।
*"Estimated diesel: … litres, about … rupees."* (The numbers change with each run.)

**Caption:** "Last week's trips are simulated; diesel is an estimate."

### 10. Close (2:45 to 3:00)

**Screen:** the three maps with the pin, then the repo URL.

**VO:** "Highway Saathi. Built on Voqalize. Real roads from OpenStreetMap, real voice, four
languages, and a safety check that never guesses. Truck movement, lane signals and fleet
history are simulated for this demo."

**End card:** github.com/ramkirangaruda/voqalize · Hindi · Tamil · Kannada · English.

---

## 2:00 cut

Keep 1 (hook), 3 (shortened to 8 s), 5 (Murugan only), 6, 7, 9 (one question), 10. Drop 2
(put the two numbers on the title card of shot 1 instead), 4 and 8.

## Honesty checklist for the edit

- [ ] "Simulated" caption on truck movement, lane drift and fleet history.
- [ ] Say "demo network" if filmed without real roads.
- [ ] Say "text mode" if T3 is not on a live call.
- [ ] No cut that makes a reply look faster than it was (cut the waiting instead, visibly).
- [ ] Sources on screen for the two statistics.
- [ ] Credit any stock footage or music (free licences only: Pexels, YouTube Audio Library).
