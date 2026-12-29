"""Jarvis' TV canvas: a full-screen page Jarvis owns, with the orb and up to four windows.

A window has a kind, and new kinds can be added here and in www/tv.html:
- camera: a live camera picture
- value: one device's value, big, with a curve of the last hours that keeps updating
- note: text Jarvis writes itself
- picture: a picture of a topic from Wikipedia with a few short points beside it
- article: a Wikipedia article with the sentence Jarvis is reading marked
- gallery: up to four pictures of a topic from Wikipedia

The TV has no Home Assistant login. It opens /api/ha_agent/tv?key=<secret> and follows
/api/ha_agent/tv/events (server-sent events). Cameras are shown through Home Assistant's own
camera proxy with each camera's short-lived access token, and values only for devices exposed
to Assist, so the key never grants more than watching this canvas.
"""

import asyncio
from datetime import timedelta
import math
import json
from pathlib import Path
import re
import secrets
import time
import uuid

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import pictures, wiki
from .runtime import CHAT_GAP, chat_summary, continue_chat, current_chat, earlier_chats, start_chat
from .const import ACTIVITY_SIGNAL, DOMAIN

TV_SIGNAL = "ha_agent_tv_updated"
TV_APP = "JarvisTV01.Jarvis"
APP_START_SECONDS = 30
ANSWER_SECONDS = 15
MAX_WINDOWS = 4
MAX_POINTS = 240
CURVE_HOURS = 6
NOTE_LENGTH = 400
HEARTBEAT_SECONDS = 20
CALLER_SECONDS = 45  # a phone that has not said hello for this long is no longer shown on the TV
CALLER_VIA = ("direct", "relay", "phone")
AUDIO_QUEUE = 40  # chunks (~85 ms each) a slow TV may lag behind before chunks are dropped
KINDS = ("camera", "value", "note", "picture", "article", "gallery", "chat", "map")
LOOKUP_KINDS = ("picture", "article", "gallery")
MAX_POINTS_SHOWN = 5
MAX_HISTORY = 6
# Devices whose number lives in an attribute: domain -> (value attribute, unit attribute or fixed unit).
VALUE_ATTRIBUTES = {
    "weather": ("temperature", "temperature_unit"),
    "climate": ("current_temperature", "°C"),
    "water_heater": ("current_temperature", "°C"),
}
EARLIER_CHATS = 5
MAP_HOURS = 6
MAP_TRAIL = 400
EVERYONE = ("alle", "familien", "hele familien", "everyone", "all", "family")
CAMERA_SUFFIX = re.compile(r"\s*\b(hd|sd)?\s*stream$", re.IGNORECASE)
PAGE = Path(__file__).parent / "www" / "tv.html"

def _position(state):
    """(latitude, longitude) of a person, tracker or zone, or None when it has none."""
    if state is None:
        return None
    lat, lon = state.attributes.get("latitude"), state.attributes.get("longitude")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        return float(lat), float(lon)
    return None


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def find_people(hass, name):
    """Persons (or trackers) for a map: by name, several with commas or 'og', or 'alle'."""
    persons = list(hass.states.async_all("person"))
    wanted = [w.strip().casefold() for w in re.split(r",|&|\bog\b|\band\b", name) if w.strip()]
    if any(w in EVERYONE for w in wanted):
        found = [s.entity_id for s in persons if _position(s)]
        if not found:
            return None, {"problem": "Nobody in the family shares a position with Home Assistant"}
        return found, None
    found = []
    for want in wanted:
        hits = []
        for pool in (persons, list(hass.states.async_all("device_tracker"))):
            hits = [s for s in pool if want == s.entity_id or want in s.name.casefold()]
            whole = [s for s in hits if want in s.name.casefold().split() or want == s.name.casefold()]
            hits = whole or hits
            if hits:
                break
        if len(hits) != 1:
            return None, {"problem": "Several match" if hits else "No person or tracker by that name",
                          "candidates": [s.name for s in (hits or persons)][:8]}
        if not _position(hits[0]):
            return None, {"problem": f"Home Assistant does not know where {hits[0].name} is right now "
                                     "(no phone sharing a position)"}
        if hits[0].entity_id not in found:
            found.append(hits[0].entity_id)
    return found, None


def device_extras(hass, entity_id):
    """The address and battery sensors of the phone behind a person or tracker, when there are any."""
    extras = {"address": None, "battery": None}
    try:
        state = hass.states.get(entity_id)
        source = state.attributes.get("source") or entity_id
        registry = er.async_get(hass)
        entry = registry.async_get(source)
        if not entry or not entry.device_id:
            return extras
        for sibling in er.async_entries_for_device(registry, entry.device_id):
            if sibling.entity_id.endswith("geocoded_location"):
                extras["address"] = sibling.entity_id
            elif sibling.entity_id.startswith("sensor.") and sibling.entity_id.endswith("battery_level"):
                extras["battery"] = sibling.entity_id
    except Exception:  # noqa: BLE001 - the map works without them
        pass
    return extras


SCREEN_TOOL = {
    "type": "function", "name": "JarvisScreen",
    "description": "Your own screen on the TV. It always shows you (the orb) and up to four windows. "
                   "Give the full list of windows that should be on screen now; [] closes them all, and "
                   "windows left out are closed. Kinds: 'camera' (name = camera name), 'value' (name = a device "
                   "or sensor, shown big with a curve of the last hours, e.g. outdoor temperature), 'note' "
                   "(title + text you write, e.g. a short list or summary), 'picture' (name = a topic; shows a "
                   "picture of it from Wikipedia with 3-5 short points you write; use it when you explain "
                   "something, and set focus to the point you are talking about), 'article' (name = a topic; "
                   "shows the Wikipedia article; highlight = the sentence you read aloud), 'gallery' (name = a "
                   "topic; up to four pictures of it), 'map' (name = a person, e.g. 'Louise', several as 'Louise og Stig', "
                   "or 'alle' for the whole family; a live map of where they are now, with address, battery, distance "
                   "from home and the way they went the last hours; it follows them while it is open). "
                   "Use one picture, article or gallery window alone. "
                   "go='back' shows what was on screen before, go='home' closes everything. "
                   "go='chats' shows the user's five earlier conversations as cards to choose from; "
                   "conversation=N (1 = the newest earlier one, as numbered on the cards) continues that one: it "
                   "is shown and what is said next belongs to it; conversation='new' starts a fresh conversation "
                   "and clears the screen ('start en ny chat/samtale'); conversation=0 goes back to the one from "
                   "before. Reading the screen lists them. "
                   "Leave windows and go out to only read what is shown, what was shown before and which "
                   "cameras exist. When the user moves on to something that has nothing to do with the windows "
                   "on screen, close them (windows=[]) in the same turn; the screen also closes them by itself "
                   "when you answer something else without using it.",
    "parameters": {"type": "object", "properties": {
        "windows": {"type": "array", "items": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(KINDS), "description": "chat shows your conversation "
                     "with the user so far (when asked to show the conversation)"},
            "name": {"type": "string", "description": "Camera or device name; the title for a note; the topic "
                                                      "for picture, article and gallery; the person(s) for map"},
            "text": {"type": "string", "description": "Only for note: the text to show"},
            "points": {"type": "array", "items": {"type": "string"},
                       "description": "Only for picture: 3-5 very short points (max 6 words each)"},
            "focus": {"type": "integer", "description": "Only for picture: the point (1-5) you talk about now"},
            "highlight": {"type": "string", "description": "Only for article: the sentence you read aloud"},
            "image": {"type": "string", "description": "For picture and gallery: an ENGLISH search for a striking, "
                      "illustrative photo or artwork of the topic (e.g. 'sun plasma', 'tokamak reactor interior'), "
                      "not a diagram. Leave out to use Wikipedia's own picture"},
        }, "required": ["kind", "name"]}, "description": "Max 4, in the order to show them"},
        "conversation": {"type": ["integer", "string"], "description": "Continue an earlier conversation by its "
                         "number (1-5) on the cards; 'new' starts a new conversation (when the user asks for a new "
                         "chat, conversation or thread); 0 goes back to the conversation from before"},
        "go": {"type": "string", "enum": ["back", "home", "chats"],
               "description": "Instead of windows: back to what was shown before, or home (only you)"},
    }},
}


MAX_CHAPTERS = 10
MAX_FACTS = 3
MAX_EVENTS = 6
ACTIVE_MAX = 3
PRESENT_TOOL = {
    "type": "function", "name": "JarvisPresent",
    "description": "Tell about a topic on the TV like a short documentary: you plan the whole presentation in ONE "
                   "call, then you talk. Each chapter gets a real picture (searched for you), and/or a big number "
                   "or a timeline, plus up to 3 facts that pop out while you talk. The TV follows your voice: a "
                   "chapter starts when you say its cue, a fact pops out when you say its cue. Use it when asked "
                   "to tell, explain or present something (about 15 seconds of talk per chapter). "
                   "{\"chapter\": n} jumps to chapter n; {\"stop\": true} ends the presentation.",
    "parameters": {"type": "object", "properties": {
        "title": {"type": "string", "description": "The topic, short (e.g. 'Stargate')"},
        "chapters": {"type": "array", "description": "In the order you will tell them; 3-8 for a minute or two",
                     "items": {"type": "object", "properties": {
            "title": {"type": "string", "description": "1-3 words"},
            "cue": {"type": "string", "description": "The first 2-4 words you will say in this chapter, exactly"},
            "image": {"type": "object", "description": "A real photo for the chapter. Prefer one in most chapters",
                      "properties": {
                "search": {"type": "string", "description": "What to search for. For tmdb: the film, series or "
                           "person's title or name. For wikipedia: an ENGLISH search for a striking photo"},
                "source": {"type": "string", "enum": ["tmdb", "wikipedia"],
                           "description": "tmdb for films, series and actors; wikipedia for everything else"},
            }, "required": ["search"]},
            "big": {"type": "object", "description": "One number to show big, e.g. 214 afsnit", "properties": {
                "value": {"type": "string"}, "unit": {"type": "string"}, "label": {"type": "string"}},
                "required": ["value"]},
            "timeline": {"type": "array", "description": "Up to 6 periods or moments, oldest first",
                         "items": {"type": "object", "properties": {
                "from": {"type": "integer", "description": "Year"},
                "to": {"type": "integer", "description": "End year for a period; leave out for a moment"},
                "label": {"type": "string", "description": "1-3 words"}}, "required": ["from", "label"]}},
            "facts": {"type": "array", "description": "Up to 3 short facts", "items": {"type": "object", "properties": {
                "value": {"type": "string", "description": "Short, e.g. '6,5 m' or '1994'"},
                "label": {"type": "string", "description": "Max 10 words"},
                "cue": {"type": "string", "description": "A WORD (not a number) you say exactly when you mention "
                                                         "this fact"}}, "required": ["value", "label", "cue"]}},
        }, "required": ["title", "cue"]}},
        "chapter": {"type": "integer", "description": "Instead of a new plan: jump to this chapter (1 = first)"},
        "stop": {"type": "boolean", "description": "End the presentation"},
    }},
}
HOW_TO_PRESENT = ("The plan is on the TV. Now tell it in one go, chapter by chapter in this order. Start each "
                  "chapter with exactly its cue words, and say each fact's cue word when you mention it. "
                  "About 15 seconds per chapter. Do not read the facts as a list; weave them into what you say. "
                  "A fact only appears on the TV when you say its cue or its value, so put only facts you will say.")


THOUGHT_SECONDS = 30
LOOKUP_THOUGHTS = {"article": "Wikipedia", "gallery": "Wikipedia", "picture": "Wikipedia"}


def tool_thoughts(name, arguments):
    """The thought bubbles one tool call gives on the TV: (kind, text, source). Only lookups, not switching things."""
    if not isinstance(arguments, dict):
        return []
    named = _text(arguments.get("name"), 60)
    if name == "JarvisPresent" and isinstance(arguments.get("chapters"), list):
        titles = [_text(c.get("title"), 30) for c in arguments["chapters"] if isinstance(c, dict) and c.get("title")]
        if titles:
            return [("Planlægger", f"Lægger en plan i {len(titles)} kapitler: " + " → ".join(titles[:5]), None)]
    if name == "JarvisScreen" and isinstance(arguments.get("windows"), list):
        found = []
        for window in arguments["windows"][:4]:
            if not isinstance(window, dict):
                continue
            what = _text(window.get("name"), 60)
            if window.get("kind") in LOOKUP_THOUGHTS and what:
                found.append(("Wikipedia", f"Slår {what} op på Wikipedia", "wikipedia.org"))
            elif window.get("kind") == "camera" and what:
                found.append(("Kamera", f"Finder kameraet {what}", None))
            elif window.get("kind") == "value" and what:
                found.append(("Huset", f"Henter {what}", "Home Assistant"))
        return found
    if name == "JarvisHistory" and named:
        return [("Historik", f"Ser på hvordan {named} har ændret sig", "Home Assistant")]
    if name == "JarvisLogbook":
        return [("Logbog", "Læser logbogen" + (f" for {named}" if named else ""), "Home Assistant")]
    if name == "JarvisAutomations":
        search = _text(arguments.get("search"), 40)
        return [("Automationer", "Gennemgår automationerne" + (f" om {search}" if search else ""), "Home Assistant")]
    if name == "JarvisFinance":
        return [("Økonomi", "Ser på økonomien", "Home Assistant")]  # never what was asked: the TV is in the living room
    if name == "GetLiveContext":
        return [("Huset", "Tjekker hvordan huset står til lige nu", "Home Assistant")]
    return []


async def with_thoughts(hass, name, arguments, run):
    """Run one tool call while its thought bubbles are on the TV."""
    canvas = _canvas(hass)
    try:
        asked = json.loads(arguments or "{}")
    except (TypeError, ValueError):
        asked = None
    made = [canvas.think(*t) for t in tool_thoughts(name, asked)] if canvas else []
    try:
        return await run()
    finally:
        for thought in made:
            canvas.thought_done(thought)


def _text(value, length):
    return " ".join(str(value or "").split())[:length]


def _year(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and -5000 <= value <= 2200 else None


def clean_presentation(arguments):
    """The plan Jarvis sent, trimmed to what the TV can show, or an error."""
    chapters = []
    for asked in (arguments.get("chapters") or [])[:MAX_CHAPTERS]:
        if not isinstance(asked, dict) or not _text(asked.get("title"), 40):
            continue
        chapter = {"title": _text(asked["title"], 40), "cue": _text(asked.get("cue"), 60),
                   "image": None, "search": None, "big": None, "timeline": [], "facts": []}
        image = asked.get("image")
        if isinstance(image, dict) and _text(image.get("search"), 100):
            source = image.get("source") if image.get("source") in ("tmdb", "wikipedia") else "wikipedia"
            chapter["search"] = {"search": _text(image["search"], 100), "source": source}
        big = asked.get("big")
        if isinstance(big, dict) and _text(big.get("value"), 14):
            chapter["big"] = {"value": _text(big["value"], 14), "unit": _text(big.get("unit"), 16),
                              "label": _text(big.get("label"), 60)}
        for event in (asked.get("timeline") or [])[:MAX_EVENTS]:
            if isinstance(event, dict) and _year(event.get("from")) is not None and _text(event.get("label"), 30):
                end = _year(event.get("to"))
                chapter["timeline"].append({"from": event["from"], "to": end if end and end > event["from"] else None,
                                            "label": _text(event["label"], 30)})
        for fact in (asked.get("facts") or [])[:MAX_FACTS]:
            if isinstance(fact, dict) and _text(fact.get("value"), 16) and _text(fact.get("label"), 90):
                chapter["facts"].append({"value": _text(fact["value"], 16), "label": _text(fact["label"], 90),
                                         "cue": _text(fact.get("cue"), 40)})
        chapters.append(chapter)
    if not chapters:
        return None, {"error": "Give at least one chapter with a title and a cue"}
    return {"title": _text(arguments.get("title"), 60) or chapters[0]["title"], "chapters": chapters}, None


def camera_groups(hass):
    """Cameras by their plain name: 'Stald HD Stream' and 'Stald SD Stream' become 'Stald'."""
    groups = {}
    for state in hass.states.async_all("camera"):
        name = CAMERA_SUFFIX.sub("", state.name).strip() or state.name
        quality = "sd" if re.search(r"\bsd\b", state.name, re.IGNORECASE) else "hd"
        groups.setdefault(name, {})[quality] = state.entity_id
    return groups


def pick_camera(groups, wanted):
    wanted = wanted.strip().casefold()
    exact = [name for name in groups if name.casefold() == wanted]
    if exact:
        return exact[0], None
    close = [name for name in groups if wanted in name.casefold() or name.casefold() in wanted]
    if len(close) == 1:
        return close[0], None
    return None, close


def value_of(state):
    """The number a value window shows for a state, and its unit."""
    if state is None:
        return None, None
    attribute, unit = VALUE_ATTRIBUTES.get(state.domain, (None, None))
    if attribute:
        unit = state.attributes.get(unit, unit) if unit and not unit.startswith("°") else unit
        return state.attributes.get(attribute), unit
    return state.state, state.attributes.get("unit_of_measurement")


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


KIND_WORDS = {
    "map": ("kort", "hvor er", "placering", "afstand", "hjemmefra", "langt"),
    "camera": ("kamera", "billede", "video"),
    "value": ("grad", "temperatur", "kurve", "graf"),
}


def windows_related(text, windows):
    """Whether a question and its answer are about what is on screen (its name, or words for its kind)."""
    text = text.casefold()
    for window in windows:
        names = [w for w in str(window.get("name") or "").casefold().replace(",", " ").split()
                 if len(w) >= 3 and w not in ("og", "and", "alle")]
        if any(n in text for n in names) or any(w in text for w in KIND_WORDS.get(window.get("kind"), ())):
            return True
        if window.get("kind") in ("picture", "article", "gallery", "note"):
            words = [w for w in str(window.get("name") or "").casefold().split() if len(w) >= 4]
            if any(w in text for w in words):
                return True
    return False


class TvCanvas:
    """What Jarvis has put on the TV, and the secret the TV page uses."""

    def __init__(self, hass):
        self.hass = hass
        self.windows = []
        self.key = None
        self.find_exposed = None
        self._store = Store(hass, 1, f"{DOMAIN}.tv")
        self._unwatch = None
        self.listeners = 0  # open TV pages
        self.listening = asyncio.Event()
        self.pending_call = None
        self.history = []  # earlier screens, oldest first
        self.presentation = None
        self.is_exposed = None
        self.thoughts = []  # what Jarvis is looking up right now, newest last
        self.callers = {}  # user id -> phone talking through the TV: name, via, net, at
        self.audio_listeners = set()  # queues of TV pages that play voice relayed through Home Assistant
        self.screen_used_at = None  # when Jarvis last used his screen or presentation tool
        self._turn = None  # the question being answered now: text, started, done

    async def load(self):
        saved = await self._store.async_load() or {}
        self.key = saved.get("key")
        if not self.key:
            self.key = secrets.token_urlsafe(24)
            await self._store.async_save({"key": self.key})

    async def _resolve(self, wanted, groups):
        """One asked-for window to what will be shown, or a problem to report back."""
        if isinstance(wanted, str):
            wanted = {"kind": "camera", "name": wanted}
        if isinstance(wanted, dict) and wanted.get("kind") == "chat":
            wanted = dict(wanted, name=wanted.get("name") or "Samtale")
        if not isinstance(wanted, dict) or wanted.get("kind") not in KINDS or not str(wanted.get("name") or "").strip():
            return None, {"asked": wanted, "problem": f"Each window needs kind ({', '.join(KINDS)}) and name"}
        kind, name = wanted["kind"], str(wanted["name"]).strip()
        if kind == "chat":
            return {"kind": "chat", "name": "Samtale"}, None
        if kind == "camera":
            found, candidates = pick_camera(groups, name)
            if found is None:
                return None, {"asked": name, "candidates": candidates or sorted(groups)}
            return {"kind": "camera", "name": found}, None
        if kind in LOOKUP_KINDS:
            page = await wiki.lookup(self.hass, name, pictures=kind == "gallery")
            if not page:
                return None, {"asked": name, "problem": "Found nothing on Wikipedia for that topic"}
            search = str(wanted.get("image") or "").strip()[:100]
            if search and kind in ("picture", "gallery"):
                found = await wiki.pictures_of(self.hass, search, 1 if kind == "picture" else wiki.MAX_IMAGES)
                if found:
                    page = dict(page, image=found[0]["src"], images=found)
            window = {"kind": kind, "name": page["title"] or name, "topic": name, "page": page}
            if kind == "picture":
                points = [str(p).strip()[:60] for p in (wanted.get("points") or []) if str(p).strip()]
                window["points"] = points[:MAX_POINTS_SHOWN]
                window["focus"] = wanted.get("focus") if isinstance(wanted.get("focus"), int) else None
            if kind == "article":
                window["highlight"] = str(wanted.get("highlight") or "").strip()[:300]
            if kind == "gallery" and not page.get("images"):
                if not page.get("image"):
                    return None, {"asked": name, "problem": "Wikipedia has no pictures for that topic"}
                page = dict(page, images=[{"src": page["image"], "caption": page["title"]}])
                window["page"] = page
            return window, None
        if kind == "map":
            found, problem = find_people(self.hass, name)
            if problem:
                return None, dict(problem, asked=name)
            names = [self.hass.states.get(e).name.split()[0] for e in found]
            title = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " og " + names[-1]
            window = {"kind": "map", "name": title, "entities": found,
                      "extras": {e: device_extras(self.hass, e) for e in found}}
            window["trails"] = {e: await self._trail(e) for e in found}
            return window, None
        if kind == "note":
            text = str(wanted.get("text") or "").strip()[:NOTE_LENGTH]
            return {"kind": "note", "name": name[:60], "text": text}, None
        matches = self.find_exposed(self.hass, name) if self.find_exposed else []
        if len(matches) != 1:
            names = [self.hass.states.get(e).name for e in matches[:8] if self.hass.states.get(e)]
            return None, {"asked": name, "problem": "Several devices match" if matches else "No device Jarvis can see",
                          "candidates": names}
        return {"kind": "value", "name": self.hass.states.get(matches[0]).name, "entity_id": matches[0]}, None

    async def set_windows(self, asked):
        if not isinstance(asked, list) or len(asked) > MAX_WINDOWS:
            return {"error": f"Give a list of at most {MAX_WINDOWS} windows"}
        groups = camera_groups(self.hass)
        chosen, problems = [], []
        for wanted in asked:
            window, problem = await self._resolve(wanted, groups)
            if problem:
                problems.append(problem)
            elif all((w["kind"], w["name"]) != (window["kind"], window["name"]) for w in chosen):
                chosen.append(window)
        if problems:
            return {"error": "Some windows could not be shown; nothing changed", "problems": problems}
        for window in chosen:
            old_map = next((w for w in self.windows if w["kind"] == "map" and w["name"] == window["name"]), None)
            if window["kind"] == "map" and old_map:
                window["trails"] = old_map["trails"]
            old = next((w for w in self.windows if w.get("entity_id") and w.get("entity_id") == window.get("entity_id")), None)
            if window["kind"] == "value":
                window["points"] = old["points"] if old else await self._curve(window["entity_id"])
        self._remember()
        self.windows = chosen
        self.presentation = None
        self._watch()
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return self.describe()

    def screen_used(self):
        self.screen_used_at = dt_util.utcnow()

    def follow_activity(self, activity):
        """Windows go when the talk moves on: a question answered without the screen, about something else."""
        question = str(activity.get("question") or "").strip()
        thinking = activity.get("live") == "thinking" or activity.get("state") == "thinking"
        if thinking and question and (not self._turn or self._turn["question"] != question):
            self._turn = {"question": question, "started": dt_util.utcnow(), "done": False}
            return
        answer = str(activity.get("answer") or "")
        turn = self._turn
        if (not turn or turn["done"] or question != turn["question"] or not answer
                or activity.get("live", "idle") != "idle"):
            return
        turn["done"] = True
        if self.screen_used_at and self.screen_used_at >= turn["started"]:
            return
        text = question + " " + answer
        presentation = getattr(self, "presentation", None)
        if presentation:
            shown = [{"kind": "note", "name": presentation.get("title")}] + [
                {"kind": "note", "name": c.get("title")} for c in presentation.get("chapters", [])]
            if not windows_related(text, shown):
                self.presentation = None
                async_dispatcher_send(self.hass, TV_SIGNAL)
            return
        if not self.windows or windows_related(text, self.windows):
            return
        self._remember()
        self.windows = []
        self._watch()
        async_dispatcher_send(self.hass, TV_SIGNAL)

    def _remember(self):
        """Keep what is on screen now, so Jarvis (or the remote) can go back to it."""
        if not self.windows:
            return
        current = [(w["kind"], w["name"]) for w in self.windows]
        self.history = [h for h in self.history if [(w["kind"], w["name"]) for w in h] != current]
        self.history = (self.history + [self.windows])[-MAX_HISTORY:]

    # --- Conversations: the one now, and earlier ones the user can open again ---

    def _chats(self):
        """(the conversation now or None, earlier ones, the last used first)."""
        runtime = _runtime(self.hass)
        chats = list(getattr(runtime, "chats", []) or [])
        return current_chat(chats), earlier_chats(chats)[:EARLIER_CHATS]

    def _set_chats(self, chats):
        runtime = _runtime(self.hass)
        runtime.chats = chats
        store = getattr(runtime, "chat_store", None)
        if store is not None:
            store.async_delay_save(lambda: {"chats": runtime.chats}, 2)

    def show_chats(self, open_list=True):
        self.chat_picker = open_list
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return self.describe()

    def open_chat(self, which):
        """which: a number on the cards (1-5) or a conversation id to continue it, "new" for a fresh one,
        or 0 to go back to the conversation from before an earlier one was opened."""
        runtime = _runtime(self.hass)
        chats = list(getattr(runtime, "chats", []) or [])
        current, earlier = self._chats()
        note = None
        if isinstance(which, str) and which.strip().isdigit():
            which = int(which.strip())
        if which in ("new", "ny"):
            turn = getattr(self, "_turn", None)
            chats, _ = start_chat(chats, asked_by=turn["question"] if turn and not turn["done"] else None)
            self._chat_before = None
            note = ("A new conversation has started and the screen is cleared. What was said before in this "
                    "session belongs to the old one: do not refer to it unless the user asks.")
        else:
            if which in (0, "current"):
                chosen = getattr(self, "_chat_before", None)
                if not chosen or not any(c["id"] == chosen for c in chats):
                    self.chat_picker = False
                    async_dispatcher_send(self.hass, TV_SIGNAL)
                    return self.describe()
            elif isinstance(which, int) and not isinstance(which, bool) and 1 <= which <= len(earlier):
                chosen = earlier[which - 1]["id"]
            elif isinstance(which, str) and any(c["id"] == which for c in earlier):
                chosen = which
            else:
                return {"error": f"There are {len(earlier)} earlier conversations"}
            self._chat_before = None if which in (0, "current") else (current["id"] if current else None)
            chats = continue_chat(chats, chosen)
            if which not in (0, "current"):
                note = ("This earlier conversation goes on now: what the user says next belongs to it. Its "
                        "exchanges so far are under conversation_shown; carry on from them.")
        self._set_chats(chats)
        self.chat_picker = False
        self.presentation = None
        if self.windows:
            self._remember()
            self.windows = []
            self._watch()
        async_dispatcher_send(self.hass, TV_SIGNAL)
        result = self.describe()
        if note:
            result["note"] = note
        return result

    def _shown_chat(self):
        """The conversation on the home screen (the one going on), whether it was opened again, and the earlier ones."""
        current, earlier = self._chats()
        reopened = bool(current and current.get("continued"))
        return current, reopened, earlier

    def go(self, where):
        """Back to the screen before, home (only the orb), or to one remembered screen by number."""
        if getattr(self, "chat_picker", False) and where in ("back", "home"):
            return self.show_chats(False)
        if where == "chats":
            return self.show_chats(True)
        if isinstance(where, str) and where.startswith("chat:"):
            return self.open_chat(where[5:])
        if getattr(self, "presentation", None):
            self.presentation = None
            if where in ("back", "home"):
                async_dispatcher_send(self.hass, TV_SIGNAL)
                return self.describe()
        if where == "home":
            self._remember()
            self.windows = []
        else:
            index = len(self.history) - 1 if where == "back" else where
            if not isinstance(index, int) or not 0 <= index < len(self.history):
                return {"error": "Nothing to go back to"}
            chosen = self.history.pop(index)
            self._remember()
            self.windows = chosen
        self._watch()
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return self.describe()

    # --- Presentations: Jarvis tells about a topic, chapter by chapter, and the TV follows his voice ---

    def present(self, plan, tmdb_key=None):
        """Show a new presentation at once; its pictures are looked up in the background."""
        self.presentation = dict(plan, id=uuid.uuid4().hex[:12], jump=None, started=dt_util.utcnow().isoformat())
        for chapter in self.presentation["chapters"]:
            chapter["loading"] = bool(chapter["search"])
        async_dispatcher_send(self.hass, TV_SIGNAL)
        self.hass.async_create_task(self._find_pictures(self.presentation, tmdb_key))
        return {"presenting": self.presentation["title"],
                "chapters": [c["title"] for c in self.presentation["chapters"]], "how": HOW_TO_PRESENT}

    def think(self, kind, text, source=None):
        """A thought bubble on the TV: one thing Jarvis is looking up. Returns it, to finish later."""
        thought = {"id": uuid.uuid4().hex[:8], "kind": _text(kind, 20), "text": _text(text, 120),
                   "source": _text(source, 40) or None, "image": None, "done": False, "at": time.monotonic()}
        self.thoughts = [t for t in getattr(self, "thoughts", []) if time.monotonic() - t["at"] < THOUGHT_SECONDS][-11:] + [thought]
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return thought

    def thought_done(self, thought, image=None):
        thought["done"] = True
        if image:
            thought["image"] = image
        async_dispatcher_send(self.hass, TV_SIGNAL)

    async def _find_pictures(self, presentation, tmdb_key):
        async def one(chapter):
            asked = chapter["search"]
            if not asked:
                return
            thought = self.think("Billeder", f"Leder efter et billede af {asked['search']}",
                                 "TMDB" if asked["source"] == "tmdb" and tmdb_key else "Wikimedia")
            try:
                chapter["image"] = await pictures.find(self.hass, asked["search"], asked["source"], tmdb_key)
            finally:
                self.thought_done(thought, (chapter.get("image") or {}).get("src"))
            chapter["loading"] = False
            if self.presentation is presentation:
                async_dispatcher_send(self.hass, TV_SIGNAL)
        await asyncio.gather(*(one(c) for c in presentation["chapters"]), return_exceptions=True)
        for chapter in presentation["chapters"]:
            chapter["loading"] = False

    def jump(self, chapter):
        if not self.presentation:
            return {"error": "Nothing is being presented"}
        count = len(self.presentation["chapters"])
        if not isinstance(chapter, int) or isinstance(chapter, bool) or not 1 <= chapter <= count:
            return {"error": f"Chapters are 1-{count}"}
        seq = (self.presentation.get("jump") or {}).get("seq", 0) + 1
        self.presentation["jump"] = {"to": chapter - 1, "seq": seq}
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return {"showing_chapter": chapter, "title": self.presentation["chapters"][chapter - 1]["title"]}

    def looking_up(self):
        """Jarvis looks something up for a new question: a presentation from an earlier question is cleared
        at once, so the thinking view, not the old slides, is on while he works."""
        presentation, turn = getattr(self, "presentation", None), getattr(self, "_turn", None)
        if not presentation or not turn or turn.get("done"):
            return
        started = presentation.get("started")
        if started and started >= turn["started"].isoformat():
            return
        self.presentation = None
        async_dispatcher_send(self.hass, TV_SIGNAL)

    def stop_presenting(self):
        self.presentation = None
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return self.describe()

    def active(self):
        """What plays in the house right now (music, TV sound), for the small list on the TV."""
        if not self.is_exposed:
            return []
        found = []
        for state in self.hass.states.async_all("media_player"):
            if state.state != "playing" or not self.is_exposed(state.entity_id):
                continue
            attributes = state.attributes
            app = attributes.get("app_name") or attributes.get("source") or ""
            detail = attributes.get("media_playlist") or attributes.get("media_title") or ""
            artist = attributes.get("media_artist")
            if artist and attributes.get("media_title") and not attributes.get("media_playlist"):
                detail = f"{attributes['media_title']} · {artist}"
            found.append({"kind": "media", "app": str(app)[:30], "where": state.name[:30], "detail": str(detail)[:60]})
        return found[:ACTIVE_MAX]

    async def _curve(self, entity_id):
        try:
            from homeassistant.components.recorder import get_instance, history

            start = dt_util.utcnow() - timedelta(hours=CURVE_HOURS)
            from_attribute = entity_id.split(".")[0] in VALUE_ATTRIBUTES
            # A number in an attribute changes without the state changing, so read every row then.
            found = await get_instance(self.hass).async_add_executor_job(
                history.get_significant_states, self.hass, start, None, [entity_id], None, True,
                not from_attribute, False, not from_attribute)
        except Exception:  # noqa: BLE001 - no curve is fine; the value still shows
            return []
        points = [[s.last_updated.timestamp(), _number(value_of(s)[0])] for s in found.get(entity_id, [])]
        return [p for p in points if p[1] is not None][-MAX_POINTS:]

    async def _trail(self, entity_id):
        """Where someone went the last hours: [time, latitude, longitude], oldest first."""
        try:
            from homeassistant.components.recorder import get_instance, history

            start = dt_util.utcnow() - timedelta(hours=MAP_HOURS)
            found = await get_instance(self.hass).async_add_executor_job(
                history.get_significant_states, self.hass, start, None, [entity_id], None, True, False, False, False)
        except Exception:  # noqa: BLE001 - no trail is fine; the position still shows
            return []
        trail = []
        for state in found.get(entity_id, []):
            point = _position(state)
            if point and (not trail or trail[-1][1:] != list(point)):
                trail.append([state.last_updated.timestamp(), point[0], point[1]])
        return trail[-MAP_TRAIL:]

    def _place(self, window, entity_id):
        """One person on a map window, as the TV shows it."""
        state = self.hass.states.get(entity_id)
        point = _position(state)
        if point is None:
            return None
        attributes = state.attributes
        where = {"home": "Hjemme", "not_home": ""}.get(state.state, state.state)
        place = {"id": entity_id, "name": state.name.split()[0], "lat": point[0], "lon": point[1],
                 "accuracy": attributes.get("gps_accuracy"), "where": where,
                 "updated": state.last_updated.timestamp(), "since": state.last_changed.timestamp(),
                 "trail": window.get("trails", {}).get(entity_id, [])}
        extras = window.get("extras", {}).get(entity_id, {})
        for key in ("address", "battery"):
            extra = self.hass.states.get(extras[key]) if extras.get(key) else None
            if extra is not None and extra.state not in ("unknown", "unavailable"):
                place[key] = extra.state
        home = _position(self.hass.states.get("zone.home"))
        if home:
            place["km_from_home"] = round(distance_km(home, point), 1)
        return place

    def _watch(self):
        if self._unwatch:
            self._unwatch()
            self._unwatch = None
        watched = [w["entity_id"] for w in self.windows if w["kind"] == "value"]
        for window in self.windows:
            if window["kind"] == "map":
                watched += window["entities"]
                watched += [e for extras in window["extras"].values() for e in extras.values() if e]
        if not watched:
            return

        @callback
        def changed(event):
            state = event.data.get("new_state")
            value = _number(value_of(state)[0])
            for window in self.windows:
                if window.get("entity_id") == event.data["entity_id"] and value is not None:
                    window["points"] = (window["points"] + [[dt_util.utcnow().timestamp(), value]])[-MAX_POINTS:]
                if window["kind"] == "map" and event.data["entity_id"] in window["entities"]:
                    point = _position(state)
                    trail = window["trails"].setdefault(event.data["entity_id"], [])
                    if point and (not trail or trail[-1][1:] != list(point)):
                        trail.append([dt_util.utcnow().timestamp(), point[0], point[1]])
                        del trail[:-MAP_TRAIL]
            async_dispatcher_send(self.hass, TV_SIGNAL)

        self._unwatch = async_track_state_change_event(self.hass, watched, changed)

    # --- Voice on the TV: the phone keeps the conversation and sends Jarvis' voice to the TV page ---

    def caller_seen(self, user_id, name, via, net):
        """A phone in a TV call said hello: show who it is and how its voice reaches the TV."""
        callers = getattr(self, "callers", None)
        if callers is None:
            callers = self.callers = {}
        before = callers.get(user_id)
        now = {"name": _text(name, 30) or "Ukendt", "via": via if via in CALLER_VIA else "phone",
               "net": _text(net, 20), "at": time.monotonic()}
        callers[user_id] = now
        if not before or any(before[k] != now[k] for k in ("name", "via", "net"))                 or time.monotonic() - before["at"] > CALLER_SECONDS:
            async_dispatcher_send(self.hass, TV_SIGNAL)

    def caller_left(self, user_id):
        if getattr(self, "callers", {}).pop(user_id, None):
            async_dispatcher_send(self.hass, TV_SIGNAL)

    def relay_audio(self, sender, rate, pcm):
        """Voice a phone could not send straight to the TV: pass it on to every TV page."""
        chunk = json.dumps({"s": sender, "r": rate, "p": pcm})
        for queue in list(getattr(self, "audio_listeners", ())):
            if queue.qsize() < AUDIO_QUEUE:
                queue.put_nowait(chunk)

    def listener_joined(self):
        self.listeners += 1
        self.listening.set()

    def listener_left(self):
        self.listeners = max(0, self.listeners - 1)
        if not self.listeners:
            self.listening.clear()

    async def wait_for_screen(self, seconds):
        try:
            await asyncio.wait_for(self.listening.wait(), seconds)
            return True
        except asyncio.TimeoutError:
            return False

    async def call(self, sdp):
        """Hand the phone's offer to the TV page and wait for its answer."""
        call_id = uuid.uuid4().hex
        future = self.hass.loop.create_future()
        self.pending_call = {"id": call_id, "sdp": sdp, "future": future}
        async_dispatcher_send(self.hass, TV_SIGNAL)
        try:
            return await asyncio.wait_for(future, ANSWER_SECONDS)
        finally:
            if self.pending_call and self.pending_call["id"] == call_id:
                self.pending_call = None
                async_dispatcher_send(self.hass, TV_SIGNAL)

    def answer(self, call_id, sdp):
        call = self.pending_call
        if not call or call["id"] != call_id or call["future"].done():
            return False
        call["future"].set_result(sdp)
        return True

    def describe(self):
        groups = camera_groups(self.hass)
        presentation = getattr(self, "presentation", None)
        return {"on_screen": [{k: w[k] for k in ("kind", "name") } for w in self.windows],
                "presenting": presentation and {"title": presentation["title"],
                                                "chapters": [c["title"] for c in presentation["chapters"]]},
                "shown_before": [", ".join(w["name"] for w in h) for h in self.history],
                "cameras": sorted(groups),
                "earlier_conversations": [f"{i + 1}. {chat_summary(c)['title']}" for i, c in enumerate(self._chats()[1])],
                "conversation_shown": (lambda shown: shown[0] and dict(
                    title=chat_summary(shown[0])["title"], earlier=shown[1],
                    exchanges=[{k: e.get(k) for k in ("question", "answer")} for e in shown[0]["exchanges"][-6:]]))(self._shown_chat()),
                "choosing_conversation": getattr(self, "chat_picker", False),
                "offline_cameras": sorted(n for n, q in groups.items()
                                          if all(self.hass.states.get(e).state == "unavailable" for e in q.values()))}

    def snapshot(self, runtime):
        groups = camera_groups(self.hass)
        cameras = sum(1 for w in self.windows if w["kind"] == "camera")
        quality = "hd" if cameras <= 2 else "sd"
        shown = []
        for window in self.windows:
            item = {"kind": window["kind"], "title": window["name"], "id": f"{window['kind']}:{window['name']}"}
            if window["kind"] == "camera":
                options = groups.get(window["name"], {})
                entity_id = options.get(quality) or next(iter(options.values()), None)
                state = entity_id and self.hass.states.get(entity_id)
                if not state:
                    continue
                token = state.attributes.get("access_token")
                item.update(id=f"camera:{entity_id}", online=state.state != "unavailable",
                            stream=f"/api/camera_proxy_stream/{entity_id}?token={token}",
                            still=f"/api/camera_proxy/{entity_id}?token={token}")
            elif window["kind"] == "value":
                value, unit = value_of(self.hass.states.get(window["entity_id"]))
                item.update(value=value if value is not None else "unavailable", unit=unit,
                            points=window.get("points", []))
            elif window["kind"] == "map":
                item["people"] = [p for p in (self._place(window, e) for e in window["entities"]) if p]
                home = _position(self.hass.states.get("zone.home"))
                item["home"] = list(home) if home else None
            elif window["kind"] in LOOKUP_KINDS:
                item.update(page=window["page"], points=window.get("points", []), focus=window.get("focus"),
                            highlight=window.get("highlight", ""))
            else:
                item["text"] = window.get("text", "")
            shown.append(item)
        activity = dict(runtime.activity) if runtime else {}
        result = {"conversation": {"state": activity.pop("state", "idle"), "attributes": activity},
                  "windows": shown,
                  "exchanges": list(getattr(runtime, "exchanges", []) if runtime else []),
                  "history": [{"kind": h[0]["kind"], "title": ", ".join(w["name"] for w in h),
                               "image": (h[0].get("page") or {}).get("image")} for h in self.history]}
        presentation = getattr(self, "presentation", None)
        if presentation:
            result["presentation"] = {k: presentation[k] for k in ("id", "title", "jump")}
            result["presentation"]["chapters"] = [{k: v for k, v in c.items() if k != "search"}
                                                  for c in presentation["chapters"]]
        result["active"] = self.active() if getattr(self, "is_exposed", None) else []
        shown, earlier_open, earlier = self._shown_chat()
        result["chat"] = shown and dict(chat_summary(shown), old=earlier_open, exchanges=shown["exchanges"],
                                        skip=shown.get("skip"))
        result["chats"] = [chat_summary(c) for c in earlier]
        result["chat_picker"] = getattr(self, "chat_picker", False)
        result["callers"] = [{k: c[k] for k in ("name", "via", "net")} for c in getattr(self, "callers", {}).values()
                             if time.monotonic() - c["at"] < CALLER_SECONDS]
        now = time.monotonic()
        result["thoughts"] = [{k: t[k] for k in ("id", "kind", "text", "source", "image", "done")}
                              for t in getattr(self, "thoughts", []) if now - t["at"] < THOUGHT_SECONDS]
        call = self.pending_call
        if call:
            result["call"] = {"id": call["id"], "sdp": call["sdp"]}
        return result


def _canvas(hass):
    return hass.data.get(DOMAIN + "_tv")


def _runtime(hass):
    runtimes = list(hass.data.get(DOMAIN, {}).values())
    return runtimes[0] if len(runtimes) == 1 else None


def _allowed(hass, request):
    canvas = _canvas(hass)
    key = request.query.get("key", "")
    return bool(canvas and canvas.key and secrets.compare_digest(key, canvas.key))


class TvPageView(HomeAssistantView):
    url = "/api/ha_agent/tv"
    name = "api:ha_agent:tv"
    requires_auth = False

    async def get(self, request):
        hass = request.app["hass"]
        if not _allowed(hass, request):
            return web.Response(status=403, text="Wrong or missing key")
        html = await hass.async_add_executor_job(PAGE.read_text, "utf-8")
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


class TvEventsView(HomeAssistantView):
    url = "/api/ha_agent/tv/events"
    name = "api:ha_agent:tv:events"
    requires_auth = False

    async def get(self, request):
        hass = request.app["hass"]
        if not _allowed(hass, request):
            return web.Response(status=403, text="Wrong or missing key")
        response = web.StreamResponse(headers={
            "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        await response.prepare(request)
        changed = asyncio.Event()

        @callback
        def wake(*_):
            changed.set()

        unsubscribe = [async_dispatcher_connect(hass, TV_SIGNAL, wake)]
        canvas = _canvas(hass)
        canvas.listener_joined()
        unsubscribe.append(canvas.listener_left)
        runtime = _runtime(hass)
        if runtime:
            unsubscribe.append(async_dispatcher_connect(hass, ACTIVITY_SIGNAL + runtime.entry.entry_id, wake))
        try:
            while True:
                snapshot = _canvas(hass).snapshot(_runtime(hass))
                await response.write(f"data: {json.dumps(snapshot, default=str)}\n\n".encode())
                changed.clear()
                try:
                    await asyncio.wait_for(changed.wait(), HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    pass
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            for stop in unsubscribe:
                stop()
        return response


class TvGoView(HomeAssistantView):
    """The TV remote: back, home, or one of the earlier screens."""
    url = "/api/ha_agent/tv/go"
    name = "api:ha_agent:tv:go"
    requires_auth = False

    async def post(self, request):
        hass = request.app["hass"]
        if not _allowed(hass, request):
            return web.Response(status=403, text="Wrong or missing key")
        try:
            where = (await request.json())["to"]
        except (ValueError, KeyError, TypeError):
            return web.Response(status=400, text="Expected to")
        chat = isinstance(where, str) and (where == "chats" or where.startswith("chat:"))
        if where not in ("back", "home") and not chat and (not isinstance(where, int) or isinstance(where, bool)):
            return web.Response(status=400, text="to is back, home, chats, chat:<id> or a number")
        result = _canvas(hass).go(where)
        return web.Response(status=404 if "error" in result else 200)


class TvAudioView(HomeAssistantView):
    """Relayed voice for the TV page, when a phone cannot reach the TV directly (e.g. on mobile data)."""
    url = "/api/ha_agent/tv/audio"
    name = "api:ha_agent:tv:audio"
    requires_auth = False

    async def get(self, request):
        hass = request.app["hass"]
        if not _allowed(hass, request):
            return web.Response(status=403, text="Wrong or missing key")
        response = web.StreamResponse(headers={
            "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        await response.prepare(request)
        queue = asyncio.Queue()
        canvas = _canvas(hass)
        canvas.audio_listeners.add(queue)
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(queue.get(), HEARTBEAT_SECONDS)
                    await response.write(f"data: {chunk}\n\n".encode())
                except asyncio.TimeoutError:
                    await response.write(b": still here\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            canvas.audio_listeners.discard(queue)
        return response


class TvAnswerView(HomeAssistantView):
    url = "/api/ha_agent/tv/answer"
    name = "api:ha_agent:tv:answer"
    requires_auth = False

    async def post(self, request):
        hass = request.app["hass"]
        if not _allowed(hass, request):
            return web.Response(status=403, text="Wrong or missing key")
        try:
            body = await request.json()
            accepted = _canvas(hass).answer(str(body["id"]), str(body["sdp"]))
        except (ValueError, KeyError, TypeError):
            return web.Response(status=400, text="Expected id and sdp")
        return web.Response(status=200 if accepted else 404)


async def _start_app(hass, media_player, app):
    """Turn the TV on and open the Jarvis app on it; best effort."""
    state = hass.states.get(media_player)
    if state is None:
        return
    try:
        if state.state in ("off", "unavailable", "standby"):
            await hass.services.async_call("media_player", "turn_on", {"entity_id": media_player}, blocking=True)
            await asyncio.sleep(8)
        await hass.services.async_call("media_player", "play_media", {
            "entity_id": media_player, "media_content_type": "app", "media_content_id": app}, blocking=True)
    except Exception:  # noqa: BLE001 - the wait below says whether it worked
        pass


@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/tv/call",
    vol.Required("sdp"): str,
    vol.Optional("media_player"): str,
    vol.Optional("app"): str,
})
@websocket_api.async_response
async def ws_call(hass, connection, msg):
    canvas = _canvas(hass)
    if not canvas:
        connection.send_error(msg["id"], "tv_off", "The TV canvas is not running")
        return
    if not canvas.listeners and msg.get("media_player"):
        await _start_app(hass, msg["media_player"], msg.get("app") or TV_APP)
    if not await canvas.wait_for_screen(APP_START_SECONDS):
        connection.send_error(msg["id"], "tv_off", "The Jarvis app is not open on the TV")
        return
    try:
        sdp = await canvas.call(msg["sdp"])
    except asyncio.TimeoutError:
        connection.send_error(msg["id"], "tv_no_answer", "The TV did not answer")
        return
    connection.send_result(msg["id"], {"sdp": sdp})


@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/tv/hello",
    vol.Required("via"): vol.In(CALLER_VIA),
    vol.Optional("net"): vol.Any(str, None),
})
@callback
def ws_hello(hass, connection, msg):
    """A phone in a TV call says it is there and how its voice reaches the TV; the TV shows it."""
    canvas = _canvas(hass)
    if canvas:
        user = connection.user
        canvas.caller_seen(user.id, user.name, msg["via"], msg.get("net") or "")
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "ha_agent/tv/hangup"})
@callback
def ws_hangup(hass, connection, msg):
    canvas = _canvas(hass)
    if canvas:
        canvas.caller_left(connection.user.id)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/tv/audio",
    vol.Required("rate"): vol.All(int, vol.Range(min=8000, max=48000)),
    vol.Required("pcm"): vol.All(str, vol.Length(max=40000)),
})
@callback
def ws_audio(hass, connection, msg):
    """One chunk of Jarvis' voice from a phone, relayed to the TV. No answer: it comes ~12 times a second."""
    canvas = _canvas(hass)
    if canvas:
        canvas.relay_audio(connection.user.id[:8], msg["rate"], msg["pcm"])


async def async_register(hass, find_exposed, is_exposed=None):
    if _canvas(hass):
        return
    canvas = TvCanvas(hass)
    canvas.find_exposed = find_exposed
    canvas.is_exposed = is_exposed
    await canvas.load()
    hass.data[DOMAIN + "_tv"] = canvas
    hass.http.register_view(TvPageView())
    hass.http.register_view(TvEventsView())
    hass.http.register_view(TvAnswerView())
    hass.http.register_view(TvAudioView())
    hass.http.register_view(TvGoView())
    websocket_api.async_register_command(hass, ws_call)
    websocket_api.async_register_command(hass, ws_hello)
    websocket_api.async_register_command(hass, ws_hangup)
    websocket_api.async_register_command(hass, ws_audio)


async def run_screen_tool(hass, arguments):
    canvas = _canvas(hass)
    if not canvas:
        return {"error": "The TV canvas is not running"}
    canvas.screen_used()
    try:
        arguments = json.loads(arguments or "{}")
    except ValueError:
        return {"error": "Arguments must be JSON"}
    if isinstance(arguments, dict) and "conversation" in arguments:
        return canvas.open_chat(arguments["conversation"])
    if isinstance(arguments, dict) and arguments.get("go") in ("back", "home", "chats"):
        return canvas.go(arguments["go"])
    if not isinstance(arguments, dict) or "windows" not in arguments:
        return canvas.describe()
    return await canvas.set_windows(arguments["windows"])


async def run_present_tool(hass, arguments, tmdb_key=None):
    canvas = _canvas(hass)
    if not canvas:
        return {"error": "The TV canvas is not running"}
    canvas.screen_used()
    try:
        arguments = json.loads(arguments or "{}")
    except ValueError:
        return {"error": "Arguments must be JSON"}
    if not isinstance(arguments, dict):
        return {"error": "Arguments must be an object"}
    if arguments.get("stop"):
        return canvas.stop_presenting()
    if "chapter" in arguments and not arguments.get("chapters"):
        return canvas.jump(arguments["chapter"])
    plan, problem = clean_presentation(arguments)
    if problem:
        return problem
    return canvas.present(plan, tmdb_key)
