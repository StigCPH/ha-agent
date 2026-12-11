"""Whether Jarvis live speaks first when a conversation starts."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import HAEntity

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([LiveGreeting(entry)])

class LiveGreeting(HAEntity, SwitchEntity, RestoreEntity):
    _attr_name = "Live greeting"
    _attr_icon = "mdi:hand-wave"

    def __init__(self, entry):
        self._configure(entry, "live_greeting")
        self._attr_is_on = True
        self.runtime.live_greeting = self

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in ("on", "off"):
            self._attr_is_on = last.state == "on"

    async def async_turn_on(self, **kwargs):
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        self._attr_is_on = False
        self.async_write_ha_state()
