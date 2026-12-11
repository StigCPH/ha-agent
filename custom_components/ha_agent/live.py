"""Jarvis live: a realtime voice session in the browser, with Home Assistant tools run here.

The browser gets a short-lived key minted with this integration's certificate
identity, talks to the realtime deployment directly over WebRTC, and sends each
tool call back to Home Assistant, which runs only tools its Assist API offers.
"""
import json
from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol

from homeassistant.components import conversation, websocket_api
from homeassistant.const import CONF_LLM_HASS_API
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util

from .auth import AuthenticationError
from .const import CONF_LIVE_DEPLOYMENT, CONF_PROJECT, DOMAIN

LIVE_SCOPE = "https://cognitiveservices.azure.com/.default"
TRANSCRIBE_MODEL = "whisper-1"
VOICE = "marin"
VOICES = ["marin", "cedar", "coral", "shimmer", "sage", "alloy", "ash", "ballad", "echo", "verse"]
INSTRUCTIONS = (
    "Du er Jarvis, en venlig og kvik husassistent i et dansk hjem. Tal dansk, naturligt og kort: "
    "normalt én eller to sætninger, medmindre du bliver bedt om mere. Du taler med brugeren med "
    "stemme: du hører dem, og de hører dig. Når du skal se eller ændre noget i hjemmet, så brug værktøjerne; sig kort, "
    "hvad du gør. Gæt aldrig på tilstande; slå dem op. Det er nu {now}."
)

def realtime_base(project_endpoint):
    """https://<resource>.openai.azure.com for a Foundry project endpoint."""
    host = urlsplit(project_endpoint).hostname or ""
    resource = host.removesuffix(".services.ai.azure.com")
    if not resource or resource == host:
        raise ValueError("The project endpoint is not a Foundry endpoint")
    return f"https://{resource}.openai.azure.com"

def realtime_tools(api_instance):
    """Assist tools in the realtime function-tool shape."""
    from .conversation import format_tools
    return [{k: tool[k] for k in ("type", "name", "description", "parameters")} for tool in format_tools(api_instance)]

def session_config(deployment, instructions, tools, voice=VOICE):
    return {"type": "realtime", "model": deployment, "instructions": instructions, "tools": tools,
            "tool_choice": "auto",
            "audio": {"input": {"transcription": {"model": TRANSCRIBE_MODEL, "language": "da",
                                                  "prompt": "Jarvis, TV-stue, gulvlampe, Sonos"},
                                "turn_detection": {"type": "server_vad", "silence_duration_ms": 600}},
                      "output": {"voice": voice if voice in VOICES else VOICE}}}

def _runtime(hass):
    runtimes = list(hass.data.get(DOMAIN, {}).values())
    if len(runtimes) != 1:
        raise HomeAssistantError("Configure exactly one HA entry for Jarvis live")
    return runtimes[0]

def _voice(runtime):
    entity = getattr(runtime, "live_voice", None)
    return entity.current_option if entity else VOICE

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

@websocket_api.websocket_command({vol.Required("type"): "ha_agent/live/session"})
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
        tools = realtime_tools(api) if api else []
        instructions = INSTRUCTIONS.format(now=dt_util.now().strftime("%A %d. %B %Y kl. %H:%M"))
        if api and api.api_prompt:
            instructions += "\n\n" + api.api_prompt
        token = await runtime.live_tokens.token()
        async with runtime.session.post(
            base + "/openai/v1/realtime/client_secrets",
            headers={"Authorization": "Bearer " + token},
            json={"session": session_config(deployment, instructions, tools, _voice(runtime))},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            data = await response.json(content_type=None)
            if response.status != 200 or not isinstance(data.get("value"), str):
                reason = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
                raise HomeAssistantError(f"Azure refused the live session (HTTP {response.status}) {reason[:200]}".strip())
    except (AuthenticationError, ValueError, aiohttp.ClientError, TimeoutError, HomeAssistantError) as error:
        connection.send_error(msg["id"], "live_unavailable", str(error))
        return
    connection.send_result(msg["id"], {
        "client_secret": data["value"], "expires_at": data.get("expires_at"),
        "calls_url": base + "/openai/v1/realtime/calls", "deployment": deployment,
    })

@websocket_api.websocket_command({
    vol.Required("type"): "ha_agent/live/tool",
    vol.Required("name"): str,
    vol.Optional("arguments", default="{}"): str,
})
@websocket_api.async_response
async def ws_tool(hass, connection, msg):
    try:
        api = await _api(hass, _runtime(hass), connection, msg)
    except HomeAssistantError as error:
        api = None
    connection.send_result(msg["id"], await run_tool(api, msg["name"], msg["arguments"]))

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
    if msg.get("answer"):
        values["answered_at"] = dt_util.utcnow().isoformat()
    runtime.set_activity(**{k: v for k, v in values.items() if v is not None})
    connection.send_result(msg["id"])
