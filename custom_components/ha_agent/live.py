"""Jarvis live: a realtime voice session in the browser, with Home Assistant tools run here.

The browser gets a short-lived key minted with this integration's certificate
identity, talks to the realtime deployment directly over WebRTC, and sends each
tool call back to Home Assistant, which runs only tools its Assist API offers.
"""
import json
import logging
from collections import deque
from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol

from homeassistant.components import conversation, websocket_api
from homeassistant.const import CONF_LLM_HASS_API
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
LIVE_LOG_SIZE = 600
# Kinds of live log entries that also go to Home Assistant's own log, so they survive a restart.
LIVE_LOG_WARN = ("error", "stop", "tv_failed")

from .auth import AuthenticationError
from .const import (CONF_FINANCE, CONF_INSTRUCTIONS, CONF_LIVE_DEPLOYMENT, CONF_PROJECT, CONF_TMDB, DOMAIN,
                    INSTRUCTIONS_MAX)
from .finance import FINANCE_TOOL, FINANCE_TOOL_NAME, run_finance_tool, valid_database
from .runtime import current_chat
from .readtools import READ_TOOL_NAMES, READ_TOOLS, run_read_tool
from .tv import PRESENT_TOOL, SCREEN_TOOL, run_present_tool, run_screen_tool, with_thoughts

LIVE_SCOPE = "https://cognitiveservices.azure.com/.default"
# The text shown for what you said; Jarvis himself hears the audio. Newer and better with names,
# with whisper-1 as the fallback where a resource does not offer it.
# gpt-4o-transcribe was accepted by the resource but delivered no text, so whisper-1 comes first.
TRANSCRIBE_MODELS = ("whisper-1", "gpt-4o-transcribe")
TRANSCRIBE_MODEL = TRANSCRIBE_MODELS[0]
VOICE = "marin"
VOICES = ["marin", "cedar", "coral", "shimmer", "sage", "alloy", "ash", "ballad", "echo", "verse"]
INSTRUCTIONS = (
    "Du er Jarvis, en venlig og kvik husassistent i et dansk hjem. Tal dansk, naturligt og kort: "
    "normalt én eller to sætninger, medmindre du bliver bedt om mere. Du taler med brugeren med "
    "stemme: du hører dem, og de hører dig. Når du skal se eller ændre noget i hjemmet, så brug værktøjerne; sig kort, "
    "hvad du gør. Gæt aldrig på tilstande; slå dem op. Spørgsmål om hvad der er sket, hvorfor, "
    "eller hvordan hjemmet er sat op, besvarer du med JarvisHistory, JarvisLogbook og JarvisAutomations. "
    "Du ejer tv-skærmen (JarvisScreen): du kan åbne op til fire vinduer med kameraer, værdier der "
    "følges over tid (fx udetemperaturen) eller korte noter, du selv skriver, og lukke dem igen. "
    "Viser du et emne som billede eller galleri, så giv altid 'image': en engelsk søgning efter et flot, "
    "illustrativt foto (fx 'sun plasma' for fusion), ikke et diagram. "
    "Beder brugeren om at se samtalen, så åbn et vindue af typen 'chat'. "
    "Skal du fortælle om, forklare eller præsentere et emne, så brug JarvisPresent: læg hele planen i ét kald "
    "(kapitler med rigtige billeder, store tal, tidslinjer og fakta), og fortæl så det hele i ét svar, kapitel for "
    "kapitel, mens tv'et følger med. Billeder af film, serier og skuespillere: source 'tmdb'. "
    "Større ændringer af selve Home Assistant (nye automatiseringer, dashboards, opsætning) laver du "
    "ikke selv: dem giver du videre til Claude ved at tilføje en tydelig, selvstændig opgave til "
    "huskelisten 'Opgaver til Claude' (HassListAddItem), og du siger, at Claude tager den, når "
    "brugeren sidder ved pc'en. Kan du ikke svare på eller klare noget, så tilbyd selv at skrive det som "
    "en opgave til Claude. Det er nu {now}."
)

def realtime_base(project_endpoint):
    """https://<resource>.openai.azure.com for a Foundry project endpoint."""
    host = urlsplit(project_endpoint).hostname or ""
    resource = host.removesuffix(".services.ai.azure.com")
    if not resource or resource == host:
        raise ValueError("The project endpoint is not a Foundry endpoint")
    return f"https://{resource}.openai.azure.com"

ALIAS_TOOL = {
    "type": "function", "name": "JarvisAddAlias",
    "description": "Give a home device an extra name (alias) the user can call it by from now on. "
                   "Use when the user asks you to remember a nickname for a device.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "The device's current name or an alias it already has"},
        "alias": {"type": "string", "description": "The new name to add"},
    }, "required": ["name", "alias"]},
}
GREETING = "Samtalen er lige startet. Sig det første, kort og naturligt."
GREETING_WITH_OWN = ("Samtalen er lige startet. Sig det første nu, kort, og følg præcist brugerens egne "
                     "instrukser for, hvordan du starter:\n{own}")

CARRY_EXCHANGES = 8  # of the conversation going on, given to a new live session

def find_exposed(hass, name):
    """Exposed entities whose name or alias matches name, case-insensitively."""
    wanted = name.strip().casefold()
    registry = er.async_get(hass)
    matches = []
    for state in hass.states.async_all():
        if not async_should_expose(hass, conversation.DOMAIN, state.entity_id):
            continue
        entry = registry.async_get(state.entity_id)
        names = {state.name, *(a for a in (entry.aliases if entry else ()) if isinstance(a, str))}
        if wanted in {n.casefold() for n in names if n}:
            matches.append((state, entry))
    return matches

def find_for_reading(hass, name):
    """Entity ids for the read tools: an exact name or alias, else every word of name in a device's names."""
    exact = [state.entity_id for state, _ in find_exposed(hass, name)]
    if exact:
        return exact
    words = [w for w in name.casefold().replace("'", " ").split() if len(w) >= 3]
    if not words:
        return []
    registry = er.async_get(hass)
    found = []
    for state in hass.states.async_all():
        if not async_should_expose(hass, conversation.DOMAIN, state.entity_id):
            continue
        entry = registry.async_get(state.entity_id)
        text = " ".join([state.name or "", state.entity_id, *(a for a in (entry.aliases if entry else ()) if isinstance(a, str))]).casefold()
        if all(w in text or (len(w) > 4 and w.endswith("s") and w[:-1] in text) for w in words):
            found.append(state.entity_id)
    return found

def add_alias(hass, name, alias):
    alias = alias.strip()
    if not alias or len(alias) > 60:
        return {"error": "The alias must be 1-60 characters"}
    matches = find_exposed(hass, name)
    if not matches:
        return {"error": f"No device the assistant can see is called {name!r}"}
    if len(matches) > 1:
        return {"error": "Several devices match; ask which one", "candidates": [s.name for s, _ in matches]}
    state, entry = matches[0]
    if entry is None:
        return {"error": f"{state.name} cannot have aliases (it has no registry entry)"}
    if find_exposed(hass, alias):
        return {"error": f"Another device is already called {alias!r}"}
    er.async_get(hass).async_update_entity(state.entity_id, aliases={*entry.aliases, alias})
    return {"success": True, "device": state.name, "alias": alias}

def realtime_tools(api_instance):
    """Assist tools in the realtime function-tool shape."""
    from .conversation import format_tools
    return [{k: tool[k] for k in ("type", "name", "description", "parameters")} for tool in format_tools(api_instance)]

# Things said to Jarvis himself, so the transcription knows them ("start ny samtale" came out as "Standby stand 2").
COMMAND_PHRASES = ["start en ny samtale", "start ny samtale", "ny chat", "vis mine gamle samtaler",
                   "luk vinduerne", "stop præsentationen", "næste kapitel"]


def transcribe_words(hass):
    """Names the transcription should know: the people in the house and the exposed devices."""
    names = [state.name for state in hass.states.async_all("person")]
    names += [state.name for state in hass.states.async_all()
              if state.domain not in ("person", "sensor", "binary_sensor")
              and async_should_expose(hass, conversation.DOMAIN, state.entity_id)]
    seen, words = set(), []
    for name in names:
        if name and name.lower() not in seen:
            seen.add(name.lower())
            words.append(name)
    return words[:60]


def session_config(deployment, instructions, tools, voice=VOICE, transcribe=TRANSCRIBE_MODEL, words=(),
                   push_to_talk=False):
    """push_to_talk: the page says when a turn ends (button released), not Azure's voice detection."""
    prompt = ", ".join(["Jarvis", *COMMAND_PHRASES, *words])[:800]
    return {"type": "realtime", "model": deployment, "instructions": instructions, "tools": tools,
            "tool_choice": "auto",
            "audio": {"input": {"transcription": {"model": transcribe, "language": "da", "prompt": prompt},
                                "turn_detection": None if push_to_talk
                                else {"type": "server_vad", "silence_duration_ms": 600}},
                      "output": {"voice": voice if voice in VOICES else VOICE}}}

def _runtime(hass):
    runtimes = list(hass.data.get(DOMAIN, {}).values())
    if len(runtimes) != 1:
        raise HomeAssistantError("Configure exactly one HA entry for Jarvis live")
    return runtimes[0]

def _voice(runtime):
    entity = getattr(runtime, "live_voice", None)
    return entity.current_option if entity else VOICE

def _own_instructions(runtime):
    """Your own instructions: those saved on the dashboard, else the older options field and short text entity."""
    saved = getattr(runtime, "instructions", None)
    if isinstance(saved, str):
        return saved.strip()[:INSTRUCTIONS_MAX]
    entity = getattr(runtime, "live_instructions", None)
    short = (entity.native_value or "").strip() if entity else ""
    entry = getattr(runtime, "entry", None)
    long = str((getattr(entry, "options", None) or {}).get(CONF_INSTRUCTIONS) or "").strip()[:INSTRUCTIONS_MAX]
    return "\n\n".join(part for part in (long, short) if part)

def _going_on(runtime):
    """The conversation going on (it is on the TV), so a new live session carries on from it."""
    chat = current_chat(list(getattr(runtime, "chats", []) or []))
    if not chat or not chat.get("exchanges"):
        return ""
    lines = []
    for exchange in chat["exchanges"][-CARRY_EXCHANGES:]:
        if exchange.get("question"):
            lines.append("Brugeren: " + exchange["question"][:300])
        lines.append("Dig: " + exchange["answer"][:400])
    return ("Samtalen fortsætter; den står på tv'et. Det, I har sagt indtil nu (fortsæt herfra, og hils ikke "
            "igen; vil brugeren begynde forfra, starter JarvisScreen conversation='new' en ny samtale):\n"
            + "\n".join(lines))

def _greets(runtime):
    entity = getattr(runtime, "live_greeting", None)
    return bool(entity and entity.is_on)

def _settings(runtime):
    return {**runtime.entry.data, **runtime.entry.options}

async def _api(hass, runtime, connection, msg):
    apis = _settings(runtime).get(CONF_LLM_HASS_API)
    if not apis:
        return None
    context = llm.LLMContext(platform=DOMAIN, context=connection.context(msg), language="da",
                             assistant=conversation.DOMAIN, device_id=None)
    return await llm.async_get_api(hass, apis, context)

@callback
def async_register(hass):
    websocket_api.async_register_command(hass, ws_session)
    websocket_api.async_register_command(hass, ws_tool)
    websocket_api.async_register_command(hass, ws_report)
    websocket_api.async_register_command(hass, ws_log)
    websocket_api.async_register_command(hass, ws_log_read)
    websocket_api.async_register_command(hass, ws_instructions)
    websocket_api.async_register_command(hass, ws_instructions_save)

@websocket_api.websocket_command({vol.Required("type"): "ha_agent/instructions"})
@callback
def ws_instructions(hass, connection, msg):
    try:
        runtime = _runtime(hass)
    except HomeAssistantError as error:
        connection.send_error(msg["id"], "unavailable", str(error))
        return
    connection.send_result(msg["id"], {"text": _own_instructions(runtime), "max": INSTRUCTIONS_MAX})

@websocket_api.websocket_command({vol.Required("type"): "ha_agent/instructions/save", vol.Required("text"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_instructions_save(hass, connection, msg):
    """Saved in its own store: changing the integration's options would reload it and end a conversation."""
    try:
        runtime = _runtime(hass)
    except HomeAssistantError as error:
        connection.send_error(msg["id"], "unavailable", str(error))
        return
    text = msg["text"].replace("\r\n", "\n").strip()[:INSTRUCTIONS_MAX]
    runtime.instructions = text
    await runtime.instructions_store.async_save({"text": text})
    short = getattr(runtime, "live_instructions", None)
    if short and short.native_value:
        await short.async_set_value("")  # now part of the saved text, so not added twice
    connection.send_result(msg["id"], {"text": text, "max": INSTRUCTIONS_MAX})

@websocket_api.websocket_command({vol.Required("type"): "ha_agent/live/session",
                                  vol.Optional("push_to_talk", default=False): bool})
@websocket_api.async_response
async def ws_session(hass, connection, msg):
    try:
        runtime = _runtime(hass)
        settings = _settings(runtime)
        deployment = settings.get(CONF_LIVE_DEPLOYMENT)
        if not deployment:
            connection.send_error(msg["id"], "live_off", "Jarvis live is off: no realtime deployment is set")
            return
        base = realtime_base(settings[CONF_PROJECT])
        api = await _api(hass, runtime, connection, msg)
        tools = [*realtime_tools(api), ALIAS_TOOL, *READ_TOOLS, SCREEN_TOOL, PRESENT_TOOL] if api else []
        if api and valid_database(settings.get(CONF_FINANCE)):
            tools.append(FINANCE_TOOL)
        instructions = INSTRUCTIONS.format(now=dt_util.now().strftime("%A %d. %B %Y kl. %H:%M"))
        own = _own_instructions(runtime)
        if own:
            instructions += "\n\nBrugerens egne instrukser til dig (følg dem):\n" + own
        going = _going_on(runtime)
        if going:
            instructions += "\n\n" + going
        if api and api.api_prompt:
            instructions += "\n\n" + api.api_prompt
        token = await runtime.live_tokens.token()
        words = transcribe_words(hass)
        models = [m for m in TRANSCRIBE_MODELS if m not in getattr(runtime, "transcribe_refused", set())]
        for index, model in enumerate(models):
            async with runtime.session.post(
                base + "/openai/v1/realtime/client_secrets",
                headers={"Authorization": "Bearer " + token},
                json={"session": session_config(deployment, instructions, tools, _voice(runtime), model, words,
                                                       msg["push_to_talk"])},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                data = await response.json(content_type=None)
            if response.status == 200 and isinstance(data.get("value"), str):
                break
            reason = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
            if response.status == 400 and index < len(models) - 1:
                # This resource does not offer that transcription model: remember and use the next.
                runtime.transcribe_refused = getattr(runtime, "transcribe_refused", set()) | {model}
                continue
            raise HomeAssistantError(f"Azure refused the live session (HTTP {response.status}) {reason[:200]}".strip())
    except (AuthenticationError, ValueError, aiohttp.ClientError, TimeoutError, HomeAssistantError) as error:
        connection.send_error(msg["id"], "live_unavailable", str(error))
        return
    connection.send_result(msg["id"], {
        "client_secret": data["value"], "expires_at": data.get("expires_at"),
        "calls_url": base + "/openai/v1/realtime/calls", "deployment": deployment,
        # A response's own instructions replace the session's, so the greeting carries both.
        "greeting": (instructions + "\n\n" + (GREETING_WITH_OWN.format(own=own) if own else GREETING))
                    if _greets(runtime) and not going else None,
    })

@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/live/tool",
    vol.Required("name"): str,
    vol.Optional("arguments", default="{}"): str,
})
@websocket_api.async_response
async def ws_tool(hass, connection, msg):
    async def run():
        return await _run_live_tool(hass, connection, msg)
    connection.send_result(msg["id"], await with_thoughts(hass, msg["name"], msg["arguments"], run))


async def _run_live_tool(hass, connection, msg):
    try:
        api = await _api(hass, _runtime(hass), connection, msg)
    except HomeAssistantError as error:
        api = None
    if msg["name"] == ALIAS_TOOL["name"] and api is not None:
        try:
            arguments = json.loads(msg["arguments"] or "{}")
            return add_alias(hass, str(arguments["name"]), str(arguments["alias"]))
        except (ValueError, KeyError, TypeError):
            return {"error": "JarvisAddAlias needs name and alias"}
    if msg["name"] == SCREEN_TOOL["name"] and api is not None:
        return await run_screen_tool(hass, msg["arguments"])
    if msg["name"] == PRESENT_TOOL["name"] and api is not None:
        tmdb_key = _settings(_runtime(hass)).get(CONF_TMDB) or None
        return await run_present_tool(hass, msg["arguments"], tmdb_key)
    canvas = hass.data.get(f"{DOMAIN}_tv")
    if canvas is not None and msg["name"] not in (ALIAS_TOOL["name"], SCREEN_TOOL["name"], PRESENT_TOOL["name"]):
        canvas.looking_up()  # working on something new: an older presentation steps aside
    if msg["name"] == FINANCE_TOOL_NAME and api is not None:
        return await run_finance_tool(hass, _settings(_runtime(hass)).get(CONF_FINANCE), msg["arguments"])
    if msg["name"] in READ_TOOL_NAMES and api is not None:
        return await run_read_tool(
            hass, msg["name"], msg["arguments"], find_for_reading,
            lambda entity_id: async_should_expose(hass, conversation.DOMAIN, entity_id))
    return await run_tool(api, msg["name"], msg["arguments"])

async def run_tool(api, name, arguments):
    """Run one tool the realtime model asked for, only if Home Assistant's Assist API offers it."""
    try:
        if api is None or name not in {tool.name for tool in api.tools}:
            raise HomeAssistantError("That tool is not offered by Home Assistant; nothing was run")
        arguments = json.loads(arguments or "{}")
        if not isinstance(arguments, dict):
            raise HomeAssistantError("Tool arguments must be an object")
        result = await api.async_call_tool(llm.ToolInput(tool_name=name, tool_args=arguments))
    except (HomeAssistantError, ValueError, vol.Invalid) as error:
        return {"error": str(error)}
    return json.loads(json.dumps(result, default=str))

@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/live/report",
    vol.Required("state"): vol.In(["idle", "listening", "thinking", "speaking"]),
    vol.Optional("question"): vol.Any(str, None),
    vol.Optional("answer"): vol.Any(str, None),
})
@callback
def ws_report(hass, connection, msg):
    """The live page reports what Jarvis is doing, so other screens can follow."""
    try:
        runtime = _runtime(hass)
    except HomeAssistantError as error:
        connection.send_error(msg["id"], "live_unavailable", str(error))
        return
    values = {"state": "thinking" if msg["state"] == "thinking" else "idle", "live": msg["state"],
              "reported_at": dt_util.utcnow().isoformat(),
              "question": msg.get("question"), "answer": msg.get("answer")}
    user = getattr(connection, "user", None)
    if msg.get("answer") and user is not None and getattr(user, "name", None):
        values["who"] = user.name.split()[0]
    if msg.get("answer"):
        values["answered_at"] = dt_util.utcnow().isoformat()
    runtime.set_activity(**{k: v for k, v in values.items() if v is not None})
    connection.send_result(msg["id"])


def live_log(runtime):
    log = getattr(runtime, "live_log", None)
    if log is None:
        log = runtime.live_log = deque(maxlen=LIVE_LOG_SIZE)
    return log


def add_log_entries(log, entries, received):
    """Keep what the phone's page saw (connections, presses, delays), newest last."""
    added = []
    for entry in entries[:200]:
        if not isinstance(entry, dict):
            continue
        item = {"t": str(entry.get("t") or "")[:32], "kind": str(entry.get("kind") or "?")[:32],
                "detail": None if entry.get("detail") is None else str(entry["detail"])[:300],
                "net": str(entry.get("net") or "")[:40], "received": received}
        log.append(item)
        added.append(item)
    return added


@websocket_api.websocket_command({vol.Required("type"): "ha_agent/live/log", vol.Required("entries"): list})
@callback
def ws_log(hass, connection, msg):
    """The live page sends what happened to its connections, in batches (also after being offline)."""
    try:
        runtime = _runtime(hass)
    except HomeAssistantError as error:
        connection.send_error(msg["id"], "live_unavailable", str(error))
        return
    for item in add_log_entries(live_log(runtime), msg["entries"], dt_util.utcnow().isoformat()):
        if item["kind"] in LIVE_LOG_WARN:
            _LOGGER.warning("Jarvis live %s at %s (%s): %s", item["kind"], item["t"], item["net"], item["detail"])
    connection.send_result(msg["id"])


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "ha_agent/live/log/read",
                                  vol.Optional("last", default=200): int})
@callback
def ws_log_read(hass, connection, msg):
    try:
        runtime = _runtime(hass)
    except HomeAssistantError as error:
        connection.send_error(msg["id"], "live_unavailable", str(error))
        return
    connection.send_result(msg["id"], {"entries": list(live_log(runtime))[-max(1, msg["last"]):]})
