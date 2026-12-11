# HA

A Microsoft Foundry connection for Home Assistant with three entry points:

- A reusable **AI Task** entity for text and structured-data tasks.
- A **conversation** entity, optionally with Home Assistant control through Assist.
- Evidence-checked **school plan previews** from an existing Aula sensor.

The Foundry agent, Entra application and certificate can all be named **HA**.
The integration uses OAuth 2.0 client credentials with a local certificate.
Private keys remain in the configuration directory, outside the integration and
outside the release ZIP. Tokens are cached in memory and renewed automatically.

## First-test behavior

School-plan analysis separates homework, packing items, practical events and
informational notes. Every item carries a source quote, a date when established,
and a confidence flag. It does not infer homework from classroom reading alone.
Lunch, water bottles, trip bags and library books are included when supported by
the source. Related packing items are grouped for the same trip.

School-plan previews do not create reminders, calendar events or notifications.

## Installation

1. Install **StigCPH/ha-agent** through HACS as a custom integration repository.
2. Keep a private RSA application key and its matching X.509 certificate under a
   dedicated directory inside the HA configuration folder. Restrict key permissions.
3. Register the public certificate on a dedicated Entra application. Create its
   service principal and assign **Foundry Agent Consumer** only at the target
   agent scope; avoid project-wide management roles.
4. Create the Foundry prompt agent using `agent_instructions.txt` and the desired
   existing model deployment. Pin the agent endpoint to the reviewed version.
   Enable its Responses protocol with Microsoft Entra/RBAC authorization.
5. Add **HA** under Settings > Devices & services. Enter the project endpoint,
   tenant ID, application client ID, agent name and local key/certificate paths.
   Setup validates OAuth without submitting an AI inference task.
6. Optionally select an existing Aula sensor and current/next week. Automatic
   analysis is off by default.

The cloud agent uses its own stable endpoint:
`{project}/agents/{agent}/endpoint/protocols/openai/responses`.
Other agents and the project's management APIs are not needed at runtime.

## Testing a school plan

Press **Analyze weekplan**, or call `ha_agent.analyze_weekplan` with response
data enabled. The **School plan** sensor contains the preview's summary and items.
The source sensor must provide `ugeplan` and/or `ugeplan_next` attributes.

Unchanged successful source data is reused without another model request.
In-flight requests are deduplicated. Failed or uncertain attempts are retained
across restarts and are not replayed automatically. Review the outcome before
using `force: true` to explicitly submit another request. Existing good previews
remain visible when a later analysis fails.

Automatic analysis, if enabled, reacts to source changes and uses the same cache
and uncertainty guard. It does not send reminders.

## Other tasks

Select the **HA AI Task** entity in `ai_task.generate_data` actions, or select the
**HA** conversation entity in Assist. Structured AI Task results use the requested
schema. AI Task accepts text only and has no device-control tools.

## Controlling Home Assistant

Turn on **Control Home Assistant** under the integration's options (off by default).
The conversation agent then gets Home Assistant's Assist API: the exposed entities
and the built-in tools such as turning devices on and off. It sees and controls
only entities exposed to Assist (Settings > Voice assistants > Expose), so keep
that list short: every exposed entity is sent with each request. Only tools that
Home Assistant offered are accepted; any other tool call is refused and nothing is
executed. A turn stops after 10 tool rounds.

## Reply speaker

The **Reply speaker** select chooses where conversation replies are spoken.
"Telefon" answers on the asking device. Choosing a Sonos speaker announces each
reply there (a local Piper voice when installed, at the **Reply volume**, 60 % by default) and tells the
asking device only where it is playing, so a phone can be the microphone and a
room the loudspeaker. The setting applies to every reply from this agent.

## Jarvis card

The integration serves a dashboard card, `custom:jarvis-card`, and loads it in
every dashboard; nothing has to be installed. Put it alone in a panel view to
use a TV as Jarvis' face:

```yaml
type: custom:jarvis-card
entity: sensor.ha_conversation   # default
satellite: assist_satellite.x     # optional: shows "listening"
speaker: select.ha_reply_speaker  # default
name: JARVIS                      # default
pipeline_id: 01abc...             # optional: tapping the orb talks to this pipeline
mode: auto                        # auto (default), live or assist
```

Tapping the orb starts **Jarvis live** when a realtime deployment is set in the
options, otherwise it opens Assist and starts listening.

## Jarvis live

A free-flowing voice conversation in the card: you talk, see your words and the
answer as text, and can interrupt. It uses this device's microphone and speaker.
Set **Realtime deployment** in the options to an Azure OpenAI realtime deployment
(for example `gpt-realtime-2.1-mini`) in the same Foundry resource; the
integration's identity needs a data-plane role on it.

- The browser gets a short-lived key minted with the integration's certificate
  identity; no long-lived secret reaches the browser.
- The realtime model gets Home Assistant's Assist tools when **Control Home
  Assistant** is on. Every tool call is sent back to Home Assistant, which runs
  only tools its Assist API offers, for the signed-in user.
- Tap the orb again to end it; it also ends after 90 seconds without speech.
  Realtime audio is billed per use.

The card shows idle, thinking and speaking from the **Conversation** sensor,
and listening only when a voice satellite is set.

## Credentials and maintenance

The local certificate's expiry is a real lifecycle limit. Rotate its certificate
registration and local files before expiry, then reload the integration.
Reconfigure the connection through the UI when identifiers or file paths change.
Never publish key files, access tokens, actual school content or configuration
exports. Public regression cases use fictitious content.

## Development and releases

Use Python 3.14:
`python -m pip install -r requirements.test.txt`, then `python -m pytest -v`.

A release tests the exact reviewed commit, verifies that its tag matches the
committed manifest version, and packages only component source/assets.
HACS follows this repository's releases. The Aula data-source fork is independent.

Microsoft references:
- https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials
- https://learn.microsoft.com/en-us/azure/foundry/concepts/rbac-foundry
- https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/agent-endpoint-authorization

## Jarvis on the TV

Jarvis owns a full-screen canvas for a TV: the orb, which follows a live
conversation on the phone, and up to four windows (camera, value with a curve,
or a note) that Jarvis opens and closes when you ask. The canvas lives at the
address in the `path` attribute of the diagnostic sensor **TV link**; the key in
it is secret (it lets a screen watch the canvas and the cameras on it).

`tv-app/` is a small Samsung (Tizen) app that opens the canvas in full screen.
Build and install it with `tv-app/build.ps1` (needs Tizen Studio, a Samsung
certificate profile and the TV in developer mode). Its app id is
`JarvisTV01.Jarvis`.
