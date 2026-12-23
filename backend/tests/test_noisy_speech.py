"""Free speech in a noisy cab: junk lines, misheard words, the safety gate, and the
language-model layer (with a stand-in model, so these run offline and free).

What these tests can show: the logic around the recogniser is right. What they
cannot show: how often the real recogniser mishears a real driver in a real truck.
That needs the field test in docs/noisy-cab.md.
"""

import asyncio

import httpx
import pytest

from app import llm, understand
from app.copilot import CoPilot, Intent
from app.hearing import is_echo, is_noise, repair
from app.store import Store


def drive(store: Store, seconds: float) -> None:
    for _ in range(int(seconds / 0.5)):
        store.tick(0.5)


# ─── junk the recogniser makes from noise ─────────────────────────────────


@pytest.mark.parametrize("line", ["", "   ", "uh", "hmm", "umm uh", "[noise]", "(music)", "<unk>", "a", "...", "अ", "ம்ம்"])
def test_noise_lines_are_dropped(line):
    assert is_noise(line)


@pytest.mark.parametrize("line", ["haan", "ha", "ok", "4", "no", "ಹೂಂ", "हाँ", "ஆமா", "start"])
def test_short_real_answers_are_kept(line):
    assert not is_noise(line)


def test_noise_gets_silence_not_sorry():
    c = CoPilot(Store(), "driver", "T2", "en")
    r = c.handle("[engine noise]")
    assert r.intent == "noise" and r.text == ""
    assert c.misses == 0  # the driver is not told "say that again" because of the engine


def test_own_voice_coming_back_is_ignored():
    c = CoPilot(Store(), "driver", "T2", "en")
    said = c.handle("how far").text  # "71 km to Manesar, about 82 minutes."
    assert is_echo(said, said, 2)
    assert c.handle(said).intent == "echo"
    # A driver repeating the example the agent suggested is not an echo.
    help_text = c.handle("help").text
    assert not is_echo("low bridge three and a half metres here", help_text, 2)
    # Long after the agent spoke, the same words are the driver's.
    assert not is_echo(said, said, 60)


# ─── misheard words ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "heard, fixed",
    [
        ("low brige here", "low bridge here"),
        ("for meter", "four meter"),
        ("height to point five meter", "height two point five meter"),
        ("4m bridge", "4 metre bridge"),
        ("polis checking", "police checking"),
        ("axident ahead", "accident ahead"),
        ("pot holes", "pothole"),
        ("re route please", "reroute please"),
        ("yahan pool hai char meter", "yahan bridge hai char meter"),
        ("weight limit 20t", "weight limit 20 tonnes"),
    ],
)
def test_repair_fixes_common_mishearings(heard, fixed):
    assert repair(heard) == fixed


@pytest.mark.parametrize("line", ["close the window", "pull over at the dhaba", "please start", "what is the weather"])
def test_repair_leaves_ordinary_words_alone(line):
    assert repair(line) == line


@pytest.mark.parametrize(
    "lang, line, intent",
    [
        ("en", "low brige here for meter", "report_confirm"),
        ("en", "there is a brige ahead 4m", "report_confirm"),
        ("en", "acident on the road", "report_confirm"),
        ("en", "pot holes everywhere here", "report_confirm"),
        ("en", "polis checking here", "report_confirm"),
        ("hi", "bhai yahan pool hai char meter ka", "report_confirm"),
        ("hi", "यहाँ पूल है साढ़े तीन मीटर", "report_confirm"),
    ],
)
def test_misheard_hazard_reports_are_read_back_not_saved(lang, line, intent):
    s = Store()
    c = CoPilot(s, "driver", "T2", lang)
    r = c.handle(line)
    assert r.intent == intent
    assert not [x for x in s.list_restrictions() if x.source == "driver"]  # nothing saved without a yes


def test_unsure_reading_asks_did_you_say():
    c = CoPilot(Store(), "driver", "T2", "en")
    r = c.handle("low brige here for meter")
    assert r.text.startswith("Did you say low bridge, 4 metres")
    sure = CoPilot(Store(), "driver", "T2", "en").handle("low bridge here, 4 metres")
    assert sure.text.startswith("Low bridge, 4 metres")


def test_misheard_reroute_is_asked_not_mistaken_for_start():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    r = c.handle("re route please")
    assert r.intent == "confirm_ask" and "another route" in r.text
    assert s.trucks["T2"].status == "idle"  # it did not start the trip on the word "route"
    assert any(a.__voqal_action__ == "ask_confirm" for a in r.actions)  # tap yes/no on screen
    assert c.handle("yes").intent in ("reroute", "reroute_same", "reroute_none", "start")


# ─── the safety gate ──────────────────────────────────────────────────────


def test_hindi_here_is_not_heard_as_yes():
    # "यहाँ" (here) contains "हा"; it must not save a waiting report.
    s = Store()
    c = CoPilot(s, "driver", "T2", "hi")
    assert c.handle("यहाँ पुलिस चेकिंग है").intent == "report_confirm"
    assert c.handle("यहाँ ट्रैफिक बहुत है").intent != "report_saved"
    assert not [x for x in s.list_restrictions() if x.source == "driver"]


def test_waiting_report_expires():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    now = [1000.0]
    c.clock = lambda: now[0]
    assert c.handle("police check here").intent == "report_confirm"
    now[0] += 200  # a stray "ok" from the radio minutes later must not save it
    assert c.handle("ok").intent != "report_saved"
    assert not [x for x in s.list_restrictions() if x.source == "driver"]


def test_did_you_mean_expires():
    c = CoPilot(Store(), "driver", "T2", "en")
    now = [0.0]
    c.clock = lambda: now[0]
    assert c.act(Intent("start_trip", {}, 0.5)).intent == "confirm_ask"
    now[0] += 120
    assert c.handle("yes").intent == "ack"


@pytest.mark.parametrize("conf, expect", [(0.9, "start"), (0.6, "confirm_ask"), (0.3, "confirm_ask")])
def test_trip_changes_need_confidence(conf, expect):
    c = CoPilot(Store(), "driver", "T2", "en")
    assert c.act(Intent("start_trip", {}, conf)).intent == expect


@pytest.mark.parametrize("conf, expect", [(0.9, "ahead"), (0.5, "ahead"), (0.3, "confirm_ask")])
def test_questions_are_answered_unless_very_unsure(conf, expect):
    c = CoPilot(Store(), "driver", "T2", "en")
    assert c.act(Intent("whats_ahead", {}, conf)).intent == expect


def test_unclear_yes_is_asked_again_never_guessed():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    c.handle("police check here")
    assert c.act(Intent("yes", {}, 0.4)).intent == "yes_no_ask"
    assert c.pending is not None
    assert c.act(Intent("yes", {}, 0.9)).intent == "report_saved"


def test_implausible_height_is_asked_for_again():
    c = CoPilot(Store(), "driver", "T2", "en")
    assert c.handle("low bridge here").intent == "report_ask_value"
    assert c.act(Intent("report_value", {"value": 40.0}, 0.9)).intent == "report_ask_value"  # 40 m is a mishearing
    assert c.act(Intent("report_value", {"value": 4.0}, 0.9)).intent == "report_confirm"


def test_destination_change_mid_trip_is_confirmed():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    c.handle("start the trip")
    drive(s, 5)
    before = s.trucks["T2"].dest.name
    r = c.act(Intent("set_destination", {"place": "Gurgaon", "phrase": "Gurgaon", "certain": True}, 0.7))
    assert r.intent == "confirm_ask" and "Change the destination" in r.text
    assert s.trucks["T2"].dest.name == before
    assert c.handle("no").intent == "confirm_no"
    assert s.trucks["T2"].dest.name == before


def test_one_stray_word_does_not_switch_language():
    c = CoPilot(Store(), "driver", "T2", "hi")
    assert c.handle("வணக்கம்").lang == "hi"  # one Tamil word heard in noise
    assert c.handle("aage kya hai").lang == "hi"
    assert c.handle("முன்னால் என்ன இருக்கு").lang == "ta"  # a Tamil sentence is real


# ─── the language-model layer, with a stand-in model ──────────────────────


@pytest.fixture
def fake_model(monkeypatch):
    """Make llm.call_tools return whatever the test queues, and count the calls."""
    queue: list = []
    calls: list = []

    async def call_tools(system, user, tools, budget_s=None):
        calls.append(user)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, "fake", 5

    monkeypatch.setattr(llm, "call_tools", call_tools)
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setenv("LLM_MODE", "assist")
    return queue, calls


def run(coro):
    return asyncio.run(coro)


def test_model_reads_free_speech_and_picks_the_tool(fake_model):
    queue, calls = fake_model
    s = Store()
    c = CoPilot(s, "driver", "T2", "hi")
    queue.append([("report_hazard", {"kind": "low_clearance", "value": 4, "confidence": 0.8, "heard": "low bridge, 4 m, here"})])
    r = run(understand.respond(c, "bhai woh neeche wala pool hai na chaar meter ka wahin pe", "hi"))
    assert r.via == "model" and r.intent == "report_confirm" and "चार मीटर" in r.text
    assert "Waiting for: nothing in particular" in calls[0]
    queue.append([("answer_yes_no", {"answer": "yes", "confidence": 0.9})])
    r = run(understand.respond(c, "haan bhai kar do save", "hi"))
    assert r.intent == "report_saved"
    assert "the height in metres" not in calls[1] and "yes or no to saving" in calls[1]


def test_model_two_requests_in_one_line(fake_model):
    queue, _ = fake_model
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    queue.append([("start_trip", {"confidence": 0.9}), ("how_far", {"confidence": 0.9})])
    r = run(understand.respond(c, "okay let's go and tell me how long it will take", "en"))
    assert r.intent == "start+how_far" and s.trucks["T2"].status == "driving"


def test_model_cannot_skip_the_gate(fake_model):
    queue, _ = fake_model
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    # Even a "sure" model gets a read-back before a hazard is shared with everyone.
    queue.append([("report_hazard", {"kind": "road_closed", "confidence": 1.0})])
    assert run(understand.respond(c, "the road over there is completely shut today", "en")).intent == "report_confirm"
    assert not [x for x in s.list_restrictions() if x.source == "driver"]


def test_model_nonsense_arguments_become_a_question(fake_model):
    queue, _ = fake_model
    c = CoPilot(Store(), "driver", "T2", "en")
    queue.append([("report_hazard", {"kind": "alien_landing", "confidence": 0.9})])
    assert run(understand.respond(c, "something weird on the road there", "en")).intent == "fallback"
    queue.append([("launch_rocket", {"confidence": 0.9})])
    assert run(understand.respond(c, "do the thing with the thing", "en")).intent == "fallback"


def test_model_best_guess_is_asked_about(fake_model):
    queue, _ = fake_model
    c = CoPilot(Store(), "driver", "T2", "en")
    queue.append([("not_understood", {"best_guess": "reroute", "confidence": 0.3})])
    r = run(understand.respond(c, "other ... rrr ... way ... kkk", "en"))
    assert r.intent == "confirm_ask" and "another route" in r.text


def test_model_ignores_radio(fake_model):
    queue, _ = fake_model
    c = CoPilot(Store(), "driver", "T2", "hi")
    queue.append([("ignore", {"confidence": 0.9})])
    r = run(understand.respond(c, "tum hi ho ab tum hi ho zindagi ab tum hi ho", "hi"))
    assert r.intent == "noise" and r.text == ""


def test_model_down_falls_back_to_rules(fake_model):
    queue, _ = fake_model
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    queue.append(llm.NoModel("gemini: 429"))
    r = run(understand.respond(c, "please start the trip now", "en"))
    assert r.via == "rules-fallback" and r.intent == "start"


def test_short_exact_lines_skip_the_model(fake_model):
    queue, calls = fake_model
    c = CoPilot(Store(), "driver", "T2", "en")
    r = run(understand.respond(c, "how far", "en"))
    assert r.intent == "how_far" and r.via == "rules" and not calls  # free quota saved


def test_unsure_model_does_not_override_a_clear_keyword_blindly(fake_model):
    queue, _ = fake_model
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    queue.append([("not_understood", {"confidence": 0.2})])
    r = run(understand.respond(c, "start the trip now please boss", "en"))
    assert r.intent == "confirm_ask"  # rules saw "start", the model was unsure: ask
    assert s.trucks["T2"].status == "idle"


def test_model_reply_is_cleaned(fake_model):
    queue, _ = fake_model
    c = CoPilot(Store(), "driver", "T2", "en")
    queue.append([("reply", {"text": "**Sure!** I'm doing fine, " + "x" * 400, "confidence": 0.9})])
    r = run(understand.respond(c, "are you a man or a machine my friend", "en"))
    assert r.intent == "llm" and "*" not in r.text and len(r.text) <= 240


def test_manager_free_speech(fake_model):
    queue, _ = fake_model
    c = CoPilot(Store(), "manager", lang="en")
    queue.append([("truck_detail", {"truck": "T3", "confidence": 0.85})])
    r = run(understand.respond(c, "what is murugan's lorry up to these days", "en"))
    assert r.intent == "truck"


# ─── the provider chain over HTTP (fake servers) ──────────────────────────


def _reply(tool, args):
    import json

    return {"choices": [{"message": {"tool_calls": [{"function": {"name": tool, "arguments": json.dumps(args)}}]}}]}


@pytest.fixture
def two_providers(monkeypatch):
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY", "CEREBRAS_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("GEMINI_RPM", "2")
    llm.reload()
    yield
    llm.PROVIDERS = []


def _transport(handler, monkeypatch):
    real = httpx.AsyncClient

    def make(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(llm.httpx, "AsyncClient", make)


def test_rate_limited_provider_rests_and_the_next_answers(two_providers, monkeypatch):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.host)
        if "googleapis" in req.url.host:
            return httpx.Response(429, headers={"retry-after": "30"})
        return httpx.Response(200, json=_reply("how_far", {"confidence": 0.9}))

    _transport(handler, monkeypatch)
    calls, name, _ = run(llm.call_tools("s", "u", []))
    assert calls == [("how_far", {"confidence": 0.9})] and name == "groq"
    gem = llm.PROVIDERS[0]
    assert gem.rest_until > 0 and gem.status()["resting_s"] >= 29
    run(llm.call_tools("s", "u", []))
    assert seen.count("generativelanguage.googleapis.com") == 1  # resting: not asked again


def test_own_quota_cap_stops_before_the_provider_refuses(two_providers, monkeypatch):
    hits = {"gemini": 0, "groq": 0}

    def handler(req):
        hits["gemini" if "googleapis" in req.url.host else "groq"] += 1
        return httpx.Response(200, json=_reply("help", {"confidence": 0.9}))

    _transport(handler, monkeypatch)
    for _ in range(4):
        run(llm.call_tools("s", "u", []))
    assert hits == {"gemini": 2, "groq": 2}  # GEMINI_RPM=2


def test_json_text_instead_of_tool_call_is_read(two_providers, monkeypatch):
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": '```json\n{"tool": "pause", "args": {"confidence": 0.8}}\n```'}}]})

    _transport(handler, monkeypatch)
    calls, _, _ = run(llm.call_tools("s", "u", []))
    assert calls == [("pause", {"confidence": 0.8})]


def test_all_down_raises_no_model(two_providers, monkeypatch):
    def handler(req):
        raise httpx.ConnectError("offline")

    _transport(handler, monkeypatch)
    with pytest.raises(llm.NoModel):
        run(llm.call_tools("s", "u", []))


def test_bad_key_rests_an_hour(two_providers, monkeypatch):
    def handler(req):
        return httpx.Response(401, text="API key not valid")

    _transport(handler, monkeypatch)
    with pytest.raises(llm.NoModel):
        run(llm.call_tools("s", "u", []))
    assert all(p.status()["resting_s"] > 3000 for p in llm.PROVIDERS)


def test_tool_schemas_are_valid_and_cover_every_intent():
    for role in ("driver", "manager"):
        names = [t["function"]["name"] for t in understand.tools_for(role)]
        assert len(names) == len(set(names))
        for t in understand.tools_for(role):
            p = t["function"]["parameters"]
            assert p["type"] == "object" and "confidence" in p["properties"] and set(p["required"]) <= set(p["properties"])
