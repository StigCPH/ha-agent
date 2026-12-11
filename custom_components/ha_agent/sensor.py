"""Persistent school-plan preview."""
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from .const import ACTIVITY_SIGNAL, SIGNAL
from .entity import HAEntity

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([SchoolPlanSensor(entry), ConversationSensor(entry)])

class SchoolPlanSensor(HAEntity, SensorEntity):
    _attr_name = "School plan"
    _attr_icon = "mdi:clipboard-text-outline"
    _attr_should_poll = False
    def __init__(self, entry):
        self._configure(entry, "school_plan")
    @property
    def native_value(self):
        return len(self.runtime.preview.get("items", []))
    @property
    def extra_state_attributes(self):
        return {**self.runtime.preview, "preview_only": True,
                "pending_or_failed_attempts": len(self.runtime.attempts)}
    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL + self.entry.entry_id, self.async_write_ha_state,
        ))

class ConversationSensor(HAEntity, SensorEntity):
    """idle or thinking, with the latest question and answer, for the Jarvis card."""
    _attr_name = "Conversation"
    _attr_icon = "mdi:account-voice"
    _attr_should_poll = False
    def __init__(self, entry):
        self._configure(entry, "conversation_activity")
    @property
    def native_value(self):
        return self.runtime.activity.get("state", "idle")
    @property
    def extra_state_attributes(self):
        return {k: v for k, v in self.runtime.activity.items() if k != "state"}
    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(
            self.hass, ACTIVITY_SIGNAL + self.entry.entry_id, self.async_write_ha_state,
        ))
