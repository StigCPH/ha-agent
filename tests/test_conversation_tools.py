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
