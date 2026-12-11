import json
from types import SimpleNamespace as NS

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ha_agent.live import realtime_base, run_tool, session_config

class FakeApi:
    def __init__(self, result=None, error=None):
        self.tools = [NS(name="HassTurnOn"), NS(name="GetLiveContext")]
        self.calls, self.result, self.error = [], result or {"success": True}, error

    async def async_call_tool(self, tool_input):
        self.calls.append((tool_input.tool_name, tool_input.tool_args))
        if self.error:
            raise self.error
        return self.result

def test_realtime_base_follows_the_foundry_resource():
    assert realtime_base("https://res-1.services.ai.azure.com/api/projects/p") == "https://res-1.openai.azure.com"
    with pytest.raises(ValueError):
        realtime_base("https://example.com/api/projects/p")

def test_session_config_is_danish_with_tools_and_server_turn_detection():
    config = session_config("closing-gpt-realtime-2.1-mini", "Du er Jarvis", [{"type": "function", "name": "HassTurnOn"}])
    assert config["model"] == "closing-gpt-realtime-2.1-mini" and config["tools"][0]["name"] == "HassTurnOn"
    assert config["audio"]["input"]["transcription"]["language"] == "da"
    assert config["audio"]["input"]["turn_detection"]["type"] == "server_vad"

@pytest.mark.asyncio
async def test_offered_tool_runs_with_parsed_arguments():
    api = FakeApi(result={"success": True, "when": NS})
    result = await run_tool(api, "HassTurnOn", '{"name": "Køkken"}')
    assert api.calls == [("HassTurnOn", {"name": "Køkken"})]
    assert result["success"] is True and isinstance(result["when"], str)

@pytest.mark.asyncio
async def test_unknown_tool_or_missing_api_is_refused_and_never_run():
    api = FakeApi()
    assert "not offered" in (await run_tool(api, "ha_result", "{}"))["error"]
    assert "not offered" in (await run_tool(None, "HassTurnOn", "{}"))["error"]
    assert api.calls == []

@pytest.mark.asyncio
async def test_bad_arguments_and_tool_errors_come_back_as_errors():
    api = FakeApi()
    assert "error" in await run_tool(api, "HassTurnOn", "not json")
    assert "error" in await run_tool(api, "HassTurnOn", "[1]")
    assert api.calls == []
    failing = FakeApi(error=HomeAssistantError("Ukendt område"))
    assert (await run_tool(failing, "HassTurnOn", "{}")) == {"error": "Ukendt område"}

def test_session_voice_is_chosen_or_falls_back_to_marin():
    assert session_config("d", "i", [], "coral")["audio"]["output"]["voice"] == "coral"
    assert session_config("d", "i", [], "nope")["audio"]["output"]["voice"] == "marin"
