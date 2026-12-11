"""Persistent school-plan preview."""
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.const import EntityCategory
from .const import ACTIVITY_SIGNAL, DOMAIN, SIGNAL
from .entity import HAEntity

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([SchoolPlanSensor(entry), ConversationSensor(entry), TvLinkSensor(entry)])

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

class TvLinkSensor(HAEntity, SensorEntity):
    """The secret address of Jarvis' TV canvas, for setting up the TV app."""
    _attr_name = "TV link"
    _attr_icon = "mdi:television-guide"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False
    def __init__(self, entry):
        self._configure(entry, "tv_link")
    @property
    def native_value(self):
        return "ready" if self.hass.data.get(DOMAIN + "_tv") else "starting"
    @property
    def extra_state_attributes(self):
        canvas = self.hass.data.get(DOMAIN + "_tv")
        return {"path": f"/api/ha_agent/tv?key={canvas.key}"} if canvas else {}
