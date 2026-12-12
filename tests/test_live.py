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

def test_transcription_knows_the_household_names():
    config = session_config("d", "i", [], "marin", "gpt-4o-transcribe", ["Louise", "Gulvlampe"])
    transcription = config["audio"]["input"]["transcription"]
    assert transcription["prompt"].startswith("Jarvis, start en ny samtale")
    assert transcription["model"] == "gpt-4o-transcribe"
    assert transcription["prompt"].endswith("Louise, Gulvlampe")

def test_push_to_talk_leaves_turns_to_the_page_and_whisper_is_the_default():
    config = session_config("d", "i", [], push_to_talk=True)
    assert config["audio"]["input"]["turn_detection"] is None
    assert config["audio"]["input"]["transcription"]["model"] == "whisper-1"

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

class FakeRegistry:
    def __init__(self, entries):
        self.entries, self.updates = entries, []
    def async_get(self, entity_id):
        return self.entries.get(entity_id)
    def async_update_entity(self, entity_id, **changes):
        self.updates.append((entity_id, changes))

def alias_world(monkeypatch, exposed=("device_tracker.lgb",)):
    import custom_components.ha_agent.live as live
    states = [NS(entity_id="device_tracker.lgb", name="LGB Galaxy S22+"), NS(entity_id="light.tv", name="Tv lampe")]
    registry = FakeRegistry({s.entity_id: NS(aliases={"Mobil"} if s.entity_id == "device_tracker.lgb" else set()) for s in states})
    monkeypatch.setattr(live.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(live, "async_should_expose", lambda hass, assistant, entity_id: entity_id in exposed)
    return live, NS(states=NS(async_all=lambda: states)), registry

def test_alias_is_added_to_the_one_exposed_match(monkeypatch):
    live, hass, registry = alias_world(monkeypatch)
    result = live.add_alias(hass, "lgb galaxy s22+", "Louises telefon")
    assert result["success"] and registry.updates == [("device_tracker.lgb", {"aliases": {"Mobil", "Louises telefon"}})]

def test_alias_refuses_hidden_unknown_or_taken_names(monkeypatch):
    live, hass, registry = alias_world(monkeypatch)
    assert "error" in live.add_alias(hass, "Tv lampe", "Lampen")  # not exposed
    assert "error" in live.add_alias(hass, "LGB Galaxy S22+", "mobil")  # already taken
    assert "error" in live.add_alias(hass, "LGB Galaxy S22+", " ")
    assert registry.updates == []


def test_live_log_keeps_trimmed_entries_and_skips_junk():
    from collections import deque
    from custom_components.ha_agent.live import add_log_entries
    log = deque(maxlen=3)
    added = add_log_entries(log, [{"t": "a", "kind": "press", "detail": "x" * 500, "net": "wifi/4g"}, "junk",
                                  {"kind": "release"}, {"kind": "stop"}, {"kind": "start"}], "now")
    assert len(added) == 4 and [e["kind"] for e in log] == ["release", "stop", "start"]
    assert len(added[0]["detail"]) == 300 and added[1]["detail"] is None and added[0]["received"] == "now"

def test_own_instructions_saved_on_the_dashboard_replace_the_older_fields():
    from custom_components.ha_agent.live import _own_instructions
    runtime = NS(instructions=None, live_instructions=NS(native_value="Kort"),
                 entry=NS(options={"live_instructions_long": "Linje 1\nLinje 2"}))
    assert _own_instructions(runtime) == "Linje 1\nLinje 2\n\nKort"
    runtime.instructions = "  Kald mig Stig.\nSvar kort.  "
    assert _own_instructions(runtime) == "Kald mig Stig.\nSvar kort."
    runtime.instructions = ""
    assert _own_instructions(runtime) == ""
