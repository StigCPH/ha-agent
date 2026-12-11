"""How loud replies are announced on the chosen speaker."""
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import PERCENTAGE

from .entity import HAEntity

DEFAULT_VOLUME = 60

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ReplyVolume(entry), LiveVolume(entry)])

class ReplyVolume(HAEntity, RestoreNumber):
    _attr_name = "Reply volume"
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 10
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, entry):
        self._configure(entry, "reply_volume")
        self._attr_native_value = DEFAULT_VOLUME
        self.runtime.reply_volume = self

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self._attr_native_value = last.native_value

    async def async_set_native_value(self, value):
        self._attr_native_value = value
        self.async_write_ha_state()

    def fraction(self):
        return round(self._attr_native_value / 100, 2)

class LiveVolume(HAEntity, RestoreNumber):
    """Gain the Jarvis card puts on the live voice; above 100 % it is louder than the device alone."""
    _attr_name = "Live volume"
    _attr_icon = "mdi:volume-plus"
    _attr_native_min_value = 50
    _attr_native_max_value = 400
    _attr_native_step = 25
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, entry):
        self._configure(entry, "live_volume")
        self._attr_native_value = 200

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self._attr_native_value = last.native_value

    async def async_set_native_value(self, value):
        self._attr_native_value = value
        self.async_write_ha_state()
