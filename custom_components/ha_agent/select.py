"""Where the conversation agent speaks its replies: the asking device or a Sonos room."""
from homeassistant.components.select import SelectEntity
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import HAEntity
from .live import VOICE, VOICES

DEVICE = "Telefon"
SPEAKER_PLATFORM = "sonos"

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ReplySpeaker(entry), LiveVoice(entry)])

def speaker_names(entities, devices):
    """Display name -> media player entity, for enabled speakers of SPEAKER_PLATFORM."""
    speakers = {}
    for item in entities:
        if item.domain != "media_player" or item.platform != SPEAKER_PLATFORM or item.disabled_by:
            continue
        device = devices.get(item.device_id) if item.device_id else None
        name = (item.name or (device and (device.name_by_user or device.name))
                or item.original_name or item.entity_id)
        if name in speakers or name == DEVICE:
            name = f"{name} ({item.entity_id})"
        speakers[name] = item.entity_id
    return dict(sorted(speakers.items()))

class ReplySpeaker(HAEntity, SelectEntity, RestoreEntity):
    _attr_name = "Reply speaker"
    _attr_icon = "mdi:speaker-message"

    def __init__(self, entry):
        self._configure(entry, "reply_speaker")
        self.speakers = {}
        self._attr_options = [DEVICE]
        self._attr_current_option = DEVICE
        self.runtime.reply_speaker = self

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._refresh()
        last = await self.async_get_last_state()
        if last and last.state in self._attr_options:
            self._attr_current_option = last.state
        self.async_on_remove(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed))

    @callback
    def _registry_changed(self, _event):
        self._refresh()
        self.async_write_ha_state()

    @callback
    def _refresh(self):
        devices = dr.async_get(self.hass).devices
        self.speakers = speaker_names(er.async_get(self.hass).entities.values(), devices)
        self._attr_options = [DEVICE, *self.speakers]
        if self._attr_current_option not in self._attr_options:
            self._attr_current_option = DEVICE

    async def async_select_option(self, option):
        self._refresh()
        if option not in self._attr_options:
            raise ValueError(f"Unknown speaker: {option}")
        self._attr_current_option = option
        self.async_write_ha_state()

    def target(self):
        """(name, entity_id) of the chosen speaker, or None to answer on the asking device."""
        option = self._attr_current_option
        return (option, self.speakers[option]) if option in self.speakers else None

class LiveVoice(HAEntity, SelectEntity, RestoreEntity):
    """The voice Jarvis live speaks with; used from the next live conversation."""
    _attr_name = "Live voice"
    _attr_icon = "mdi:account-voice"
    _attr_options = VOICES

    def __init__(self, entry):
        self._configure(entry, "live_voice")
        self._attr_current_option = VOICE
        self.runtime.live_voice = self

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in VOICES:
            self._attr_current_option = last.state

    async def async_select_option(self, option):
        if option not in VOICES:
            raise ValueError(f"Unknown voice: {option}")
        self._attr_current_option = option
        self.async_write_ha_state()
