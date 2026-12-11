"""Your own instructions for Jarvis live, editable from a dashboard."""
from homeassistant.components.text import TextEntity, TextMode
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import HAEntity

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([LiveInstructions(entry)])

class LiveInstructions(HAEntity, TextEntity, RestoreEntity):
    """Added to Jarvis live's instructions from the next conversation."""
    _attr_name = "Live instructions"
    _attr_icon = "mdi:script-text-outline"
    _attr_mode = TextMode.TEXT
    _attr_native_max = 255

    def __init__(self, entry):
        self._configure(entry, "live_instructions")
        self._attr_native_value = ""
        self.runtime.live_instructions = self

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state not in ("unknown", "unavailable"):
            self._attr_native_value = last.state[:255]

    async def async_set_value(self, value):
        self._attr_native_value = value
        self.async_write_ha_state()
