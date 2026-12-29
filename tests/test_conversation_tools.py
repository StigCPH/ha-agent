from types import SimpleNamespace as NS

import pytest
from homeassistant.helpers import llm

from custom_components.ha_agent.client import ProviderError, make_turn_request, parse_turn
from custom_components.ha_agent.conversation import HAConversation, to_input

TOOL = {"type": "function", "name": "HassTurnOn", "description": "Turn on", "parameters": {"type": "object"}, "strict": False}

def completed(*output):
    return {"status": "completed", "id": "resp_fake", "output": list(output), "usage": {}}

def call(name="HassTurnOn", args='{"name": "Kitchen"}', call_id="call_1"):
    return {"type": "function_call", "name": name, "arguments": args, "call_id": call_id}

def say(text):
    return {"type": "message", "content": [{"type": "output_text", "text": text}]}

def test_turn_request_offers_only_given_tools_and_lets_the_model_choose():
    body = make_turn_request([{"type": "message", "role": "user", "content": "Hej"}], [TOOL])
    assert body["input"][0] == {"type": "additional_tools", "role": "developer", "tools": [TOOL]}
    assert body["tool_choice"] == "auto" and "text" not in body and "tools" not in body

def test_turn_request_without_tools_is_plain():
    body = make_turn_request([{"type": "message", "role": "user", "content": "Hej"}], [])
    assert body["input"][0]["type"] == "message" and "tool_choice" not in body

def test_known_tool_call_is_returned_with_parsed_arguments():
    result = parse_turn(completed({"type": "reasoning", "id": "rs_1", "summary": []}, call()), {"HassTurnOn"})
    assert result["calls"] == [{"id": "call_1", "name": "HassTurnOn", "arguments": {"name": "Kitchen"}}]
    assert result["reasoning"] == [{"type": "reasoning", "id": "rs_1", "summary": []}]

def test_unknown_tool_is_refused_and_never_executed():
    with pytest.raises(ProviderError):
        parse_turn(completed(call(name="ha_result")), {"HassTurnOn"})

def test_invalid_tool_arguments_are_refused():
    for args in ("not JSON", "[1]"):
        with pytest.raises(ProviderError):
            parse_turn(completed(call(args=args)), {"HassTurnOn"})

def test_other_output_types_and_incomplete_turns_are_refused():
    with pytest.raises(ProviderError):
        parse_turn(completed({"type": "web_search_call"}), set())
    with pytest.raises(ProviderError):
        parse_turn({**completed(say("Hej")), "status": "incomplete"}, set())
    with pytest.raises(ProviderError):
        parse_turn(completed(say("  ")), set())

def test_chat_log_becomes_responses_items_with_tool_round_trip():
    tool_call = llm.ToolInput(id="call_1", tool_name="HassTurnOn", tool_args={"name": "Kitchen"})
    content = [
        NS(role="system", content="You control the house"),
        NS(role="user", content="Tænd køkkenet"),
        NS(role="assistant", content=None, tool_calls=[tool_call], native=[{"type": "reasoning", "id": "rs_1", "summary": []}]),
        NS(role="tool_result", tool_call_id="call_1", tool_result={"success": True}),
        NS(role="assistant", content="Køkkenet er tændt", tool_calls=None, native=None),
    ]
    items = to_input(content, "da")
    assert [i["type"] for i in items] == ["message", "message", "message", "reasoning", "function_call", "function_call_output", "message"]
    assert items[0]["role"] == "developer" and "da" in items[1]["content"]
    assert items[4]["call_id"] == items[5]["call_id"] == "call_1"

def test_history_is_cut_only_before_a_user_message():
    content = [NS(role="system", content="S")]
    for n in range(15):
        content += [NS(role="user", content=f"u{n}"), NS(role="assistant", content=f"a{n}", tool_calls=None, native=None)]
    items = to_input(content, "da")
    users = [i["content"] for i in items if i.get("role") == "user"]
    assert users[0] == "u5" and len(users) == 10 and items[0]["content"] == "S"

class FakeChatLog:
    def __init__(self, tools):
        self.content = [NS(role="system", content="")]
        self.conversation_id, self.continue_conversation = "c1", False
        self._tools, self.llm_api, self.executed = tools, None, []

    async def async_provide_llm_data(self, llm_context, api, prompt, extra):
        self.provided_api = api
        self.content[0] = NS(role="system", content="Assist prompt")
        self.content.append(NS(role="user", content="Tænd køkkenet"))
        if api:
            self.llm_api = NS(tools=self._tools, custom_serializer=None)

    async def async_add_assistant_content(self, content):
        self.content.append(content)
        for tool_input in content.tool_calls or []:
            self.executed.append(tool_input.tool_name)
            result = NS(role="tool_result", tool_call_id=tool_input.id, tool_result={"success": True})
            self.content.append(result)
            yield result

class FakeClient:
    agent = "HA"
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
    async def respond(self, items, tools):
        self.requests.append((items, tools))
        return parse_turn(self.replies.pop(0), {t["name"] for t in tools})

def entity(client, options):
    entry = NS(entry_id="e1", options=options, runtime_data=NS(client=client))
    conversation = HAConversation(entry)
    conversation.entity_id = "conversation.ha"
    return conversation

@pytest.mark.asyncio
async def test_turn_runs_assist_tool_and_speaks_the_final_answer():
    import probatio
    tools = [NS(name="HassTurnOn", description="Turn on", parameters=probatio.Schema({probatio.Optional("name"): str}))]
    client = FakeClient([completed(call()), completed(say("Køkkenet er tændt."))])
    chat_log = FakeChatLog(tools)
    user_input = NS(language="da", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    result = await entity(client, {"llm_hass_api": ["assist"]})._async_handle_message(user_input, chat_log)
    assert chat_log.provided_api == ["assist"] and chat_log.executed == ["HassTurnOn"]
    assert result.response.speech["plain"]["speech"] == "Køkkenet er tændt."
    assert client.requests[0][1][0]["name"] == "HassTurnOn"
    assert client.requests[0][1][0]["parameters"]["properties"] == {"name": {"type": "string"}}
    assert client.requests[1][0][-1]["type"] == "function_call_output"

@pytest.mark.asyncio
async def test_without_control_option_no_tools_are_offered():
    client = FakeClient([completed(say("Hej"))])
    chat_log = FakeChatLog([])
    user_input = NS(language="da", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    result = await entity(client, {})._async_handle_message(user_input, chat_log)
    assert chat_log.provided_api is None and client.requests[0][1] == []
    assert result.response.speech["plain"]["speech"] == "Hej"

from custom_components.ha_agent.select import DEVICE, speaker_names

def test_speaker_names_lists_enabled_sonos_players_by_room():
    entities = [
        NS(domain="media_player", platform="sonos", disabled_by=None, device_id="d1", name=None, original_name=None, entity_id="media_player.sonos_arc"),
        NS(domain="media_player", platform="sonos", disabled_by="user", device_id=None, name="Off", original_name=None, entity_id="media_player.off"),
        NS(domain="media_player", platform="cast", disabled_by=None, device_id=None, name="Cast", original_name=None, entity_id="media_player.cast"),
        NS(domain="media_player", platform="sonos", disabled_by=None, device_id=None, name=DEVICE, original_name=None, entity_id="media_player.phone_named"),
    ]
    devices = {"d1": NS(name_by_user=None, name="TV Stue")}
    assert speaker_names(entities, devices) == {
        "TV Stue": "media_player.sonos_arc", f"{DEVICE} (media_player.phone_named)": "media_player.phone_named"}

class FakeServices:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail
    async def async_call(self, domain, service, data, blocking, context):
        if self.fail:
            from homeassistant.exceptions import HomeAssistantError
            raise HomeAssistantError("offline")
        self.calls.append((domain, service, data))

def routed(client, services):
    conversation = entity(client, {})
    conversation.runtime.reply_speaker = NS(target=lambda: ("TV Stue", "media_player.sonos_arc"))
    conversation.hass = NS(services=services, states=NS(async_entity_ids=lambda domain: ["tts.piper"]))
    return conversation

@pytest.mark.asyncio
async def test_reply_is_announced_on_the_chosen_speaker(monkeypatch):
    from custom_components.ha_agent import conversation as module
    monkeypatch.setattr(module.tts, "generate_media_source_id", lambda hass, text, engine: f"media-source://tts/{engine}?message={text}")
    services = FakeServices()
    user_input = NS(language="da", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    result = await routed(FakeClient([completed(say("Lampen er slukket."))]), services)._async_handle_message(user_input, FakeChatLog([]))
    (domain, service, data), = services.calls
    assert (domain, service, data["entity_id"], data["announce"]) == ("media_player", "play_media", "media_player.sonos_arc", True)
    assert data["media_content_id"] == "media-source://tts/tts.piper?message=Lampen er slukket."
    assert result.response.speech["plain"]["speech"] == "Svaret afspilles i TV Stue."

@pytest.mark.asyncio
async def test_reply_falls_back_to_the_asking_device_when_the_speaker_fails(monkeypatch):
    from custom_components.ha_agent import conversation as module
    monkeypatch.setattr(module.tts, "generate_media_source_id", lambda hass, text, engine: "media-source://tts/x")
    user_input = NS(language="da", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    result = await routed(FakeClient([completed(say("Hej"))]), FakeServices(fail=True))._async_handle_message(user_input, FakeChatLog([]))
    assert result.response.speech["plain"]["speech"] == "Hej"

@pytest.mark.asyncio
async def test_activity_shows_thinking_then_the_full_answer_and_where_it_played(monkeypatch):
    from custom_components.ha_agent import conversation as module
    monkeypatch.setattr(module.tts, "generate_media_source_id", lambda hass, text, engine: "media-source://tts/x")
    conversation = routed(FakeClient([completed(say("Lampen er slukket."))]), FakeServices())
    seen = []
    conversation.runtime.set_activity = lambda **values: seen.append(values)
    user_input = NS(language="da", text="Er lampen tændt?", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    await conversation._async_handle_message(user_input, FakeChatLog([]))
    assert seen[0] == {"state": "thinking", "question": "Er lampen tændt?"}
    assert {k: seen[1][k] for k in ("state", "question", "answer", "speaker")} == {
        "state": "idle", "question": "Er lampen tændt?", "answer": "Lampen er slukket.", "speaker": "TV Stue"}
    assert seen[1]["answered_at"]

@pytest.mark.asyncio
async def test_reply_is_announced_at_the_chosen_volume(monkeypatch):
    from custom_components.ha_agent import conversation as module
    monkeypatch.setattr(module.tts, "generate_media_source_id", lambda hass, text, engine: "media-source://tts/x")
    services = FakeServices()
    conversation = routed(FakeClient([completed(say("Hej"))]), services)
    conversation.runtime.reply_volume = NS(fraction=lambda: 0.85)
    user_input = NS(language="da", extra_system_prompt=None, as_llm_context=lambda domain: NS(domain=domain))
    await conversation._async_handle_message(user_input, FakeChatLog([]))
    assert services.calls[0][2]["extra"] == {"volume": 0.85}


class ExternalChatLog(FakeChatLog):
    """Like Home Assistant's chat log: an external tool call is not run, its result is added by the agent."""

    async def async_add_assistant_content(self, content):
        self.content.append(content)
        for tool_input in content.tool_calls or []:
            if tool_input.external:
                continue
            self.executed.append(tool_input.tool_name)
            result = NS(role="tool_result", tool_call_id=tool_input.id, tool_result={"success": True})
            self.content.append(result)
            yield result

    def async_add_assistant_content_without_tools(self, content):
        self.content.append(content)

@pytest.mark.asyncio
async def test_finance_tool_is_answered_by_the_agent_and_its_answer_stays_in_the_chat(monkeypatch):
    from custom_components.ha_agent import conversation as module

    asked = []
    async def fake_finance(hass, database, arguments):
        asked.append((database, arguments))
        return {"postings": 2, "total": -300}
    monkeypatch.setattr(module, "run_finance_tool", fake_finance)
    client = FakeClient([completed(call(name="JarvisFinance", args='{"show": "totals"}')), completed(say("I brugte 300 kr."))])
    agent = entity(client, {"finance_database": "money"})
    agent.hass = None
    seen, spoken = [], []
    agent.runtime.set_activity = lambda **values: seen.append(values)
    async def speak(text, user_input):
        spoken.append(text)
        return "Stue"
    agent._speak_elsewhere = speak
    chat_log = ExternalChatLog([])
    result = await agent._async_handle_message(NS(text="Hvad brugte vi?", language="da", extra_system_prompt=None,
                                                  as_llm_context=lambda domain: None), chat_log)
    assert asked == [("money", '{"show": "totals"}')] and chat_log.executed == []
    assert [t["name"] for t in client.requests[0][1]] == ["JarvisFinance"]
    outputs = [i for i in client.requests[1][0] if i["type"] == "function_call_output"]
    assert outputs[0]["call_id"] == "call_1" and "-300" in outputs[0]["output"]
    assert result.response.speech["plain"]["speech"] == "I brugte 300 kr."
    assert spoken == [] and seen[-1]["question"] == "Økonomi" and "300" not in seen[-1]["answer"]

@pytest.mark.asyncio
async def test_without_a_finance_database_the_tool_is_not_offered():
    client = FakeClient([completed(say("Hej"))])
    agent = entity(client, {})
    agent.hass = None
    await agent._async_handle_message(NS(text="Hej", language="da", extra_system_prompt=None,
                                         as_llm_context=lambda domain: None), FakeChatLog([]))
    assert client.requests[0][1] == []
