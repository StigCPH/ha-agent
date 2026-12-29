"""HA as a conversation agent; optionally controls Home Assistant through its own Assist API."""
import json
import logging

from homeassistant.components import conversation, tts
from homeassistant.const import CONF_LLM_HASS_API
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent, llm
from homeassistant.util import dt as dt_util
import probatio

from .auth import AuthenticationError
from .client import ProviderError
from .const import CONF_FINANCE, DOMAIN
from .finance import FINANCE_TOOL, FINANCE_TOOL_NAME, run_finance_tool, valid_database
from .entity import HAEntity

_LOGGER = logging.getLogger(__name__)
MAX_TOOL_ROUNDS = 10
ANNOUNCE_VOLUME = 0.6
HISTORY_TURNS = 10
UNSUPPORTED_SCHEMA_KEYS = {"oneOf", "anyOf", "allOf", "enum", "not"}

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([HAConversation(entry)])

def format_tools(llm_api):
    """Home Assistant's Assist tools in the Responses function-tool shape."""
    if llm_api is None:
        return []
    tools = []
    for tool in llm_api.tools:
        schema = probatio.to_openapi(
            tool.parameters, custom_serializer=llm_api.custom_serializer, openapi_version="3.1.0",
        )
        # Same as Home Assistant's own OpenAI agent: these top-level keys are not accepted.
        schema = {k: v for k, v in schema.items() if k not in UNSUPPORTED_SCHEMA_KEYS}
        tools.append({"type": "function", "name": tool.name, "description": tool.description or "",
                      "parameters": schema, "strict": False})
    return tools

def tts_engine(hass):
    """A local Piper voice when installed, otherwise Home Assistant's default text-to-speech."""
    engines = sorted(hass.states.async_entity_ids("tts"))
    return next((e for e in engines if "piper" in e), None) or tts.async_default_engine(hass)

def to_input(content, language):
    """Convert the chat log to Responses input items, keeping recent turns only.

    A cut is made only before a user message, so a tool call is never separated
    from its result.
    """
    content = list(content)
    system = [c for c in content[:1] if c.role == "system"]
    rest = content[len(system):]
    users = [i for i, c in enumerate(rest) if c.role == "user"]
    if len(users) > HISTORY_TURNS:
        rest = rest[users[-HISTORY_TURNS]:]
    items = [{"type": "message", "role": "developer", "content": c.content} for c in system if c.content]
    items.append({"type": "message", "role": "developer",
                  "content": "Respond in the user's language: " + (language or "da")})
    for c in rest:
        if c.role == "tool_result":
            # Home Assistant's own record holds the data in `result`; `tool_result` is its older name.
            data = c.result.data if getattr(c, "result", None) is not None else c.tool_result
            items.append({"type": "function_call_output", "call_id": c.tool_call_id,
                          "output": json.dumps(data, ensure_ascii=False, default=str)})
            continue
        if c.role == "assistant" and c.tool_calls and isinstance(c.native, list):
            items.extend(c.native)
        if c.role in ("user", "assistant") and c.content:
            items.append({"type": "message", "role": c.role, "content": c.content})
        if c.role == "assistant" and c.tool_calls:
            items.extend({"type": "function_call", "call_id": call.id, "name": call.tool_name,
                          "arguments": json.dumps(call.tool_args, ensure_ascii=False, default=str)}
                         for call in c.tool_calls)
    return items

class HAConversation(HAEntity, conversation.ConversationEntity):
    _attr_name = None
    supported_languages = "*"

    def __init__(self, entry):
        self._configure(entry, "conversation")
        if entry.options.get(CONF_LLM_HASS_API):
            self._attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    async def _async_handle_message(self, user_input, chat_log):
        try:
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN), self.entry.options.get(CONF_LLM_HASS_API) or None,
                None, user_input.extra_system_prompt,
            )
        except conversation.ConverseError as error:
            return error.as_conversation_result()
        tools = format_tools(chat_log.llm_api)
        # The finance tool is this integration's own, so Home Assistant must not run it: its calls are marked
        # external and answered here.
        finance_database = valid_database(self.entry.options.get(CONF_FINANCE))
        if finance_database:
            tools = [*tools, {**FINANCE_TOOL, "strict": False}]
        used_finance = False
        response = intent.IntentResponse(language=user_input.language)
        text = ""
        question = getattr(user_input, "text", None)
        self._activity(state="thinking", question=question)
        spoken_in = None
        try:
            for _round in range(MAX_TOOL_ROUNDS):
                reply = await self.runtime.client.respond(to_input(chat_log.content, user_input.language), tools)
                calls = [llm.ToolInput(id=c["id"], tool_name=c["name"], tool_args=c["arguments"],
                                       external=c["name"] == FINANCE_TOOL_NAME)
                         for c in reply["calls"]]
                text = reply["text"]
                async for _result in chat_log.async_add_assistant_content(conversation.AssistantContent(
                    agent_id=self.entity_id, content=text or None, tool_calls=calls or None,
                    native=reply["reasoning"] or None,
                )):
                    pass
                for call in calls:
                    if call.external:
                        used_finance = True
                        chat_log.async_add_assistant_content_without_tools(conversation.ToolResultContent(
                            agent_id=self.entity_id, tool_call_id=call.id, tool_name=call.tool_name,
                            result=llm.ToolResult(data=await run_finance_tool(
                                self.hass, finance_database, json.dumps(call.tool_args)))))
                if not calls:
                    break
            else:
                raise ProviderError("The agent used too many tool rounds; stopped")
            # An answer about the finances stays in the chat: never on a speaker.
            spoken_in = None if used_finance else await self._speak_elsewhere(text, user_input)
            response.async_set_speech(self._played_note(spoken_in, user_input) if spoken_in else text)
        except (AuthenticationError, ProviderError, ValueError) as error:
            text = str(error)
            response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, text)
        if used_finance:  # nor in the Conversation sensor, its history or the conversations on the TV
            question, shown = "Økonomi", "Svaret står kun i chatten."
        else:
            shown = text
        self._activity(state="idle", question=question, answer=shown, speaker=spoken_in,
                       answered_at=dt_util.utcnow().isoformat())
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id,
            continue_conversation=chat_log.continue_conversation,
        )

    def _activity(self, **values):
        if hasattr(self.runtime, "set_activity"):
            self.runtime.set_activity(**values)

    @staticmethod
    def _played_note(name, user_input):
        return f"Svaret afspilles i {name}." if (user_input.language or "da").startswith("da") else f"Playing the reply in {name}."

    async def _speak_elsewhere(self, text, user_input):
        """Announce the reply on the chosen speaker; returns the speaker's name when it played."""
        chooser = getattr(self.runtime, "reply_speaker", None)
        target = chooser.target() if chooser else None
        if not target or not text:
            return None
        name, entity_id = target
        volume = getattr(self.runtime, "reply_volume", None)
        volume = volume.fraction() if volume else ANNOUNCE_VOLUME
        try:
            media = tts.generate_media_source_id(self.hass, text, engine=tts_engine(self.hass))
            await self.hass.services.async_call("media_player", "play_media", {
                "entity_id": entity_id, "media_content_id": media, "media_content_type": "music",
                "announce": True, "extra": {"volume": volume},
            }, blocking=True, context=getattr(user_input, "context", None))
        except (HomeAssistantError, ValueError) as error:
            _LOGGER.warning("Reply could not be played on %s: %s", entity_id, error)
            return None
        return name
