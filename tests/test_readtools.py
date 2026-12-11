"""Tests for Jarvis' read-only tools."""

import json
from types import SimpleNamespace

import pytest

from custom_components.ha_agent import readtools


class FakeStates:
    def __init__(self, states):
        self._states = states

    def async_all(self, domain):
        return [s for s in self._states if s.entity_id.startswith(domain + ".")]

    def get(self, entity_id):
        return next((s for s in self._states if s.entity_id == entity_id), None)


def state(entity_id, name, value, **attributes):
    return SimpleNamespace(entity_id=entity_id, name=name, state=value, attributes=attributes)


def fake_hass(*states, component=None):
    from homeassistant.components.automation import DATA_COMPONENT
    return SimpleNamespace(states=FakeStates(list(states)), data={DATA_COMPONENT: component} if component else {})


def test_automations_lists_names_and_shows_config_for_a_narrow_search():
    entity = SimpleNamespace(raw_config={"description": "Sluk stuen", "triggers": [{"at": "23:00"}], "id": "x"})
    component = SimpleNamespace(get_entity=lambda entity_id: entity)
    hass = fake_hass(state("automation.sluk_stuen", "Sluk stuen", "on"),
                     state("automation.morgen", "Morgenlys", "off"), state("light.stue", "Stue", "on"),
                     component=component)
    everything = readtools.automations(hass, {})
    assert everything["total"] == 2 and all("config" not in a for a in everything["automations"])
    narrow = readtools.automations(hass, {"search": "stuen"})
    assert narrow["total"] == 1 and "23:00" in narrow["automations"][0]["config"]
    assert '"id"' not in narrow["automations"][0]["config"]


@pytest.mark.asyncio
async def test_read_tool_errors_come_back_as_data():
    hass = fake_hass()
    result = await readtools.run_read_tool(hass, "JarvisHistory", "not json", lambda h, n: [], lambda e: True)
    assert "error" in result


@pytest.mark.asyncio
async def test_history_refuses_unknown_and_ambiguous_devices():
    hass = fake_hass(state("sensor.a", "Temp A", "20"), state("sensor.b", "Temp B", "21"))
    none = await readtools.run_read_tool(hass, "JarvisHistory", json.dumps({"name": "x"}), lambda h, n: [], None)
    assert "No device" in none["error"]
    many = await readtools.run_read_tool(hass, "JarvisHistory", json.dumps({"name": "temp"}),
                                         lambda h, n: ["sensor.a", "sensor.b"], None)
    assert many["candidates"] == ["Temp A", "Temp B"]


def test_hours_are_clamped():
    assert readtools._hours({"hours": 999}, 24, 168) == 168
    assert readtools._hours({"hours": "x"}, 24, 168) == 24
    assert readtools._hours({}, 12, 72) == 12
