"""Music for the road (app/music.py): taste in four languages, picks that suit the trip,
links to the driver's own music app, and the co-pilot's voice commands for it."""

import time

import pytest

from app import music, understand
from app.actions import MusicControl, MusicPrefs, PlayMusic
from app.copilot import CoPilot
from app.music import Context, classify, links, merge, parse, recommend
from app.store import Store


def ids(picks):
    return [p.station.id for p in picks]


# ─── reading taste ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, key, value",
    [
        ("I like old Tamil songs", "langs", "ta"),
        ("I like old Tamil songs", "eras", "retro"),
        ("मुझे पुराने हिंदी गाने पसंद हैं", "langs", "hi"),
        ("मुझे पुराने हिंदी गाने पसंद हैं", "eras", "retro"),
        ("भजन सुनाओ", "genres", "devotional"),
        ("பழைய தமிழ் பாட்டு போடு", "eras", "retro"),
        ("ಕನ್ನಡ ಜಾನಪದ ಹಾಡು ಹಾಕು", "langs", "kn"),
        ("ಕನ್ನಡ ಜಾನಪದ ಹಾಡು ಹಾಕು", "genres", "folk"),
        ("punjabi bhangra lagao", "langs", "pa"),
        ("punjabi bhangra lagao", "genres", "dance"),
        ("Kishore Kumar ke gaane", "artists", "kishore"),
        ("இளையராஜா பாட்டு", "artists", "ilaiyaraaja"),
        ("kuch josh wale gaane", "moods", "upbeat"),
    ],
)
def test_parse_reads_taste_in_four_languages(text, key, value):
    assert value in parse(text)[key]


def test_parse_splits_likes_from_dislikes():
    p = parse("I like old Kannada songs, no devotional")
    assert p["langs"] == ["kn"] and p["eras"] == ["retro"]
    assert p["avoid_genres"] == ["devotional"] and "devotional" not in p["genres"]
    assert parse("मुझे भजन पसंद नहीं")["avoid_genres"] == ["devotional"]
    assert parse("I like Tamil but not kuthu")["avoid_genres"] == ["dance"]
    # "no Hindi bhajans" is about bhajans, not about Hindi.
    q = parse("no Hindi bhajans")
    assert q["avoid_genres"] == ["devotional"] and q["avoid_langs"] == []


def test_parse_finds_the_music_app():
    assert parse("I use Spotify")["provider"] == "spotify"
    assert parse("youtube music pe lagao")["provider"] == "youtube_music"
    assert parse("jio saavn")["provider"] == "jiosaavn"


def test_merge_adds_and_removes_and_reports_changes():
    p, changed = merge({}, parse("I like old Tamil songs"))
    assert p["langs"] == ["ta"] and p["eras"] == ["retro"] and set(changed) == {"lang:ta", "era:retro"}
    p, changed = merge(p, parse("no Tamil"))
    assert p["langs"] == [] and p["avoid_langs"] == ["ta"] and changed == ["-lang:ta"]
    p, changed = merge(p, parse("I like Tamil songs again"))
    assert p["langs"] == ["ta"] and p["avoid_langs"] == []
    p, changed = merge(p, parse("I like Tamil songs"))
    assert changed == []  # nothing new


def test_clean_prefs_drops_junk_from_the_page():
    p = music.clean_prefs({"langs": ["ta", "klingon", "ta"], "genres": "film", "provider": "napster", "artists": ["<b>x</b>" * 30]})
    assert p["langs"] == ["ta"] and p["genres"] == ["film"] and p["provider"] == ""
    assert len(p["artists"][0]) <= 40 and "<" not in p["artists"][0]


# ─── what a line asks for ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, intent, op",
    [
        ("गाने लगाओ", "play_music", None),
        ("Kishore Kumar ke gaane lagao", "play_music", None),
        ("பாட்டு போடு", "play_music", None),
        ("ಹಾಡು ಹಾಕು", "play_music", None),
        ("play some songs", "play_music", None),
        ("मुझे भजन पसंद है", "music_pref", None),
        ("I like old Tamil songs", "music_pref", None),
        ("gaana band karo", "music_control", "pause"),
        ("गाना बंद करो", "music_control", "pause"),
        ("next song", "music_control", "next_song"),
        ("அடுத்த பாட்டு", "music_control", "next_song"),
        ("something else, different music", "music_control", "other"),
    ],
)
def test_classify_music_lines(text, intent, op):
    got = classify(text)
    assert got is not None and got[0] == intent
    if op:
        assert got[1]["op"] == op


@pytest.mark.parametrize("text", ["stop", "रुको", "next turn", "start the trip", "what's ahead", "how far", "I like Tamil", "no Hindi", "skip"])
def test_classify_leaves_other_lines_alone(text):
    assert classify(text) is None


def test_short_lines_are_about_music_only_while_it_plays():
    assert classify("skip") is None
    assert classify("skip", active=True)[1]["op"] == "next_song"
    assert classify("कुछ और", active=True)[1]["op"] == "other"
    assert classify("कुछ और", active=True)[2] < 0.7  # unsure: the co-pilot asks first
    assert classify("बढ़िया गाना", active=True)[1]["op"] == "like"
    # A bare "stop" while music plays is still the trip's pause, not the music's.
    assert classify("stop", active=True) is None


def test_a_bare_music_word_is_unsure():
    assert classify("gaana")[2] < 0.7
    assert classify("गाने लगाओ")[2] >= 0.85


# ─── picking ──────────────────────────────────────────────────────────────


def test_driver_language_comes_first_with_no_prefs():
    for lang in ("hi", "ta", "kn"):
        top = recommend({}, Context(hour=15, speak_lang=lang), n=3)
        assert all(p.station.lang == lang for p in top[:2]), (lang, ids(top))


def test_prefs_outweigh_the_spoken_language():
    top = recommend({"langs": ["pa"]}, Context(hour=15, speak_lang="hi"), n=2)
    assert top[0].station.lang == "pa"


def test_night_drive_wants_lively_songs_to_sing_along_and_nothing_that_lulls():
    prefs = {"langs": ["hi"], "genres": ["ghazal"]}
    night = recommend(prefs, Context(hour=2, moving=True, speak_lang="hi"), n=6)
    assert "ghazal" not in ids(night) and "flute" not in ids(night)
    assert night[0].station.energy >= 3 and night[0].station.singalong
    assert "night" in night[0].why
    # In the afternoon, stopped, the ghazals he likes are back.
    day = recommend(prefs, Context(hour=15, speak_lang="hi"), n=6)
    assert "ghazal" in ids(day)


def test_tired_driver_gets_lively_songs():
    top = recommend({"langs": ["ta"]}, Context(hour=15, moving=True, tired=True, speak_lang="ta"), n=3)
    assert all(p.station.energy >= 4 for p in top[:2])
    assert "tired" in top[0].why


def test_nearly_there_is_calmer():
    near = recommend({"langs": ["hi"]}, Context(hour=15, moving=True, km_left=5, speak_lang="hi"), n=1)[0]
    far = recommend({"langs": ["hi"]}, Context(hour=15, moving=True, km_left=200, speak_lang="hi"), n=1)[0]
    assert near.station.energy < far.station.energy


def test_morning_devotional_for_a_driver_who_likes_it():
    top = recommend({"langs": ["hi"], "genres": ["devotional"]}, Context(hour=6, speak_lang="hi"), n=1)[0]
    assert "devotional" in top.station.genres


def test_avoided_kinds_and_languages_never_come_up():
    prefs = {"avoid_genres": ["devotional", "dance"], "avoid_langs": ["en"]}
    for ctx in (Context(hour=6, speak_lang="hi"), Context(hour=2, moving=True, speak_lang="ta"), Context(hour=15, speak_lang="kn")):
        for p in recommend(prefs, ctx, n=10):
            assert not ({"devotional", "dance"} & set(p.station.genres)) and p.station.lang != "en"


def test_request_filters_and_falls_back_when_nothing_fits():
    got = recommend({}, Context(speak_lang="hi"), parse("Tamil kuthu songs"), n=3)
    assert got[0].station.id == "tamil-kuthu"
    asked = recommend({}, Context(speak_lang="hi"), parse("Ilaiyaraaja songs"), n=3)
    assert ids(asked) == ["ilaiyaraaja"]
    # Malayalam devotional is not in the catalogue: something is still offered.
    assert recommend({}, Context(speak_lang="hi"), parse("Malayalam bhajans"), n=3)


def test_unknown_singer_becomes_its_own_search():
    got = recommend({}, Context(speak_lang="hi"), {"artists": ["Sonu Nigam"]}, n=2)
    assert got[0].station.id == "artist:sonu-nigam"
    assert got[0].station.query == "Sonu Nigam songs" and got[0].station.name("hi") == "Sonu Nigam के गाने"
    fav = recommend({"artists": ["Sonu Nigam"]}, Context(speak_lang="hi"), n=3)
    assert fav[0].station.id == "artist:sonu-nigam" and fav[0].why[0] == "artist"


def test_history_dislikes_drop_and_recent_plays_give_way():
    now = time.time()
    base = ids(recommend({"langs": ["ta"]}, Context(hour=15, speak_lang="ta"), n=3, now=now))
    top = base[0]
    after_dislike = ids(recommend({"langs": ["ta"]}, Context(hour=15, speak_lang="ta"), history=[{"station": top, "kind": "dislike", "ts": now - 60}], n=10, now=now))
    assert top not in after_dislike
    after_play = ids(recommend({"langs": ["ta"]}, Context(hour=15, speak_lang="ta"), history=[{"station": top, "kind": "played", "ts": now - 600}], n=3, now=now))
    assert after_play[0] != top
    # A month later the dislike is forgotten.
    old = ids(recommend({"langs": ["ta"]}, Context(hour=15, speak_lang="ta"), history=[{"station": top, "kind": "dislike", "ts": now - 40 * 86400}], n=10, now=now))
    assert top in old


def test_picks_are_not_all_alike():
    top = recommend({"langs": ["hi"]}, Context(hour=15, speak_lang="hi"), n=4)
    assert len({(p.station.lang, p.station.genres) for p in top}) >= 2 or len({p.station.era for p in top}) >= 3


def test_every_station_is_complete():
    seen = set()
    for s in music.CATALOGUE:
        assert s.id not in seen
        seen.add(s.id)
        assert set(s.title) == {"en", "hi", "ta", "kn"} and all(s.title.values())
        assert s.lang in music.MUSIC_LANGS and s.era in (*music.ERAS, "any") and 1 <= s.energy <= 5
        assert s.genres and set(s.genres) <= set(music.GENRES)
    for key, (_words, sid) in music.ARTISTS.items():
        assert sid in music.BY_ID, key


def test_links_are_plain_search_urls():
    l = links("A R Rahman Tamil hits")
    assert l["youtube_music"] == "https://music.youtube.com/search?q=A%20R%20Rahman%20Tamil%20hits"
    assert l["spotify"] == "https://open.spotify.com/search/A%20R%20Rahman%20Tamil%20hits"
    assert l["youtube"].startswith("https://www.youtube.com/results?search_query=")
    assert "/" not in links("AC/DC")["spotify"].split("/search/")[1]


def test_reasons_in_every_language():
    pick = recommend({"langs": ["ta"]}, Context(hour=2, moving=True, speak_lang="ta"), n=1)[0]
    for lang in ("en", "hi", "ta", "kn"):
        assert music.reason(pick, lang)


# ─── stored taste ─────────────────────────────────────────────────────────


def test_prefs_and_history_survive_a_restart(tmp_path):
    path = str(tmp_path / "m.db")
    s = Store(path)
    prefs, changed = s.music.learn("T3", "I like old Tamil songs, no devotional")
    assert changed and prefs["langs"] == ["ta"]
    s.music.log("T3", "ilaiyaraaja", "like")
    s2 = Store(path)
    assert s2.music.prefs("T3")["avoid_genres"] == ["devotional"]
    assert s2.music.history("T3")[0] == {"station": "ilaiyaraaja", "kind": "like", "ts": pytest.approx(time.time(), abs=60)}
    assert s2.music.prefs("T2")["langs"] == []  # one driver's taste is theirs only
    with pytest.raises(ValueError):
        s2.music.log("T3", "x", "bogus")


# ─── the co-pilot ─────────────────────────────────────────────────────────


def cop(truck="T2", lang="hi", hour=15):
    s = Store()
    cp = CoPilot(s, "driver", truck, lang)
    cp.music_hour = lambda: hour
    return s, cp


def play_action(reply):
    return next(a for a in reply.actions if isinstance(a, PlayMusic))


def test_voice_request_plays_in_the_drivers_language():
    s, cp = cop("T3", "ta")
    r = cp.handle("இளையராஜா பாட்டு போடு")
    assert r.intent == "music_play" and r.lang == "ta"
    a = play_action(r)
    assert a.station == "ilaiyaraaja" and a.autoplay and a.links["youtube_music"].startswith("https://music.youtube.com/")
    assert "இளையராஜா" in r.text and "YouTube Music" in r.text
    assert s.music.history("T3")[0]["kind"] == "played"


def test_stopped_gets_choices_moving_gets_one():
    s, cp = cop()
    stopped = play_action(cp.handle("गाने लगाओ"))
    assert stopped.choices and not stopped.moving
    cp.handle("सफ़र शुरू करो")
    assert s.trucks["T2"].status == "driving"
    moving = play_action(cp.handle("गाने लगाओ"))
    assert moving.moving and moving.choices == []


def test_unsure_music_word_asks_first_then_plays_on_yes():
    _, cp = cop()
    r = cp.handle("gaana")
    assert r.intent == "confirm_ask" and "गाने" in r.text
    r2 = cp.handle("हाँ")
    assert r2.intent == "music_play"


def test_sleepy_driver_is_told_to_rest_first():
    s, cp = cop("T2", "hi", hour=2)
    cp.handle("सफ़र शुरू करो")
    r = cp.handle("नींद आ रही है, जोशीले गाने लगाओ")
    assert r.intent == "music_play"
    assert r.text.index("ढाबे") < r.text.index("लगा रहा हूँ")
    assert music.BY_ID.get(play_action(r).station, music.CATALOGUE[0]).energy >= 4


def test_pause_next_and_something_else():
    s, cp = cop()
    first = play_action(cp.handle("गाने लगाओ")).station
    r = cp.handle("अगला गाना")
    assert r.intent == "music_next_song" and isinstance(r.actions[0], MusicControl) and r.actions[0].op == "next_song"
    r = cp.handle("गाना बंद करो")
    assert r.actions[0].op == "pause"
    r = cp.handle("कुछ और गाने लगाओ")
    assert r.intent == "music_play" and play_action(r).station != first
    kinds = [e["kind"] for e in s.music.history("T2")]
    assert "skip" in kinds


def test_bare_stop_with_music_playing_still_pauses_the_trip():
    s, cp = cop()
    cp.handle("सफ़र शुरू करो")
    cp.handle("गाने लगाओ")
    r = cp.handle("रुको")
    assert r.intent in ("pause", "confirm_ask") and not any(isinstance(a, MusicControl) for a in r.actions)


def test_telling_your_taste_is_saved_and_used():
    s, cp = cop("T4" if "T4" in s_trucks() else "T2", "kn")
    r = cp.handle("ನನಗೆ ಹಳೆಯ ಕನ್ನಡ ಹಾಡುಗಳು ಇಷ್ಟ")
    assert r.intent == "music_pref" and isinstance(r.actions[0], MusicPrefs)
    tid = cp.truck_id
    assert s.music.prefs(tid)["langs"] == ["kn"] and s.music.prefs(tid)["eras"] == ["retro"]
    top = play_action(cp.handle("ಹಾಡು ಹಾಕು"))
    assert music.BY_ID[top.station].lang == "kn" and music.BY_ID[top.station].era == "retro"


def s_trucks():
    from app.geo import TRUCKS

    return TRUCKS


def test_music_app_preference_is_used():
    s, cp = cop()
    cp.handle("मुझे Spotify पसंद है, पुराने गाने पसंद हैं")
    assert s.music.prefs("T2")["provider"] == "spotify"
    a = play_action(cp.handle("गाने लगाओ"))
    assert a.provider == "spotify" and "Spotify" in cp.last_bot


def test_manager_has_no_music():
    s = Store()
    cp = CoPilot(s, "manager", "T2", "en")
    r = cp.handle("play some songs")
    assert r.intent != "music_play"


# ─── the language model's tools ───────────────────────────────────────────


def test_model_music_tools_are_checked():
    _, cp = cop()
    got = understand.to_intents(cp, [("play_music", {"language": ["ta", "xx"], "kind": ["devotional"], "singer": ["Ilayaraja", "Sonu Nigam"], "sleepy": True, "confidence": 0.9})])
    it = got[0]
    assert it.name == "play_music" and it.args["langs"] == ["ta"] and it.args["genres"] == ["devotional"]
    assert it.args["artists"] == ["ilaiyaraaja", "Sonu Nigam"] and it.args["tired"] is True
    pref = understand.to_intents(cp, [("music_preference", {"dislike_kind": ["devotional"], "app": "spotify", "confidence": 0.9})])[0]
    assert pref.name == "music_pref" and pref.args["avoid_genres"] == ["devotional"] and pref.args["provider"] == "spotify"
    bad = understand.to_intents(cp, [("music_control", {"op": "explode", "confidence": 0.9})])[0]
    assert bad.name == "clarify"
    names = {t["function"]["name"] for t in understand.tools_for("driver")}
    assert {"play_music", "music_preference", "music_control"} <= names
    assert "play_music" not in {t["function"]["name"] for t in understand.tools_for("manager")}


def test_model_context_mentions_music_playing():
    _, cp = cop()
    cp.handle("गाने लगाओ")
    assert "Music the co-pilot started" in understand.context(cp, "skip", "hi")


# ─── the web API ──────────────────────────────────────────────────────────


def test_api(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    s = Store()
    monkeypatch.setattr(main, "store", s)
    c = TestClient(main.app)
    cat = c.get("/api/music/catalogue?lang=ta").json()
    assert len(cat["stations"]) == len(music.CATALOGUE) and cat["providers"]["spotify"] == "Spotify"
    r = c.get("/api/music/T3?lang=ta&hour=15").json()
    assert len(r["picks"]) >= 3 and not r["moving"] and r["packages"]["spotify"] == "com.spotify.music"
    out = c.post("/api/music/T3/prefs/say", json={"text": "I like old Tamil songs, no devotional"}).json()
    assert out["prefs"]["langs"] == ["ta"] and "-genre:devotional" in out["changed"]
    assert c.put("/api/music/T3/prefs", json={"prefs": {"langs": ["kn"], "provider": "jiosaavn"}}).json()["prefs"]["provider"] == "jiosaavn"
    assert c.post("/api/music/T3/feedback", json={"station": "rajkumar", "kind": "like"}).json()["ok"]
    assert c.post("/api/music/T3/feedback", json={"station": "nope", "kind": "like"}).status_code == 400
    assert c.post("/api/music/T3/feedback", json={"station": "rajkumar", "kind": "rate"}).status_code == 422
    assert c.get("/api/music/T99").status_code == 404
    s.start_trip("T3")
    moving = c.get("/api/music/T3?lang=ta&hour=2").json()
    assert moving["moving"] and len(moving["picks"]) == 1
    assert c.put("/api/music/T3/prefs", json={"prefs": {"langs": ["hi"]}}).status_code == 409
