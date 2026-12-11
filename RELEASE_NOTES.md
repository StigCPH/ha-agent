# v0.3.0

New **Reply speaker** select: choose where the conversation agent speaks its
replies. "Telefon" (the default) answers on the asking device as before. Any
enabled Sonos speaker announces the reply instead, using a local Piper voice
when installed (otherwise the default text-to-speech) at 45 % volume, while the
asking device only hears where the reply is playing. If the speaker cannot play
it, the full reply is given on the asking device.

## v0.2.0


The conversation agent can control Home Assistant through its own Assist API.
Turn on **Control Home Assistant** in the integration's options; it is off by
default. The agent then sees and acts only on entities exposed to Assist, using
Home Assistant's built-in tools. Tool calls that Home Assistant did not offer are
refused and never executed. A turn stops after 10 tool rounds. Conversation
history is cut before a user message, never between a tool call and its result.

## v0.1.1

Use Foundry's forced data-result envelope for structured agent responses. Agent
endpoints reject text.format; arbitrary tool calls remain blocked and are never
executed. Added regression cases for the provider's actual protocol requirement.

## v0.1.0

Initial preview: certificate OAuth, reusable AI Task and conversation, evidence-based school-plan extraction, persistent caching and uncertain-attempt protection. No reminder delivery or device-control tools enabled.
