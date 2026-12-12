"""Read-only tools for Jarvis live: history, logbook and automations.

They only read. History and logbook cover entities exposed to Assist; automations are listed
with what they do, so Jarvis can explain why something happened and how the home is set up.
"""

from datetime import timedelta
import json

from homeassistant.util import dt as dt_util

HISTORY_TOOL = {
    "type": "function", "name": "JarvisHistory",
    "description": "How one device's state has changed over the last hours or days (up to 30 days). Use for "
                   "questions like 'when was the door last opened', 'how warm was it in the night' or 'when was "
                   "she last in Denmark' (a phone's geocoded location sensor holds the address with town and "
                   "country; use contains to find the last time it matched). Only the newest changes are listed, "
                   "so for 'when last ...' over a long time use contains.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "The device's name or alias"},
        "hours": {"type": "number", "description": "How far back, 1-720 hours (default 24)"},
        "contains": {"type": "string", "description": "Optional text: only changes whose state contains it, "
                                                     "e.g. 'Danmark', 'Roskilde', 'on'"},
    }, "required": ["name"]},
}
LOGBOOK_TOOL = {
    "type": "function", "name": "JarvisLogbook",
    "description": "What happened in the home and what caused it (which automation, person or service). "
                   "Use for 'why did the light turn on' or 'what happened tonight'. Leave name out for everything.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Optional device name or alias"},
        "hours": {"type": "number", "description": "How far back, 1-72 hours (default 12)"},
    }},
}
AUTOMATIONS_TOOL = {
    "type": "function", "name": "JarvisAutomations",
    "description": "The home's automations: name, on or off, when last run, and with a search word also what "
                   "they react to and do. Read only.",
    "parameters": {"type": "object", "properties": {
        "search": {"type": "string", "description": "Optional word to find automations by name"},
    }},
}
READ_TOOLS = [HISTORY_TOOL, LOGBOOK_TOOL, AUTOMATIONS_TOOL]
READ_TOOL_NAMES = {tool["name"] for tool in READ_TOOLS}

MAX_ROWS = 60
MAX_CONFIG = 1500


def _hours(arguments, default, highest):
    try:
        hours = float(arguments.get("hours") or default)
    except (TypeError, ValueError):
        hours = default
    return min(max(hours, 1), highest)


def _when(value):
    return dt_util.as_local(value).strftime("%a %d/%m %H:%M") if value else None


def _one(hass, find_exposed, name):
    matches = [m if isinstance(m, str) else m[0].entity_id for m in find_exposed(hass, name)]
    if not matches:
        return None, {"error": f"No device Jarvis can see is called '{name}'"}
    if len(matches) > 1:
        return None, {"error": "Several devices match; ask which one, or use one of these names",
                      "candidates": [hass.states.get(e).name for e in matches[:12] if hass.states.get(e)]}
    return matches[0], None


async def history(hass, find_exposed, arguments):
    from homeassistant.components.recorder import get_instance, history as rec_history

    entity_id, error = _one(hass, find_exposed, str(arguments.get("name") or ""))
    if error:
        return error
    start = dt_util.utcnow() - timedelta(hours=_hours(arguments, 24, 720))
    found = await get_instance(hass).async_add_executor_job(
        rec_history.get_significant_states, hass, start, None, [entity_id], None, True, True, False, True)
    states = [s for s in found.get(entity_id, []) if s.state not in ("unknown", "unavailable")]
    state = hass.states.get(entity_id)
    result = {"device": state.name, "unit": state.attributes.get("unit_of_measurement"), "now": state.state,
              "recorded_from": _when(states[0].last_changed) if states else None}
    wanted = str(arguments.get("contains") or "").strip().casefold()
    if wanted:
        matching = [s for s in states if wanted in str(s.state).casefold()]
        result["contains"] = arguments["contains"]
        result["matches"] = len(matching)
        if matching:
            last = matching[-1]
            later = next((s for s in states if s.last_changed > last.last_changed), None)
            result["last_match"] = {"at": _when(last.last_changed), "state": last.state,
                                    "until": _when(later.last_changed) if later else "still now"}
        else:
            result["note"] = "No change matched in the recorded history"
        states = matching
    result["changes"] = [{"at": _when(s.last_changed), "state": s.state} for s in states[-MAX_ROWS:]]
    if len(states) > MAX_ROWS:
        result["shown"] = f"the newest {MAX_ROWS} of {len(states)} changes"
    return result


async def logbook(hass, find_exposed, should_expose, arguments):
    from homeassistant.components.logbook.helpers import async_determine_event_types
    from homeassistant.components.logbook.processor import EventProcessor
    from homeassistant.components.recorder import get_instance

    entity_ids = None
    if arguments.get("name"):
        entity_id, error = _one(hass, find_exposed, str(arguments["name"]))
        if error:
            return error
        entity_ids = [entity_id]
    end = dt_util.utcnow()
    start = end - timedelta(hours=_hours(arguments, 12, 72))
    processor = EventProcessor(hass, async_determine_event_types(hass, entity_ids, None), entity_ids,
                               None, None, timestamp=True, include_entity_name=True)
    rows = await get_instance(hass).async_add_executor_job(processor.get_events, start, end)
    rows = [row for row in rows if row.get("entity_id") and should_expose(row["entity_id"])][-MAX_ROWS:]
    events = []
    for row in rows:
        event = {"at": _when(dt_util.utc_from_timestamp(row["when"])) if isinstance(row.get("when"), (int, float))
                 else row.get("when"), "device": row.get("name"), "state": row.get("state") or row.get("message")}
        cause = row.get("context_name") or row.get("context_entity_id_name") or row.get("context_entity_id")
        if cause:
            event["caused_by"] = cause
        if row.get("context_event_type"):
            event["cause_kind"] = row["context_event_type"]
        if row.get("context_user_id"):
            event["by_a_person"] = True
        events.append(event)
    return {"events": events} if events else {"events": [], "note": "Nothing logged in that period"}


def automations(hass, arguments):
    from homeassistant.components.automation import DATA_COMPONENT

    search = str(arguments.get("search") or "").strip().lower()
    component = hass.data.get(DATA_COMPONENT)
    found = []
    for state in hass.states.async_all("automation"):
        if search and search not in state.name.lower():
            continue
        found.append(state)
    listed = []
    for state in found[:40]:
        item = {"name": state.name, "on": state.state == "on",
                "last_run": _when(state.attributes.get("last_triggered"))}
        entity = component.get_entity(state.entity_id) if component else None
        config = getattr(entity, "raw_config", None)
        if search and config and len(found) <= 5:
            text = json.dumps({k: config.get(k) for k in ("description", "triggers", "trigger", "conditions",
                                                         "condition", "actions", "action") if config.get(k)},
                              default=str, ensure_ascii=False)
            item["config"] = text[:MAX_CONFIG]
        listed.append(item)
    return {"automations": listed, "total": len(found)}


async def run_read_tool(hass, name, arguments, find_exposed, should_expose):
    """Run one read-only tool; errors come back as data for Jarvis to explain."""
    try:
        arguments = json.loads(arguments or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        if name == "JarvisHistory":
            result = await history(hass, find_exposed, arguments)
        elif name == "JarvisLogbook":
            result = await logbook(hass, find_exposed, should_expose, arguments)
        else:
            result = automations(hass, arguments)
    except Exception as error:  # noqa: BLE001 - a read failure must reach Jarvis as text, not end the call
        return {"error": f"{type(error).__name__}: {error}"}
    return json.loads(json.dumps(result, default=str))
