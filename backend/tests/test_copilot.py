"""The co-pilot in text: routing, reports, rerouting and languages, with no voice."""

from app.copilot import CoPilot
from app.lang import detect, num, parse_number
from app.store import Store


def drive(store: Store, seconds: float) -> None:
    for _ in range(int(seconds / 0.5)):
        store.tick(0.5)


def test_tall_truck_avoids_low_underpass_from_the_start():
    s = Store()
    r = CoPilot(s, "driver", "T1", "en").handle("start the trip")
    assert r.intent == "start"
    assert "KMP Expressway" in s.trucks["T1"].route.roads
    assert "underpass" in r.text and "4.2" in r.text


def test_short_truck_takes_uer_ii():
    s = Store()
    CoPilot(s, "driver", "T2", "hi").handle("chalo shuru karo")
    assert "UER-II" in s.trucks["T2"].route.roads


def test_hindi_report_saves_once_and_reroutes_taller_truck_behind():
    s = Store()
    t2 = CoPilot(s, "driver", "T2", "hi")
    t3 = CoPilot(s, "driver", "T3", "ta")
    t2.handle("सफ़र शुरू करो")
    drive(s, 50)
    t3.handle("பயணம் தொடங்கு")
    drive(s, 15)
    r = t2.handle("यहाँ पुल पर साढ़े तीन मीटर ऊंचाई है")
    assert r.intent == "report_confirm" and r.lang == "hi"
    assert "साढ़े तीन" in r.text
    saved = t2.handle("हाँ")
    assert saved.intent == "report_saved"
    assert len([x for x in s.list_restrictions() if x.source == "driver"]) == 1
    # A 3.6 m truck behind cannot pass a 3.5 m bridge; the 3.4 m reporter can.
    assert s.blocking_ahead("T3") and not s.blocking_ahead("T2")
    drive(s, 1)
    alert = next(a for a in s.trucks["T3"].alerts if a.type == "blocked")
    reply = t3.handle(f"[sensor] alert {alert.seq}")
    assert reply.intent == "reroute" and reply.lang == "ta"
    assert not s.blocking_ahead("T3")


def test_report_is_idempotent_by_client_ref():
    s = Store()
    a, created1 = s.add_restriction("police_check", None, 28.8, 77.13, "x", "T2", "ref-1")
    b, created2 = s.add_restriction("police_check", None, 28.8, 77.13, "x", "T2", "ref-1")
    assert a.id == b.id and created1 and not created2


def test_report_asks_for_height_when_missing_and_cancel_works():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    assert c.handle("low bridge here").intent == "report_ask_value"
    assert c.handle("three point eight").intent == "report_confirm"
    assert c.handle("no").intent == "report_cancel"
    assert not [x for x in s.list_restrictions() if x.source == "driver"]


def test_lane_drift_sensor_warns_in_tamil():
    s = Store()
    r = CoPilot(s, "driver", "T3", "ta").handle("[sensor] lane_drift left")
    assert r.intent == "lane_drift" and "இடது" in r.text


def test_language_switch_and_detection():
    s = Store()
    c = CoPilot(s, "driver", "T2", "hi")
    assert c.handle("speak in English").lang == "en"
    assert c.handle("தமிழில் பேசு").lang == "ta"
    assert detect("aage kya hai") == "hi"
    assert detect("what is ahead") == "en"


def test_manager_queries():
    s = Store()
    m = CoPilot(s, "manager", lang="en")
    assert m.handle("give me the summary").intent == "summary"
    assert m.handle("which trucks had warnings").intent == "warnings"
    assert m.handle("diesel cost").intent == "fuel"
    assert m.handle("how is Ramesh doing").intent == "truck"
    assert m.handle("सारांश बताओ").lang == "hi"


def test_numbers():
    assert parse_number("साढ़े तीन मीटर") == 3.5
    assert parse_number("மூன்றரை மீட்டர்") == 3.5
    assert parse_number("weight limit 20 ton") == 20
    assert num(3.5, "hi") == "साढ़े तीन"
    assert num(47, "ta") == "நாற்பத்தி ஏழு"


def test_small_talk_in_three_languages():
    s = Store()
    c = CoPilot(s, "driver", "T2", "hi")
    assert c.handle("सुनाई दे रहा है क्या").intent == "hear"
    assert c.handle("आप मुझलो हेलो").intent == "greet"
    assert c.handle("क्या आप मुझे सुन सकते हो").intent == "hear"
    assert c.handle("हेलो").intent == "greet"
    t = CoPilot(s, "driver", "T3", "ta")
    assert t.handle("வணக்கம்").intent == "greet"
    assert t.handle("கேக்குதா").intent == "hear"
    assert t.handle("நன்றி").intent == "thanks"
    e = CoPilot(s, "driver", "T2", "en")
    assert e.handle("can you hear me").intent == "hear"
    assert e.handle("thank you").intent == "thanks"
    assert e.handle("how are you").intent == "howru"
    assert e.handle("tell me a joke").intent == "offtopic"
    assert e.handle("where am i").intent == "whereami"


def test_greeting_does_not_swallow_a_command():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    assert c.handle("hello start the trip").intent == "start"


def test_fallback_gets_more_helpful_and_resets():
    s = Store()
    c = CoPilot(s, "driver", "T2", "en")
    a = c.handle("blorp zzz").text
    b = c.handle("blorp zzz").text
    assert a != b and "start the trip" in b
    c.handle("how far")
    assert c.misses == 0


def test_screenshot_phrases_and_close_variants():
    s = Store()
    for lang, truck in (("hi", "T2"), ("ta", "T3")):
        c = CoPilot(s, "driver", truck, lang)
        for t in ["नमस्ते", "नमस्कार", "नमस्ते जी", "प्रणाम"]:
            assert c.handle(t).intent == "greet", t
        for t in [
            "आपको समझ आ रहा है कि नहीं",
            "आप समझ रहे हैं",
            "आप समझ रहे हो",
            "सुन रहे हो",
            "सुन रहे हैं आप",
            "आप मुझे सुन सकते हैं",
            "क्या आपको समझ में आ रहा है",
            "आवाज़ आ रही है",
        ]:
            assert c.handle(t).intent == "hear", t
    t = CoPilot(s, "driver", "T3", "ta")
    assert t.handle("புரியுதா").intent == "hear"
    e = CoPilot(s, "driver", "T2", "en")
    assert e.handle("do you understand me").intent == "hear"
    assert e.handle("samajh aa raha hai").intent == "hear"


def test_duplicate_reports_merge_into_confirmations():
    s = Store()
    a, created = s.add_restriction("low_clearance", 3.5, 28.80, 77.13, "n", "T2", "r1", text="low bridge 3.5")
    b, created2 = s.add_restriction("low_clearance", 3.5, 28.801, 77.131, "n", "T3", "r2", text="यहाँ 3.5 मीटर का पुल")
    assert created and not created2 and a.id == b.id and a.confirms == 2
    assert "3.5" in a.text and "|" in a.text
    # A different limit nearby is its own report.
    c, created3 = s.add_restriction("low_clearance", 4.5, 28.80, 77.13, "n", "T1", "r3")
    assert created3 and c.id != a.id


def test_votes_remove_a_hazard_when_more_drivers_say_it_is_gone():
    s = Store()
    r, _ = s.add_restriction("police_check", None, 28.80, 77.13, "n", "T2", "x")
    assert r.active
    s.vote(r.id, "T1", False)
    assert r.active  # one confirm (the reporter) vs one "gone": a tie keeps it
    s.vote(r.id, "T3", False)
    assert not r.active
    assert r.id not in [x["id"] for x in s.snapshot()["restrictions"]]


def test_retrieval_ranks_route_kind_and_confirmations():
    from app.retrieval import retrieve

    s = Store()
    s.start_trip("T2")
    r, _ = s.add_restriction("pothole", None, 28.84, 77.126, "n", "T3", "p1", text="big potholes near the toll")
    s.add_restriction("pothole", None, 28.841, 77.126, "n", "T1", "p2")
    hits = retrieve(s, "T2", "any potholes on the route")
    assert hits[0].r.id == r.id and hits[0].r.confirms == 2
    only = retrieve(s, "T2", kind="police_check")
    assert [h.r.kind for h in only] == ["police_check"]
    s.vote(r.id, "T1", False)
    s.vote(r.id, "T3", False)
    s.vote(r.id, "T2", False)
    assert all(h.r.id != r.id for h in retrieve(s, "T2", "potholes"))


def test_agent_answers_what_has_been_reported_on_my_route():
    s = Store()
    s.add_restriction("pothole", None, 28.84, 77.126, "n", "T3", "p1", text="potholes")
    s.add_restriction("pothole", None, 28.841, 77.126, "n", "T1", "p2", text="potholes")
    for lang, q in (("en", "what has been reported on my route"), ("hi", "मेरे रास्ते पर क्या रिपोर्ट हुआ है"), ("ta", "என் வழியில் என்ன புகார்கள்")):
        c = CoPilot(s, "driver", "T2", lang)
        r = c.handle(q)
        assert r.intent == "reported" and r.lang == lang, (lang, r.text)
    en = CoPilot(s, "driver", "T2", "en").handle("what has been reported on my route")
    assert "confirmed by 2 drivers" in en.text
    none = CoPilot(Store(), "driver", "T2", "en").handle("any reports of accident")
    assert none.intent == "reported" and "Nothing" in none.text


def test_still_there_and_gone_after_an_approach_alert():
    s = Store()
    c = CoPilot(s, "driver", "T3", "en")
    r, _ = s.add_restriction("police_check", None, 28.84, 77.126, "n", "T2", "q")
    c.last_approach = r.id
    assert c.handle("it's still there").intent == "vote" and r.confirms == 2
    c.last_approach = r.id
    # "Gone" changes what every driver is warned about, so it is read back first.
    assert c.handle("it's gone").intent == "confirm_ask" and r.disputes == 0
    assert c.handle("yes").intent == "vote"
    assert r.disputes == 1
    assert c.handle("it's gone").intent != "vote"  # nothing pending now
