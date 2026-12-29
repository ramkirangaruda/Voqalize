"""Understanding a driver who can say anything, in a noisy cab, in any mix of languages.

Each turn goes through four steps:

1. **Drop what nobody said** (``CoPilot.prepare``): noise turned into text, and the
   agent's own voice coming back through the microphone.
2. **Two readings at once.** A free language model (``llm.py``) reads the line with
   the conversation so far and chooses which of the co-pilot's tools to call, with
   arguments and how sure it is. In parallel the keyword rules (``CoPilot.classify``)
   make their own reading. The model is what lets a driver say things nobody wrote a
   rule for ("bhai woh neeche wala pool hai na, chaar meter ka, wahin pe"); the rules
   are the floor when the model is slow, out of free quota or offline.
3. **Merge.** The model's choice wins. When the two agree, the turn is more certain;
   when the model is unsure and the rules saw a clear keyword, the rules' reading is
   used but treated as unsure.
4. **Act through one gate** (``CoPilot.act``): unsure readings are asked about ("Should
   I start the trip?"), and anything every driver will see (a new hazard, "it's gone")
   is read back and needs a yes, every time.

So the model makes the agent agentic (it picks the tools and their arguments from free
speech) without being able to do anything the co-pilot would not do from a button.
"""

from __future__ import annotations

import asyncio
import os
import time

from loguru import logger

from . import llm, music
from .copilot import SENSOR, CoPilot, Intent, Reply
from .geo import TRUCKS
from .lang import LANG_NAME, SUPPORTED

KINDS = ["low_clearance", "weight_limit", "no_entry", "road_closed", "police_check", "accident", "pothole", "construction", "waterlogging"]
SMALL_KINDS = ["hear", "thanks", "bye", "who", "howru", "greet", "tired", "whereami", "offtopic", "ack"]
LANG_WORDS = {"en": "English", "hi": "Hindi in Devanagari script", "ta": "Tamil in Tamil script", "kn": "Kannada in Kannada script"}

# Tools the model may call without arguments when it is unsure ("best guess").
NO_ARG_TOOLS = {"start_trip", "whats_ahead", "how_far", "reroute", "pause", "resume", "reported_hazards", "help",
                "summary", "warnings", "fuel", "distance", "driver_reports", "where_trucks", "show_all", "food_stops"}

_COMMON = {
    "confidence": {"type": "number", "description": "0 to 1: how sure you are the speaker meant exactly this."},
    "heard": {"type": "string", "description": "What you think the speaker said, in plain English, a few words."},
}


def _tool(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {**(props or {}), **_COMMON}, "required": [*(required or []), "confidence"]},
        },
    }


def _kind_prop(desc: str) -> dict:
    return {"kind": {"type": "string", "enum": KINDS, "description": desc}}


SHARED_TOOLS = [
    _tool("switch_language", "The speaker asks to talk in another language.", {"lang": {"type": "string", "enum": list(SUPPORTED)}}, ["lang"]),
    _tool("small_talk", "Greeting, thanks, bye, 'can you hear me', 'who are you', 'how are you', 'I'm sleepy/tired', 'where am I', "
          "or something the app can't do (weather, news, cricket: kind=offtopic), or a plain ok (kind=ack). Music has its own tools.",
          {"kind": {"type": "string", "enum": SMALL_KINDS}}, ["kind"]),
    _tool("reply", "Anything else said to the co-pilot that no other tool covers: answer in at most two short sentences, "
          "in the reply language. Never state road facts, distances or fleet numbers, never say the app did something.",
          {"text": {"type": "string"}}, ["text"]),
    _tool("not_understood", "The words are too broken to act on. Give your best guess if you have one; the co-pilot will ask.",
          {"best_guess": {"type": "string", "enum": sorted(NO_ARG_TOOLS)}}),
    _tool("ignore", "Not said to the co-pilot at all: radio, a song, a phone call, talk with someone else in the cab, noise."),
]

_MUSIC_PROPS = {
    "language": {"type": "array", "items": {"type": "string", "enum": list(music.MUSIC_LANGS)}, "description": "language of the songs, if said (bho = Bhojpuri)"},
    "kind": {"type": "array", "items": {"type": "string", "enum": list(music.GENRES)}, "description": "devotional = bhajan/kirtan/bhakti; dance = kuthu/bhangra/party"},
    "era": {"type": "array", "items": {"type": "string", "enum": list(music.ERAS)}, "description": "retro = old/purane/evergreen"},
    "mood": {"type": "array", "items": {"type": "string", "enum": list(music.MOODS)}},
    "singer": {"type": "array", "items": {"type": "string"}, "description": "singer or composer names, as said, in Latin letters"},
}

DRIVER_TOOLS = [
    _tool("start_trip", "Start driving the planned trip (or plan one to the set destination)."),
    _tool("whats_ahead", "What hazards or restrictions are ahead on the route; can name one kind.", _kind_prop("only if asked about one kind")),
    _tool("how_far", "Distance or time left to the destination."),
    _tool("reroute", "Find a different route."),
    _tool("pause", "Pause the trip (a stop, a break)."),
    _tool("resume", "Continue a paused trip."),
    _tool("set_destination", "Go to a place, or change the destination.",
          {"place": {"type": "string", "description": "The place as said, in Latin letters if you can (e.g. Hosur, Peenya, Manesar)."}}, ["place"]),
    _tool("report_hazard", "The driver is telling you about a hazard here (not asking): low bridge/underpass/height, weight limit, "
          "no entry, road closed, police check, accident, potholes, construction, water on the road.",
          {**_kind_prop("the hazard"), "value": {"type": ["number", "null"], "description": "Height in metres or weight limit in tonnes, ONLY if the driver said a number."}},
          ["kind"]),
    _tool("answer_yes_no", "The speaker answers the question the co-pilot just asked.", {"answer": {"type": "string", "enum": ["yes", "no"]}}, ["answer"]),
    _tool("give_value", "The number the co-pilot just asked for (height in metres or tonnes).", {"value": {"type": "number"}}, ["value"]),
    _tool("hazard_still_there", "After a 'still there or gone?' question: the hazard is still there."),
    _tool("hazard_gone", "After a 'still there or gone?' question: the hazard is gone."),
    _tool("reported_hazards", "What other drivers have reported (on the route or nearby); can name one kind.", _kind_prop("only if asked about one kind")),
    _tool("help", "What can I say / what can you do."),
    _tool("why", "Why did you warn me / why this route."),
    _tool("play_music", "The driver wants music played now ('gaane lagao', 'Ilaiyaraaja paattu podu', 'something lively'). "
          "Fill only what was said.", {**_MUSIC_PROPS, "sleepy": {"type": "boolean", "description": "the driver said they are sleepy or tired"}}),
    _tool("music_preference", "The driver tells you what music they like or don't like, without asking to play it now "
          "('I like old Tamil songs', 'bhajan pasand nahi').",
          {**_MUSIC_PROPS, "dislike_language": {"type": "array", "items": {"type": "string", "enum": list(music.MUSIC_LANGS)}},
           "dislike_kind": {"type": "array", "items": {"type": "string", "enum": list(music.GENRES)}},
           "app": {"type": "string", "enum": list(music.PROVIDERS), "description": "the music app they use, if said"}}),
    _tool("music_control", "About the music playing now: pause it, play it again, next song, something different, "
          "the driver likes it, or doesn't like it.",
          {"op": {"type": "string", "enum": ["pause", "resume", "next_song", "other", "like", "dislike"]}}, ["op"]),
]

# Food stops along the route (app/food.py, app/foodtalk.py).
FOOD_TOOLS = [
    _tool("food_stops", "Where to eat on the way: a good cheap dhaba, a lunch, dinner, breakfast or tea stop, 'bhookh lagi hai'.",
          {"meal": {"type": "string", "enum": ["breakfast", "lunch", "dinner", "break", "any"]},
           "diet": {"type": "string", "enum": ["veg", "nonveg", "any"], "description": "only if this question asks for veg or non-veg"}}),
    _tool("rate_food", "The driver says how a place to eat was (the one just stopped at, or the one here): stars, meal price, parking.",
          {"stars": {"type": ["integer", "null"], "description": "1-5, ONLY if said or clearly meant (accha = 4, bahut badhiya = 5, theek = 3, bekar = 2)"},
           "price_inr": {"type": ["integer", "null"], "description": "meal or thali price in rupees, ONLY if said"},
           "parking": {"type": ["boolean", "null"], "description": "true if trucks can park there, false if not, null if not said"},
           "veg_only": {"type": ["boolean", "null"]}}),
    _tool("skip_food_rating", "After 'how was the food?': the driver doesn't want to rate now, or didn't eat there."),
    _tool("add_food_place", "The driver is telling you about a good place to eat right here (not asking).",
          {"name": {"type": "string", "description": "the place's name if said, in Latin letters"},
           "stars": {"type": ["integer", "null"]}, "price_inr": {"type": ["integer", "null"]}}),
    _tool("food_preference", "The driver says what they eat: vegetarian, non-veg, or anything.",
          {"diet": {"type": "string", "enum": ["veg", "nonveg", "any"]}}, ["diet"]),
]

MANAGER_TOOLS = [
    _tool("summary", "Today's or this week's fleet summary."),
    _tool("warnings", "Which trucks had warnings or violations."),
    _tool("fuel", "Diesel used or fuel cost."),
    _tool("distance", "Kilometres driven."),
    _tool("driver_reports", "Hazards drivers have reported."),
    _tool("where_trucks", "Where the trucks are now."),
    _tool("truck_detail", "One truck or driver.", {"truck": {"type": "string", "enum": list(TRUCKS)}}, ["truck"]),
    _tool("show_all", "Show all trucks again (clear a filter)."),
]

SYSTEM = """You are the ears of Saathi, a voice co-pilot for Indian truck drivers (and a fleet desk assistant for managers).
You get one line from a speech recogniser in a moving truck: engine, horn, wind, radio and other people are in the audio.
The line can be misheard, cut short, mixed Hindi/Kannada/Tamil/English, in any script or romanised.
Work out what the speaker most likely meant and call the co-pilot's tool for it.

- Call ONE tool. Call two only when the speaker clearly asked for two things; put them in the order asked.
- confidence is honest: clear request 0.85+; reasonable reading of misheard words 0.5-0.8; a guess below 0.5.
  When you cannot tell, call not_understood with your best guess. The co-pilot asks before acting on anything unsure.
- Expect recogniser mistakes: sound-alikes (pool/pull/pal = pul = bridge; for = four and to = two before metre/ton;
  tan/tun = ton; mitar/meetar = metre; sadhe = and a half), words split or joined, the wrong script, a stray word of
  another language. Read through them.
- Never invent a number. A height or weight must be one the speaker said; otherwise leave value null and the co-pilot asks.
- If the co-pilot just asked a question (see "Waiting for"), a short line is usually the answer:
  haan, ha ji, theek hai, kar do, save karo, ಹೌದು, ಸರಿ, ஆமா, சரி, ok = yes; nahi, mat karo, rehne do, ಬೇಡ, ಇಲ್ಲ, வேண்டாம், இல்லை, cancel = no.
  Asking for a height or tonnes: a number is give_value. A yes/no you cannot tell apart is not_understood.
- A hazard the driver is telling you about is report_hazard; a question about hazards is whats_ahead or reported_hazards.
- Background speech not meant for the co-pilot (radio, song, phone call, talking to a helper) is ignore.
- The reply tool writes words the driver hears: {lang}, at most two short sentences, numbers as words in Hindi, Tamil
  and Kannada, no lists, no emojis, no road facts, never claim the app did something."""


# With the street-photo sign check (app/signs.py) in the build, the manager can ask about it.
SIGN_TOOLS = [_tool("unverified_signs", "Unverified traffic signs seen in street photos on the trucks' routes.")] if hasattr(CoPilot, "_signs_summary") else []
MANAGER_FOOD_TOOLS = [_tool("food_stops_fleet", "Where the drivers stopped to eat, and the next meal stops on their routes.")]


def tools_for(role: str) -> list[dict]:
    return (MANAGER_TOOLS + SIGN_TOOLS + MANAGER_FOOD_TOOLS if role == "manager" else DRIVER_TOOLS + FOOD_TOOLS) + SHARED_TOOLS


def context(cp: CoPilot, text: str, heard_lang: str) -> str:
    """The turn as the model sees it: who is speaking, the trip, what the co-pilot is
    waiting for, the last few lines, and the words heard."""
    lines = [f"Role: {cp.role}. Reply language: {LANG_WORDS.get(cp.lang, 'English')}."]
    if cp.role == "driver":
        t = TRUCKS[cp.truck_id]
        lt = cp.store.trucks[cp.truck_id]
        trip = f"Trip: {lt.status}"
        if lt.dest is not None:
            trip += f", destination {lt.dest.name}"
        if lt.route is not None and lt.route.km:
            trip += f", {max(0.0, lt.route.km - lt.km):.0f} km left"
        lines.append(f"Truck: {t.height_m} m tall, {t.gvw_t} t. {trip}.")
    lines.append(f"Waiting for: {waiting_for(cp)}.")
    if cp.role == "driver" and cp._music_active():
        st = music.BY_ID.get(cp.music_now["station"])
        lines.append(f"Music the co-pilot started a little while ago: {st.title['en'] if st else cp.music_now['station']}.")
    recent = list(cp.history)[-4:]
    if recent:
        lines.append("Recent lines:")
        lines += [f"  {who}: {said[:160]}" for who, said in recent]
    lang = (heard_lang or "").split("-")[0] or "unknown"
    lines.append(f'Heard now (recogniser says language: {lang}): "{text[:300]}"')
    return "\n".join(lines)


def waiting_for(cp: CoPilot) -> str:
    cp._expire()
    if cp.awaiting:
        return f'yes or no to "{cp.last_bot}"'
    if cp.pending:
        kind = cp.pending["kind"]
        if cp.pending.get("value") is None and kind in ("low_clearance", "weight_limit"):
            return "the height in metres" if kind == "low_clearance" else "the weight limit in tonnes"
        return f"yes or no to saving a {kind.replace('_', ' ')} report"
    food = cp.foodtalk.waiting_for() if getattr(cp, "foodtalk", None) else None
    if food:
        return food
    if getattr(cp, "_sign_question_open", None) and cp._sign_question_open():
        q = cp.last_sign
        if q.get("await_value"):
            return f"the number on the {q['kind'].replace('_', ' ')} sign (or don't know)"
        return f"whether the {q['kind'].replace('_', ' ')} sign seen in a street photo is really there (yes, with its number if said, or no sign)"
    if cp.last_approach:
        return 'whether the hazard just passed is "still there" or "gone" (or anything else)'
    return "nothing in particular"


def to_intents(cp: CoPilot, calls: list[tuple[str, dict]], text: str = "") -> list[Intent]:
    """The model's tool calls as intents, with every argument checked. Anything that
    does not check out becomes "not understood", so the co-pilot asks instead of acting."""
    out: list[Intent] = []
    allowed = {t["function"]["name"] for t in tools_for(cp.role)}
    for name, args in calls[:2]:
        try:
            conf = max(0.0, min(1.0, float(args.get("confidence", 0.6))))
        except (TypeError, ValueError):
            conf = 0.6
        heard = str(args.get("heard", ""))[:200]
        it = _one(cp, name, args, conf, allowed)
        it.source, it.heard = "model", heard
        if "text" in it.args and not it.args["text"]:
            it.args["text"] = text  # the driver's own words go with a report (they are searchable later)
        if (it.name in ("yes", "no", "report_value") and not cp.pending and not cp.awaiting
                and getattr(cp, "_sign_question_open", None) and cp._sign_question_open()):
            # The open question is the street-photo sign one: hand the answer to its own code.
            said = {"yes": "yes", "no": "no sign"}.get(it.name) or f"yes {it.args.get('value')}"
            it = Intent("sign_answer", {"text": said}, it.confidence, "model", heard)
        if (it.name == "report_value" and not cp.pending and getattr(cp, "foodtalk", None) and cp.foodtalk.question_open()):
            # The open question is "how was the food?": a small number is stars, a big one the price.
            v = it.args.get("value") or 0
            it = Intent("food_rate", {"stars": int(v) if 1 <= v <= 5 else None, "price": int(v) if v > 5 else None,
                                      "parking": None, "veg_only": None, "text": text}, it.confidence, "model", heard)
        out.append(it)
    return out or [Intent("unknown", {}, 0.0, "model")]


def _one(cp: CoPilot, name: str, a: dict, conf: float, allowed: set[str]) -> Intent:
    if name not in allowed:
        return Intent("unknown", {}, 0.0)
    if name == "ignore":
        return Intent("noise", {}, conf)
    if name == "not_understood":
        g = a.get("best_guess")
        guess = Intent(g, {}, 0.5, "model") if g in NO_ARG_TOOLS and g in allowed else None
        return Intent("clarify", {"guess": guess} if guess else {}, conf)
    if name == "answer_yes_no":
        ans = a.get("answer")
        return Intent(ans, {}, conf) if ans in ("yes", "no") else Intent("clarify", {}, 0.0)
    if name == "give_value":
        try:
            return Intent("report_value", {"value": float(a.get("value"))}, conf)
        except (TypeError, ValueError):
            return Intent("clarify", {}, 0.0)
    if name == "small_talk":
        k = a.get("kind")
        return Intent("smalltalk", {"kind": k}, conf) if k in SMALL_KINDS else Intent("clarify", {}, 0.0)
    if name == "reply":
        text = " ".join(str(a.get("text", "")).replace("*", "").replace("#", "").split())[:240]
        return Intent("say", {"text": text}, conf) if text else Intent("clarify", {}, 0.0)
    if name == "switch_language":
        return Intent("switch_language", {"lang": a.get("lang")}, conf) if a.get("lang") in LANG_NAME else Intent("clarify", {}, 0.0)
    if name == "report_hazard":
        kind = a.get("kind")
        if kind not in KINDS:
            return Intent("clarify", {}, 0.0)
        value = a.get("value")
        try:
            value = None if value is None else float(value)
        except (TypeError, ValueError):
            value = None
        return Intent("report_hazard", {"kind": kind, "value": value, "text": ""}, conf)
    if name in ("whats_ahead", "reported_hazards"):
        kind = a.get("kind") if a.get("kind") in KINDS else None
        return Intent(name, {"kind": kind, "text": ""}, conf)
    if name == "set_destination":
        place = str(a.get("place", "")).strip()
        # Mid-trip, only a very sure reading changes the destination without a "Change it to ...?"
        return Intent("set_destination", {"place": place, "phrase": place, "certain": conf >= 0.9}, conf) if place else Intent("clarify", {}, 0.0)
    if name in ("play_music", "music_preference"):
        said = music_args(a)
        return Intent("play_music" if name == "play_music" else "music_pref", said, conf)
    if name == "music_control":
        op = a.get("op")
        return Intent("music_control", {"op": op}, conf) if op in ("pause", "resume", "next_song", "other", "like", "dislike") else Intent("clarify", {}, 0.0)
    if name == "unverified_signs":
        return Intent("signs_summary", {}, conf)
    if name == "food_stops_fleet":
        return Intent("food_summary", {}, conf)
    if name == "food_stops":
        meal = a.get("meal") if a.get("meal") in ("breakfast", "lunch", "dinner", "break") else None
        return Intent("food_stops", {"meal": meal, "diet": a.get("diet") if a.get("diet") in ("veg", "nonveg") else None}, conf)
    if name == "skip_food_rating":
        return Intent("food_rate_skip", {}, conf)
    if name == "food_preference":
        return Intent("food_pref", {"diet": a.get("diet")}, conf) if a.get("diet") in ("veg", "nonveg", "any") else Intent("clarify", {}, 0.0)
    if name in ("rate_food", "add_food_place"):
        stars = a.get("stars")
        stars = int(stars) if isinstance(stars, (int, float)) and 1 <= stars <= 5 else None
        price = a.get("price_inr")
        price = int(price) if isinstance(price, (int, float)) and 10 <= price <= 1500 else None
        parking = a.get("parking") if isinstance(a.get("parking"), bool) else None
        veg = True if a.get("veg_only") is True else None
        args = {"stars": stars, "price": price, "parking": parking, "veg_only": veg, "text": ""}
        if name == "add_food_place":
            return Intent("food_add", {**args, "name": str(a.get("name") or "").strip()[:60]}, conf)
        return Intent("food_rate", args, conf)
    if name == "truck_detail":
        return Intent("truck_detail", {"truck": a.get("truck")}, conf) if a.get("truck") in TRUCKS else Intent("clarify", {}, 0.0)
    return Intent(name, {}, conf)


def music_args(a: dict) -> dict:
    """The model's music arguments in the shape ``music.parse`` gives, every value checked.
    A singer we know by another spelling ("Ilayaraja") is matched to our station."""

    def listed(key: str, allowed) -> list[str]:
        v = a.get(key) or []
        v = [v] if isinstance(v, str) else v
        return [x for x in v if x in allowed][:6] if isinstance(v, list) else []

    singers: list[str] = []
    for name in (a.get("singer") or [])[:4] if isinstance(a.get("singer"), list) else []:
        name = " ".join(str(name).split())[:40]
        known = music.parse(name)["artists"]
        singers += known or ([name] if name else [])
    return {
        "langs": listed("language", music.MUSIC_LANGS), "genres": listed("kind", music.GENRES), "eras": listed("era", music.ERAS),
        "moods": listed("mood", music.MOODS), "artists": list(dict.fromkeys(singers)),
        "avoid_langs": listed("dislike_language", music.MUSIC_LANGS), "avoid_genres": listed("dislike_kind", music.GENRES),
        "provider": a.get("app") if a.get("app") in music.PROVIDERS else "",
        "negative": bool(a.get("dislike_language") or a.get("dislike_kind")), "tired": bool(a.get("sleepy")),
    }


def merge(rules: Intent, model: list[Intent]) -> list[Intent]:
    """The model's reading wins; agreement makes it surer; a clear keyword the model
    could not place is kept, but as an unsure reading (so risky steps are asked about)."""
    first = model[0]
    if rules.name != "unknown" and first.name == rules.name:
        first.confidence = max(first.confidence, rules.confidence)
        # Keep what the rules already resolved (a place found in the gazetteer, the driver's words).
        for k, v in rules.args.items():
            if v is not None and (first.args.get(k) in (None, "") or k == "place"):
                first.args[k] = v
        return model
    if first.name in ("clarify", "unknown") and rules.name != "unknown" and rules.confidence >= 0.85:
        rules.confidence = min(rules.confidence, 0.6)
        rules.source = "rules-over-unsure-model"
        return [rules]
    return model


def should_ask_model(cp: CoPilot, text: str, rules: Intent) -> bool:
    mode = os.environ.get("LLM_MODE", "assist").strip()
    if not llm.enabled() or mode == "off":
        return False
    if mode == "always":
        return True
    # A short, exact command or answer ("start trip", "haan", "how far") needs no model:
    # it is answered at once and saves the free quota for the lines that need it.
    return not (rules.source == "rules" and rules.confidence >= 0.85 and len(text.split()) <= 3)


def _said(text: str) -> str:
    """What a log line shows of a driver's words: only how many, unless LOG_SPEECH=1. The hosting
    service keeps the logs, and drivers were not asked about that."""
    return repr(text[:80]) if os.environ.get("LOG_SPEECH") == "1" else f"({len(text.split())} words)"


async def respond(cp: CoPilot, text: str, heard_lang: str = "") -> Reply:
    """One turn: understand the line (model and rules), then act through the co-pilot's gate."""
    text = (text or "").strip()
    if text.lower().startswith(SENSOR):
        return await asyncio.to_thread(cp.handle, text, heard_lang)
    t0 = time.monotonic()
    junk = cp.prepare(text, heard_lang)
    if junk is not None:
        logger.info("turn: dropped {} {}", junk.intent, _said(text))
        return junk
    via, provider, ms, why = "rules", "", 0, ""
    ask = None
    short = len(text.split()) <= 3
    if llm.enabled() and not short:
        # A sentence: ask the model straight away, and let the rules read it meanwhile.
        ask = asyncio.create_task(_ask(cp, text, heard_lang))
    rules = await asyncio.to_thread(cp.classify, text)
    if ask is None and llm.enabled() and should_ask_model(cp, text, rules):
        ask = asyncio.create_task(_ask(cp, text, heard_lang))
    intents = [rules]
    if ask is not None:
        try:
            calls, provider, ms = await ask
            intents, via = merge(rules, to_intents(cp, calls, text)), "model"
        except llm.NoModel as e:
            via, why = "rules-fallback", str(e)
    reply = await asyncio.to_thread(cp.finish, text, intents)
    reply.via = via
    logger.info(
        "turn: {} -> {} via {}{} ({} ms{}){}", _said(text), [i.as_dict()["name"] for i in intents], via,
        f"/{provider}" if provider else "", int((time.monotonic() - t0) * 1000), f", model {ms} ms" if ms else "",
        f" [{why}]" if why else "",
    )
    return reply


async def _ask(cp: CoPilot, text: str, heard_lang: str):
    system = SYSTEM.replace("{lang}", LANG_WORDS.get(cp.lang, "English"))
    return await llm.call_tools(system, context(cp, text, heard_lang), tools_for(cp.role))
