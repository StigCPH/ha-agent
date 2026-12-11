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
    item.listeners, item.pending_call = 0, None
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
