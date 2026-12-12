"""Tests for Jarvis' TV canvas."""

import json

import pytest
from types import SimpleNamespace

from custom_components.ha_agent import tv


class FakeStates:
    def __init__(self, states):
        self._states = states

    def async_all(self, domain):
        return [s for s in self._states if s.entity_id.startswith(domain + ".")]

    def get(self, entity_id):
        return next((s for s in self._states if s.entity_id == entity_id), None)


def cam(entity_id, name, value="idle"):
    return SimpleNamespace(entity_id=entity_id, name=name, state=value, attributes={"access_token": "t"})


def fake_hass():
    return SimpleNamespace(states=FakeStates([
        cam("camera.stald_hd_stream", "Stald HD Stream"), cam("camera.stald_sd_stream", "Stald SD Stream"),
        cam("camera.lade_hd_stream", "Lade HD Stream"), cam("camera.lade_sd_stream", "Lade SD Stream"),
        cam("camera.tapo_lager_hd_stream", "Tapo lager HD Stream"),
        cam("camera.tapo_stue_hd_stream", "Tapo stue HD Stream", "unavailable"),
    ]), data={})


def canvas(monkeypatch):
    monkeypatch.setattr(tv, "async_dispatcher_send", lambda *a: None)
    return tv.TvCanvas.__new__(tv.TvCanvas), fake_hass()


def make(monkeypatch, find=lambda hass, name: []):
    item, hass = canvas(monkeypatch)
    item.hass, item.windows, item.key, item.find_exposed, item._unwatch = hass, [], "k", find, None
    item.listeners, item.pending_call, item.history = 0, None, []
    monkeypatch.setattr(item, "_watch", lambda: None)
    return item


def test_cameras_are_grouped_by_plain_name():
    groups = tv.camera_groups(fake_hass())
    assert groups["Stald"] == {"hd": "camera.stald_hd_stream", "sd": "camera.stald_sd_stream"}
    assert "Tapo lager" in groups


def test_pick_camera_by_part_of_the_name_and_refuse_ambiguous():
    groups = tv.camera_groups(fake_hass())
    assert tv.pick_camera(groups, "lager") == ("Tapo lager", None)
    assert tv.pick_camera(groups, "stald") == ("Stald", None)
    name, candidates = tv.pick_camera(groups, "tapo")
    assert name is None and set(candidates) == {"Tapo lager", "Tapo stue"}


def cams(*names):
    return [{"kind": "camera", "name": n} for n in names]


@pytest.mark.asyncio
async def test_windows_open_close_and_use_sd_for_many(monkeypatch):
    item = make(monkeypatch)
    assert (await item.set_windows(cams("Stald")))["on_screen"] == [{"kind": "camera", "name": "Stald"}]
    assert item.snapshot(None)["windows"][0]["id"] == "camera:camera.stald_hd_stream"
    await item.set_windows(cams("stald", "lade", "lager"))
    shown = item.snapshot(None)["windows"]
    assert [w["id"] for w in shown] == ["camera:camera.stald_sd_stream", "camera:camera.lade_sd_stream",
                                        "camera:camera.tapo_lager_hd_stream"]
    assert shown[0]["stream"] == "/api/camera_proxy_stream/camera.stald_sd_stream?token=t"
    assert (await item.set_windows([]))["on_screen"] == []


@pytest.mark.asyncio
async def test_plain_strings_mean_cameras(monkeypatch):
    item = make(monkeypatch)
    assert (await item.set_windows(["Lade"]))["on_screen"][0]["name"] == "Lade"


@pytest.mark.asyncio
async def test_unknown_window_changes_nothing(monkeypatch):
    item = make(monkeypatch)
    await item.set_windows(cams("Stald"))
    assert "error" in await item.set_windows(cams("Stald", "Garage"))
    assert "error" in await item.set_windows(cams("a", "b", "c", "d", "e"))
    assert "error" in await item.set_windows([{"kind": "map", "name": "x"}])
    assert "error" in await item.set_windows([{"kind": "value", "name": "ukendt"}])
    assert item.windows == [{"kind": "camera", "name": "Stald"}]


@pytest.mark.asyncio
async def test_value_and_note_windows(monkeypatch):
    item = make(monkeypatch, find=lambda hass, name: ["sensor.ude"])
    item.hass.states._states.append(SimpleNamespace(
        entity_id="sensor.ude", domain="sensor", name="Udetemperatur", state="4.5",
        attributes={"unit_of_measurement": "°C"}))

    async def curve(entity_id):
        return [[1.0, 4.0], [2.0, 4.5]]

    monkeypatch.setattr(item, "_curve", curve)
    await item.set_windows([{"kind": "value", "name": "ude"},
                            {"kind": "note", "name": "Indkøb", "text": "Mælk og brød"}])
    value, note = item.snapshot(None)["windows"]
    assert value == {"kind": "value", "title": "Udetemperatur", "id": "value:Udetemperatur",
                     "value": "4.5", "unit": "°C", "points": [[1.0, 4.0], [2.0, 4.5]]}
    assert note["text"] == "Mælk og brød"


def test_describe_marks_offline(monkeypatch):
    assert make(monkeypatch).describe()["offline_cameras"] == ["Tapo stue"]


@pytest.mark.asyncio
async def test_screen_tool_reads_without_windows(monkeypatch):
    item = make(monkeypatch)
    hass = item.hass
    hass.data[tv.DOMAIN + "_tv"] = item
    assert (await tv.run_screen_tool(hass, "{}"))["on_screen"] == []
    assert (await tv.run_screen_tool(hass, json.dumps({"windows": cams("Lade")})))["on_screen"][0]["name"] == "Lade"
    assert "error" in await tv.run_screen_tool(hass, "nope")


def test_weather_and_thermostats_show_their_temperature():
    weather = SimpleNamespace(domain="weather", state="clear-night",
                              attributes={"temperature": 3.2, "temperature_unit": "°C"})
    climate = SimpleNamespace(domain="climate", state="heat", attributes={"current_temperature": 21.5})
    sensor = SimpleNamespace(domain="sensor", state="55", attributes={"unit_of_measurement": "%"})
    assert tv.value_of(weather) == (3.2, "°C")
    assert tv.value_of(climate) == (21.5, "°C")
    assert tv.value_of(sensor) == ("55", "%")
    assert tv.value_of(None) == (None, None)


@pytest.mark.asyncio
async def test_phone_call_reaches_the_tv_and_gets_its_answer(monkeypatch):
    import asyncio
    screen = make(monkeypatch)
    screen.hass.loop = asyncio.get_running_loop()
    screen.listening = asyncio.Event()
    assert not await screen.wait_for_screen(0.01)
    screen.listener_joined()
    assert await screen.wait_for_screen(0.01)
    calling = asyncio.ensure_future(screen.call("offer-sdp"))
    await asyncio.sleep(0)
    offer = screen.snapshot(None)["call"]
    assert offer["sdp"] == "offer-sdp"
    assert not screen.answer("someone-else", "x")
    assert screen.answer(offer["id"], "answer-sdp")
    assert await calling == "answer-sdp"
    assert "call" not in screen.snapshot(None)
    screen.listener_left()
    assert not screen.listening.is_set()


def page(title="Kold fusion"):
    return {"title": title, "text": "Kold fusion er en hypotetisk kernereaktion.", "image": "https://x/a.jpg",
            "url": "https://da.wikipedia.org/wiki/Kold_fusion"}


@pytest.mark.asyncio
async def test_picture_window_looks_the_topic_up_and_keeps_points(monkeypatch):
    item = make(monkeypatch)

    async def lookup(hass, topic, pictures=False):
        return page() if topic == "kold fusion" else None

    monkeypatch.setattr(tv.wiki, "lookup", lookup)
    shown = await item.set_windows([{"kind": "picture", "name": "kold fusion", "focus": 2,
                                     "points": ["Stuetemperatur", "1989", "", "Aldrig gentaget"]}])
    assert shown["on_screen"] == [{"kind": "picture", "name": "Kold fusion"}]
    window = item.snapshot(None)["windows"][0]
    assert window["points"] == ["Stuetemperatur", "1989", "Aldrig gentaget"] and window["focus"] == 2
    assert window["page"]["image"] == "https://x/a.jpg"
    assert "error" in await item.set_windows([{"kind": "article", "name": "ukendt"}])


@pytest.mark.asyncio
async def test_go_back_and_home(monkeypatch):
    item = make(monkeypatch)
    await item.set_windows(cams("Stald"))
    await item.set_windows(cams("Lade"))
    assert item.describe()["shown_before"] == ["Stald"]
    assert item.go("back")["on_screen"] == [{"kind": "camera", "name": "Stald"}]
    assert item.describe()["shown_before"] == ["Lade"]
    assert item.go("home")["on_screen"] == []
    assert [h["title"] for h in item.snapshot(None)["history"]] == ["Lade", "Stald"]
    assert item.go(0)["on_screen"] == [{"kind": "camera", "name": "Lade"}]
    assert "error" in item.go(9)


@pytest.mark.asyncio
async def test_screen_tool_go(monkeypatch):
    item = make(monkeypatch)
    item.hass.data[tv.DOMAIN + "_tv"] = item
    await item.set_windows(cams("Stald"))
    assert (await tv.run_screen_tool(item.hass, json.dumps({"go": "home"})))["on_screen"] == []


def test_wikipedia_summary_and_pictures():
    summary = {"title": "Nordlys", "extract": "Nordlys er lys.",
               "thumbnail": {"source": "https://upload.wikimedia.org/a/thumb/x/y.jpg/320px-y.jpg"},
               "originalimage": {"source": "https://upload.wikimedia.org/a/x/y.jpg", "width": 5000},
               "content_urls": {"desktop": {"page": "https://da.wikipedia.org/wiki/Nordlys"}}}
    shown = tv.wiki.from_summary(summary)
    assert shown["image"].endswith("/1280px-y.jpg") and shown["url"].endswith("Nordlys")
    small = dict(summary, originalimage={"source": "https://o/small.jpg", "width": 800})
    assert tv.wiki.from_summary(small)["image"] == "https://o/small.jpg"
    media = {"items": [
        {"type": "image", "title": "Fil:Kort.svg", "srcset": [{"src": "//u/thumb/k.svg/320px-k.png"}]},
        {"type": "image", "title": "Fil:A.jpg", "srcset": [{"src": "//u/thumb/a.jpg/320px-a.jpg"}],
         "caption": {"text": "Over Tromsø"}},
        {"type": "video", "title": "Fil:V.webm"},
        {"type": "image", "title": "Fil:B.jpg", "showInGallery": False, "srcset": [{"src": "//u/b.jpg"}]},
    ]}
    assert tv.wiki.from_media_list(media) == [{"src": "https://u/thumb/a.jpg/1280px-a.jpg", "caption": "Over Tromsø"}]


def test_exchanges_keep_the_grown_answer_once():
    from custom_components.ha_agent.runtime import remember_exchange
    log = remember_exchange([], "Hvad er kold fusion?", "Kold", "t1")
    log = remember_exchange(log, "Hvad er kold fusion?", "Kold fusion er fusion ved stuetemperatur.", "t2")
    log = remember_exchange(log, "…", "Kold fusion er fusion ved stuetemperatur.", "t3")
    log = remember_exchange(log, "Tak", "Selv tak.", "t4")
    assert [(e["question"], e["answer"]) for e in log] == [
        ("Hvad er kold fusion?", "Kold fusion er fusion ved stuetemperatur."), ("Tak", "Selv tak.")]


def test_commons_photos_come_before_diagrams():
    data = {"query": {"pages": {
        "1": {"index": 1, "title": "File:Cold fusion electrolysis.svg",
              "imageinfo": [{"thumburl": "https://x/a.png", "width": 900, "height": 900, "mime": "image/svg+xml"}]},
        "2": {"index": 2, "title": "File:Sun corona.jpg",
              "imageinfo": [{"thumburl": "https://x/b.jpg", "width": 1280, "height": 800, "mime": "image/jpeg"}]},
        "3": {"index": 3, "title": "File:Tiny.jpg",
              "imageinfo": [{"thumburl": "https://x/c.jpg", "width": 100, "height": 80, "mime": "image/jpeg"}]}}}}
    pictures = tv.wiki.from_commons(data, 2)
    assert [p["src"] for p in pictures] == ["https://x/b.jpg", "https://x/a.png"]
    assert pictures[0]["caption"] == "Sun corona"


@pytest.mark.asyncio
async def test_picture_uses_the_asked_photo_and_chat_window_shows_exchanges(monkeypatch):
    item = make(monkeypatch)

    async def lookup(hass, topic, pictures=False):
        return page()

    async def pictures_of(hass, query, limit=4):
        return [{"src": "https://x/sun.jpg", "caption": "Sun", "diagram": False}] if query == "sun plasma" else []

    monkeypatch.setattr(tv.wiki, "lookup", lookup)
    monkeypatch.setattr(tv.wiki, "pictures_of", pictures_of)
    await item.set_windows([{"kind": "picture", "name": "kold fusion", "image": "sun plasma"}])
    assert item.snapshot(None)["windows"][0]["page"]["image"] == "https://x/sun.jpg"
    await item.set_windows([{"kind": "chat"}])
    runtime = SimpleNamespace(activity={"state": "idle"}, exchanges=[{"question": "Hej", "answer": "Hej!", "at": "t"}])
    snap = item.snapshot(runtime)
    assert snap["windows"][0]["kind"] == "chat" and snap["exchanges"][0]["answer"] == "Hej!"


# --- Presentations ---

STARGATE = {"title": "Stargate", "chapters": [
    {"title": "Porten", "cue": "Stargate handler om", "image": {"search": "Stargate", "source": "tmdb"},
     "facts": [{"value": "39", "label": "symboler rundt om ringen", "cue": "symboler"}]},
    {"title": "SG-1", "cue": "Tre år senere", "big": {"value": "214", "unit": "afsnit", "label": "10 sæsoner"},
     "timeline": [{"from": 1997, "to": 2007, "label": "SG-1"}, {"from": 1994, "label": "Filmen"}]},
]}


def test_clean_presentation_trims_and_keeps_what_the_tv_shows():
    plan, problem = tv.clean_presentation(STARGATE)
    assert problem is None and plan["title"] == "Stargate"
    first, second = plan["chapters"]
    assert first["search"] == {"search": "Stargate", "source": "tmdb"} and first["facts"][0]["cue"] == "symboler"
    assert second["big"] == {"value": "214", "unit": "afsnit", "label": "10 sæsoner"}
    assert second["timeline"][1] == {"from": 1994, "to": None, "label": "Filmen"}


def test_clean_presentation_refuses_an_empty_plan_and_bad_sources():
    assert tv.clean_presentation({"chapters": []})[1]["error"]
    plan, _ = tv.clean_presentation({"chapters": [{"title": "Sol", "cue": "Solen er",
                                                   "image": {"search": "sun plasma", "source": "google"}}]})
    assert plan["chapters"][0]["search"]["source"] == "wikipedia" and plan["title"] == "Sol"


def presenting(monkeypatch):
    item = make(monkeypatch)
    item.presentation, item.is_exposed = None, None
    tasks = []
    item.hass.async_create_task = lambda coro: tasks.append(coro)
    return item, tasks


@pytest.mark.asyncio
async def test_present_shows_at_once_and_fills_pictures_after(monkeypatch):
    item, tasks = presenting(monkeypatch)
    asked = []

    async def find(hass, search, source, key):
        asked.append((search, source, key))
        return {"src": "https://image.tmdb.org/x.jpg", "credit": "TMDB · Stargate", "wide": True}

    monkeypatch.setattr(tv.pictures, "find", find)
    plan, _ = tv.clean_presentation(STARGATE)
    result = item.present(plan, "key")
    assert result["chapters"] == ["Porten", "SG-1"] and "cue" in result["how"]
    shown = item.snapshot(None)["presentation"]
    assert shown["chapters"][0]["loading"] is True and "search" not in shown["chapters"][0]
    await tasks[0]
    assert asked == [("Stargate", "tmdb", "key")]
    shown = item.snapshot(None)["presentation"]["chapters"]
    assert shown[0]["image"]["src"].endswith("x.jpg") and shown[0]["loading"] is False and shown[1]["image"] is None


@pytest.mark.asyncio
async def test_jump_stop_and_windows_end_or_move_a_presentation(monkeypatch):
    item, tasks = presenting(monkeypatch)
    plan, _ = tv.clean_presentation(STARGATE)
    item.present(plan)
    assert item.jump(3)["error"] and item.jump(2)["showing_chapter"] == 2
    assert item.presentation["jump"] == {"to": 1, "seq": 1}
    item.go("back")
    assert item.presentation is None
    item.present(plan)
    await item.set_windows([{"kind": "note", "name": "Huskeliste", "text": "mælk"}])
    assert item.presentation is None
    for task in tasks:
        task.close()


def test_active_lists_exposed_media_that_plays(monkeypatch):
    item = make(monkeypatch)
    spotify = SimpleNamespace(entity_id="media_player.stue", name="Stue", state="playing",
                              attributes={"app_name": "Spotify", "media_playlist": "Afslappet"})
    hidden = SimpleNamespace(entity_id="media_player.bad", name="Bad", state="playing", attributes={})
    idle = SimpleNamespace(entity_id="media_player.kontor", name="Kontor", state="idle", attributes={})
    item.hass.states = FakeStates([spotify, hidden, idle])
    item.is_exposed = lambda entity_id: entity_id != "media_player.bad"
    assert item.active() == [{"kind": "media", "app": "Spotify", "where": "Stue", "detail": "Afslappet"}]


@pytest.mark.asyncio
async def test_lookups_become_thought_bubbles_that_finish(monkeypatch):
    item, hass = canvas(monkeypatch)
    item.hass, item.windows, item.history, item.pending_call, item.presentation = hass, [], [], None, None
    hass.data[tv.DOMAIN + "_tv"] = item
    seen = []

    async def run():
        seen.append([t["done"] for t in item.snapshot(None)["thoughts"]])
        return {"ok": True}

    arguments = '{"windows": [{"kind": "article", "name": "Stargate"}, {"kind": "note", "name": "x"}]}'
    assert await tv.with_thoughts(hass, "JarvisScreen", arguments, run) == {"ok": True}
    assert seen == [[False]]
    thought = item.snapshot(None)["thoughts"][0]
    assert thought["done"] is True and thought["text"] == "Slår Stargate op på Wikipedia"
    assert await tv.with_thoughts(hass, "HassTurnOn", '{"name": "Stue"}', run) == {"ok": True}
    assert len(item.snapshot(None)["thoughts"]) == 1
    plan = tv.tool_thoughts("JarvisPresent", {"chapters": [{"title": "Porten"}, {"title": "SG-1"}]})
    assert plan == [("Planlægger", "Lægger en plan i 2 kapitler: Porten → SG-1", None)]
    assert tv.tool_thoughts("JarvisLogbook", "nonsense") == []


@pytest.mark.asyncio
async def test_callers_are_shown_and_relayed_voice_reaches_tv_pages(monkeypatch):
    item, hass = canvas(monkeypatch)
    item.hass, item.windows, item.history, item.pending_call, item.presentation = hass, [], [], None, None
    item.caller_seen("u1", "Stig", "relay", "mobil")
    item.caller_seen("u2", "Anna", "nonsense", None)
    assert item.snapshot(None)["callers"] == [{"name": "Stig", "via": "relay", "net": "mobil"},
                                              {"name": "Anna", "via": "phone", "net": ""}]
    item.caller_left("u2")
    item.callers["u1"]["at"] -= tv.CALLER_SECONDS + 1
    assert item.snapshot(None)["callers"] == []
    import asyncio
    queue = asyncio.Queue()
    item.audio_listeners = {queue}
    item.relay_audio("u1", 24000, "AAAA")
    assert json.loads(queue.get_nowait()) == {"s": "u1", "r": 24000, "p": "AAAA"}
    for _ in range(tv.AUDIO_QUEUE + 5):
        item.relay_audio("u1", 24000, "AAAA")
    assert queue.qsize() == tv.AUDIO_QUEUE


@pytest.mark.asyncio
async def test_map_window_finds_a_person_and_follows_her(monkeypatch):
    item = make(monkeypatch)
    item.hass.states._states += [
        SimpleNamespace(entity_id="person.louise_granby_byriel", name="Louise Granby Byriel", state="not_home",
                        attributes={"latitude": 54.9, "longitude": 23.9, "gps_accuracy": 12, "source": "device_tracker.lgb"},
                        last_updated=SimpleNamespace(timestamp=lambda: 100.0),
                        last_changed=SimpleNamespace(timestamp=lambda: 50.0)),
        SimpleNamespace(entity_id="person.martin", name="Martin", state="unknown", attributes={}),
        SimpleNamespace(entity_id="zone.home", name="Hjem", state="0", attributes={"latitude": 55.6, "longitude": 12.5}),
    ]
    monkeypatch.setattr(tv, "device_extras", lambda hass, e: {"address": None, "battery": None})

    async def trail(entity_id):
        return [[1.0, 54.8, 23.8]]

    monkeypatch.setattr(item, "_trail", trail)
    await item.set_windows([{"kind": "map", "name": "Louise"}])
    window = item.snapshot(None)["windows"][0]
    assert window["title"] == "Louise" and window["home"] == [55.6, 12.5]
    person = window["people"][0]
    assert (person["name"], person["lat"], person["trail"]) == ("Louise", 54.9, [[1.0, 54.8, 23.8]])
    assert 700 < person["km_from_home"] < 800
    result = await item.set_windows([{"kind": "map", "name": "Martin"}])
    assert "does not know where" in result["problems"][0]["problem"]
    result = await item.set_windows([{"kind": "map", "name": "alle"}])
    assert item.windows[0]["entities"] == ["person.louise_granby_byriel"]


def test_conversations_split_after_half_an_hour_and_get_a_title_and_icon():
    from custom_components.ha_agent.runtime import chat_summary, remember_in_chats

    chats = remember_in_chats([], "Jarvis, hvor er Louise?", "I Kaunas.", "2026-12-12T09:00:00+00:00", "Stig")
    chats = remember_in_chats(chats, "Hvor længe har hun været der?", "Siden i går.", "2026-12-12T09:05:00+00:00")
    chats = remember_in_chats(chats, "Hvor koldt er der i stalden?", "4 grader.", "2026-12-12T10:00:00+00:00")
    assert [len(c["exchanges"]) for c in chats] == [2, 1]
    assert chats[0]["exchanges"][0]["who"] == "Stig"
    first = chat_summary(chats[0])
    assert (first["title"], first["icon"], first["count"]) == ("Hvor er Louise", "pin", 2)
    assert chat_summary(chats[1])["icon"] == "temp"


def test_earlier_conversation_continues_and_a_new_one_starts_fresh(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from custom_components.ha_agent.live import _going_on
    from custom_components.ha_agent.runtime import remember_in_chats

    item = make(monkeypatch)
    item.presentation = None
    now = datetime.now(timezone.utc)
    old = {"id": "old1", "exchanges": [{"question": "Fortæl om Stargate", "answer": "En ring.",
                                       "at": (now - timedelta(days=1)).isoformat()}]}
    current = {"id": "now1", "exchanges": [{"question": "Hej", "answer": "Hej Stig",
                                           "at": (now - timedelta(minutes=2)).isoformat()}]}
    runtime = SimpleNamespace(chats=[old, current], exchanges=[], activity={"state": "idle"})
    monkeypatch.setattr(tv, "_runtime", lambda hass: runtime)
    snap = item.snapshot(runtime)
    assert snap["chat"]["id"] == "now1" and [c["id"] for c in snap["chats"]] == ["old1"]
    assert "Hej Stig" in _going_on(runtime)  # a new live session carries on, without a new hello

    item.go("chats")
    assert item.snapshot(runtime)["chat_picker"] is True
    result = item.open_chat("1")
    assert result["conversation_shown"]["title"] == "Fortæl om Stargate" and "note" in result
    snap = item.snapshot(runtime)
    assert snap["chat"]["id"] == "old1" and snap["chat"]["old"] and not snap["chat_picker"]
    assert "En ring." in _going_on(runtime)

    # What is said next belongs to the opened conversation.
    runtime.chats = remember_in_chats(runtime.chats, "Hvem spillede med?", "Kurt Russell.",
                                      datetime.now(timezone.utc).isoformat())
    snap = item.snapshot(runtime)
    assert snap["chat"]["id"] == "old1" and snap["chat"]["count"] == 2 and not snap["chat"]["old"]

    # "Start en ny chat": an empty conversation, the screen cleared, Jarvis starts fresh.
    result = item.open_chat("new")
    assert "note" in result
    snap = item.snapshot(runtime)
    assert snap["chat"]["count"] == 0 and _going_on(runtime) == ""
    assert {c["id"] for c in snap["chats"]} == {"old1", "now1"}
    runtime.chats = remember_in_chats(runtime.chats, "Hvad er klokken?", "Tolv.",
                                      datetime.now(timezone.utc).isoformat())
    assert item.snapshot(runtime)["chat"]["count"] == 1 and len(runtime.chats) == 3
    assert "error" in item.open_chat(4)


def test_windows_close_when_the_talk_moves_on(monkeypatch):
    item = make(monkeypatch)
    item.presentation, item.screen_used_at, item._turn = None, None, None
    item.windows = [{"kind": "map", "name": "Louise", "id": "map:Louise"}]

    def turn(question, answer, used_screen=False):
        item.follow_activity({"live": "thinking", "question": question})
        if used_screen:
            item.screen_used()
        item.follow_activity({"live": "idle", "question": question, "answer": answer})

    turn("Hvor langt er hun hjemmefra?", "Hun er cirka 700 km væk.")
    assert item.windows  # about the map
    turn("Hvornår var Louise sidst i Danmark?", "Det var i onsdags.")
    assert item.windows  # names who is on the map
    turn("Tænd lyset i stuen", "Så er der lys.", used_screen=True)
    assert item.windows  # Jarvis used the screen himself this time
    turn("Hvad er klokken?", "Den er kvart over tolv.")
    assert item.windows == [] and item.history[-1][0]["name"] == "Louise"


def test_an_older_presentation_steps_aside_when_jarvis_looks_up_something_new(monkeypatch):
    item = make(monkeypatch)
    item.windows = []
    item.presentation = {"title": "Vejret i dag", "chapters": [{"title": "Tåge"}], "started": "2000-01-01T00:00:00+00:00"}
    item.looking_up()
    assert item.presentation  # no question going on: nothing changes
    item._turn = None
    item.follow_activity({"live": "thinking", "question": "Nej, indendørs klimaet"})
    item.looking_up()
    assert item.presentation is None
    # A presentation made for this question stays while he looks more up.
    item.presentation = {"title": "Indeklima", "chapters": [], "started": "2999-01-01T00:00:00+00:00"}
    item.looking_up()
    assert item.presentation


def test_the_words_that_start_a_new_conversation_are_left_out_of_it(monkeypatch):
    from datetime import datetime, timezone
    from custom_components.ha_agent.runtime import remember_in_chats

    item = make(monkeypatch)
    item.presentation = None
    item.windows = []
    item._turn = None
    runtime = SimpleNamespace(chats=[], exchanges=[], activity={"state": "idle"})
    monkeypatch.setattr(tv, "_runtime", lambda hass: runtime)
    item.follow_activity({"live": "thinking", "question": "Standby stand 2"})
    item.open_chat("new")
    assert item.snapshot(runtime)["chat"]["skip"] == "Standby stand 2"
    at = datetime.now(timezone.utc).isoformat()
    runtime.chats = remember_in_chats(runtime.chats, "Standby stand 2", "Ny samtale. Hvad vil du tale om?", at)
    snap = item.snapshot(runtime)
    assert snap["chat"]["count"] == 0 and not snap["chat"]["skip"]
    runtime.chats = remember_in_chats(runtime.chats, "Hvor varmt er der i stuen?", "21 grader.", at)
    snap = item.snapshot(runtime)
    assert snap["chat"]["count"] == 1 and snap["chat"]["title"] == "Hvor varmt er der i stuen"
