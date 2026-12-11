"""Jarvis' TV canvas: a full-screen page Jarvis owns, with the orb and up to four windows.

A window has a kind, and new kinds can be added here and in www/tv.html:
- camera: a live camera picture
- value: one device's value, big, with a curve of the last hours that keeps updating
- note: text Jarvis writes itself

The TV has no Home Assistant login. It opens /api/ha_agent/tv?key=<secret> and follows
/api/ha_agent/tv/events (server-sent events). Cameras are shown through Home Assistant's own
camera proxy with each camera's short-lived access token, and values only for devices exposed
to Assist, so the key never grants more than watching this canvas.
"""

import asyncio
from datetime import timedelta
import json
from pathlib import Path
import re
import secrets

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import ACTIVITY_SIGNAL, DOMAIN

TV_SIGNAL = "ha_agent_tv_updated"
MAX_WINDOWS = 4
MAX_POINTS = 240
CURVE_HOURS = 6
NOTE_LENGTH = 400
HEARTBEAT_SECONDS = 20
KINDS = ("camera", "value", "note")
# Devices whose number lives in an attribute: domain -> (value attribute, unit attribute or fixed unit).
VALUE_ATTRIBUTES = {
    "weather": ("temperature", "temperature_unit"),
    "climate": ("current_temperature", "°C"),
    "water_heater": ("current_temperature", "°C"),
}
CAMERA_SUFFIX = re.compile(r"\s*\b(hd|sd)?\s*stream$", re.IGNORECASE)
PAGE = Path(__file__).parent / "www" / "tv.html"

SCREEN_TOOL = {
    "type": "function", "name": "JarvisScreen",
    "description": "Your own screen on the TV. It always shows you (the orb) and up to four windows. "
                   "Give the full list of windows that should be on screen now; [] closes them all, and "
                   "windows left out are closed. Kinds: 'camera' (name = camera name), 'value' (name = a device "
                   "or sensor, shown big with a curve of the last hours, e.g. outdoor temperature), 'note' "
                   "(title + text you write, e.g. a short list or summary). Leave windows out to only read what "
                   "is shown and which cameras exist.",
    "parameters": {"type": "object", "properties": {
        "windows": {"type": "array", "items": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            "name": {"type": "string", "description": "Camera or device name; the title for a note"},
            "text": {"type": "string", "description": "Only for note: the text to show"},
        }, "required": ["kind", "name"]}, "description": "Max 4, in the order to show them"},
    }},
}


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


class TvCanvas:
    """What Jarvis has put on the TV, and the secret the TV page uses."""

    def __init__(self, hass):
        self.hass = hass
        self.windows = []
        self.key = None
        self.find_exposed = None
        self._store = Store(hass, 1, f"{DOMAIN}.tv")
        self._unwatch = None

    async def load(self):
        saved = await self._store.async_load() or {}
        self.key = saved.get("key")
        if not self.key:
            self.key = secrets.token_urlsafe(24)
            await self._store.async_save({"key": self.key})

    def _resolve(self, wanted, groups):
        """One asked-for window to what will be shown, or a problem to report back."""
        if isinstance(wanted, str):
            wanted = {"kind": "camera", "name": wanted}
        if not isinstance(wanted, dict) or wanted.get("kind") not in KINDS or not str(wanted.get("name") or "").strip():
            return None, {"asked": wanted, "problem": f"Each window needs kind ({', '.join(KINDS)}) and name"}
        kind, name = wanted["kind"], str(wanted["name"]).strip()
        if kind == "camera":
            found, candidates = pick_camera(groups, name)
            if found is None:
                return None, {"asked": name, "candidates": candidates or sorted(groups)}
            return {"kind": "camera", "name": found}, None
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
            window, problem = self._resolve(wanted, groups)
            if problem:
                problems.append(problem)
            elif all((w["kind"], w["name"]) != (window["kind"], window["name"]) for w in chosen):
                chosen.append(window)
        if problems:
            return {"error": "Some windows could not be shown; nothing changed", "problems": problems}
        for window in chosen:
            old = next((w for w in self.windows if w.get("entity_id") and w.get("entity_id") == window.get("entity_id")), None)
            if window["kind"] == "value":
                window["points"] = old["points"] if old else await self._curve(window["entity_id"])
        self.windows = chosen
        self._watch()
        async_dispatcher_send(self.hass, TV_SIGNAL)
        return self.describe()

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

    def _watch(self):
        if self._unwatch:
            self._unwatch()
            self._unwatch = None
        watched = [w["entity_id"] for w in self.windows if w["kind"] == "value"]
        if not watched:
            return

        @callback
        def changed(event):
            state = event.data.get("new_state")
            value = _number(value_of(state)[0])
            for window in self.windows:
                if window.get("entity_id") == event.data["entity_id"] and value is not None:
                    window["points"] = (window["points"] + [[dt_util.utcnow().timestamp(), value]])[-MAX_POINTS:]
            async_dispatcher_send(self.hass, TV_SIGNAL)

        self._unwatch = async_track_state_change_event(self.hass, watched, changed)

    def describe(self):
        groups = camera_groups(self.hass)
        return {"on_screen": [{k: w[k] for k in ("kind", "name") } for w in self.windows],
                "cameras": sorted(groups),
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
            else:
                item["text"] = window.get("text", "")
            shown.append(item)
        activity = dict(runtime.activity) if runtime else {}
        return {"conversation": {"state": activity.pop("state", "idle"), "attributes": activity},
                "windows": shown}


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


async def async_register(hass, find_exposed):
    if _canvas(hass):
        return
    canvas = TvCanvas(hass)
    canvas.find_exposed = find_exposed
    await canvas.load()
    hass.data[DOMAIN + "_tv"] = canvas
    hass.http.register_view(TvPageView())
    hass.http.register_view(TvEventsView())


async def run_screen_tool(hass, arguments):
    canvas = _canvas(hass)
    if not canvas:
        return {"error": "The TV canvas is not running"}
    try:
        arguments = json.loads(arguments or "{}")
    except ValueError:
        return {"error": "Arguments must be JSON"}
    if not isinstance(arguments, dict) or "windows" not in arguments:
        return canvas.describe()
    return await canvas.set_windows(arguments["windows"])
