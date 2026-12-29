# v0.21.0

- The finance tool is also offered in the written conversation (Assist), so a review of the household's
  finances can be asked for in text. The agent answers that tool itself; Home Assistant's Assist tools work as
  before beside it.
- An answer that used the finance tool stays in the chat: it is not played on the reply speaker, and the
  Conversation sensor and the conversations on the TV only show that it was about the finances.

# v0.20.0

- Jarvis live can read the household's finances when the option **Finance database** names a database on the
  recorder's connection. The new read-only tool `JarvisFinance` reads only that database's `jarvis_*` views
  (postings, categories, recurring expenses, accounts, month-end balances), so the owner of the database
  decides what Jarvis may see, for instance with names and account numbers taken out. It gives totals by
  month, category, shop, account or weekday, the single postings behind them, budget, fixed expenses and
  balances. It writes nothing.
- The thought bubble on the TV only says that Jarvis looks at the finances, not what was asked.

# v0.19.0

- Talking to Jarvis on the TV is a conversation now: tap the orb once and just talk, no holding. Azure
  hears when you have finished. While Jarvis speaks from the TV the phone's microphone is off (the phone
  cannot cancel the echo of another speaker), and it opens again shortly after he stops: 0.8 s direct,
  1.6 s via Home Assistant. Touch the orb to interrupt him and talk at once. When he answers on the phone
  itself, the microphone stays open all the time.
- The old way is still there: `tv_talk: hold` on the card.

# v0.18.5

- "Start en ny samtale" is an instruction, not part of the new conversation: that exchange is left out,
  also from the TV while Jarvis answers it, and the conversation takes its title from what is said next.
- The transcription knows Jarvis' own commands (new conversation, old conversations, close windows,
  presentations), so they are written down as said.

# v0.18.4

- A presentation from an earlier question is cleared as soon as Jarvis starts looking something up for a
  new question, and also when the talk moves on to something else.
- While Jarvis thinks, the TV stays on the thinking view, also over windows and presentations, so you
  follow along there.
- Long sentences under a presentation are shown a piece at a time, following his voice, instead of being
  cut off after two lines; outside presentations the end of a long answer is shown.

# v0.18.3

- One conversation going on: the one on the TV is the one Jarvis is in. A new live session within half an
  hour carries on from it (Jarvis gets what was said and does not say hello again).
- Opening an earlier conversation (◀ or "vis mine gamle samtaler") continues it: what you say next belongs
  to it, and Jarvis knows what was said. Back on the remote returns to the conversation from before.
- "Start en ny chat" (or "ny samtale") starts a fresh conversation and clears the screen.

# v0.18.2

- Map zoom: ▲ ▼ on the remote zoom the map in and out while it is open; a new map starts where everyone fits.
- Windows close when the talk moves on: if you ask about something else and Jarvis does not use the screen,
  the map, camera or other windows close by themselves (they stay when the question or answer is about them).
  They are kept under "back".
- History works again for named devices: JarvisHistory and JarvisLogbook failed for every device by name.
  History now reaches 30 days and can search ("contains"), so "when was Louise last in Denmark?" finds the
  last address in Denmark. Names are matched more loosely and ambiguous ones come back as choices.
- The TV chat view shows only Jarvis' orb beside the conversation; on the TV the clock and status used to
  land on top of his name.

# v0.18.1

- Instructions on the dashboard again, now with several lines: the new card `custom:jarvis-instructions-card`
  is a multi-line box (up to 2000 characters) with a Save button (or Ctrl+S). It is saved on its own, so
  saving does not restart the integration or end a conversation. It starts with what you had in the
  options field and the short field; the short field is emptied on the first save, and the options field
  is gone again.

# v0.18.0

- Map on the TV: "vis Louise på et kort" (or several people, or "alle") shows where they are on a dark
  live map, with address, battery, distance from home and the way they went the last 6 hours. It follows
  them while it is open.
- The conversation on the TV: Jarvis moves to the side and the exchanges stand as speech bubbles, newest
  at the bottom; what he says lights up as he says it. ▲ ▼ on the remote scroll back through it.
- Earlier conversations: half an hour of quiet starts a new one, and they are kept across restarts.
  ◀ on the remote, or "vis mine gamle samtaler", shows the five latest as cards; choose with ◀ ▶ and OK,
  or say "nummer to". Jarvis can read them and open them himself.
- Longer instructions: Settings → Devices & services → Jarvis → Configure has a multi-line instructions
  field (up to 2000 characters). The short dashboard field still works and is added after it.
- Steadier voice through Home Assistant on mobile data: the TV waits a little longer when the network
  lags, and short pauses between words are kept.

# v0.17.0

- Jarvis on the TV over mobile data: when the phone cannot reach the TV directly (not on the home
  wifi, or the wifi drops mid-call), his voice goes to the TV through Home Assistant instead of
  falling back to the phone's speaker. A little later, but it stays on the TV.
- Where the voice goes, discreetly: the phone shows "📺 Tv · direkte · wifi", "📺 Tv · via Home
  Assistant · mobil" or "📱 Jarvis svarer på telefonen"; the TV's top line shows every phone talking
  through it (name, direct or via HA, wifi or mobile), so several in the family can be told apart.
- Lost connection on the TV: instead of the browser's error page, a screen that says so, counts down
  to the next try (10 s, 20 s, 40 s, then every minute) and tries at once on OK. It only reloads once
  Home Assistant has fully started. The TV app's start page does the same (new app build).

# v0.16.1

- TV: what Jarvis says sits at the bottom with room for the TV's edge; a long sentence grows
  upwards instead of being cut off at the bottom.

# v0.16.0

- Thought bubbles on the TV: while Jarvis looks things up (Wikipedia, pictures for a presentation,
  history, logbook, automations, the house's state, the plan of a presentation), each lookup appears
  as a bubble around him in the middle, one at a time and 2-3 at once: amber while he works, ✓ and a
  thumbnail when found. When he is done they are pulled into him and the screen comes back.
- Presentations follow his voice better: when he stops talking, the TV catches up to the last
  chapter he reached; a chapter also starts when he says its title; a fact only appears when he
  says its cue or its value (no more facts he never mentions); the full answer no longer fills the
  subtitle after he has finished.

# v0.15.0

- A new look on the TV: dark glass, thin cyan lines and corner brackets, a time line at the top
  and Jarvis small at the bottom left with what he says. No more grid: the first window is in
  focus, the others wait smaller at the left.
- "Aktivt" at the top right shows what plays in the house (exposed media players), e.g. Spotify
  and the playlist.
- Presentations (JarvisPresent): asked to tell about something, Jarvis plans the chapters in one
  call, each with a real picture, a big number, a time line and up to three facts. The TV follows
  his voice: a chapter starts when he says its first words, a fact pops out when he says its cue,
  and the chapter before slides back into the dark. Under it, only the sentence he is at. The
  remote's ◀ ▶ moves between chapters, Back ends the presentation.
- Pictures for presentations are looked up while he starts talking: films, series and actors
  from TMDB (new option: TMDB API key or read access token), everything else from Wikimedia.

# v0.14.1

- Connection log for Jarvis live: the phone records presses and releases (with how long you held),
  connection states to Azure and the TV, network changes (wifi/mobile), Home Assistant reconnects,
  what was heard and how long the answer took. Sent in batches, also after being offline;
  read with the admin command ha_agent/live/log/read. Stops and failures also go to the HA log.
- Holding the orb is steadier: the finger stays captured by the orb, so sliding a little off its
  edge no longer counts as letting go.
- A short connection drop (e.g. wifi to mobile data) gets 6 seconds to recover before the
  conversation ends.

# v0.14.0

- Pictures look like pictures: Jarvis asks Wikimedia Commons for a striking photo of the topic
  (in English, e.g. "sun plasma" for fusion). Photos come before diagrams; Wikipedia's own figure
  is only the fallback.
- Follow the conversation on the TV: the last three questions and answers sit faintly at the top
  left of the home screen, and "vis vores samtale" opens the whole conversation as a window.

# v0.13.1

- TV mode is real push to talk: holding the orb always means you talk. Pressing
  it stops Jarvis at once, even mid-sentence, and he answers when you let go.
- A small ■ button next to ↻ stops what Jarvis is saying. In TV mode both sit
  at the top right, away from the phone's menu bar.
- The text of what you said shows again (whisper-1 first; gpt-4o-transcribe
  delivered no text), still with the household names as hints.

# v0.13.0

- Jarvis can show what he explains on the TV: a picture from Wikipedia with a
  few short points (the one he talks about lights up), the Wikipedia article
  with the sentence he reads marked, or a gallery of up to four pictures.
- With windows open the orb sits small in the bottom right corner, next to a
  bar with what Jarvis does (LYTTER, TÆNKER, TALER) and what he says.
- Back and home: "tilbage" or "hjem" to Jarvis, or the TV remote. Left/right
  shows what was on screen before, OK opens it and Back goes back.

# v0.12.5

- The text shown for what you said uses gpt-4o-transcribe (whisper-1 if the
  resource refuses it) and knows the names of the people in the house and the
  exposed devices, so "Louise" no longer turns into another word.
- The END button in TV mode sits at the top left, away from the phone's own menu bar.

# v0.12.4

- The orb moves by time, not by frames: a 120 Hz phone no longer spins it
  several times faster than the TV, and it is a little calmer everywhere.
- On the TV the orb follows the loudness of Jarvis' voice while he speaks.

# v0.12.3

- TV mode falls back to the phone's speaker, with a reason, when the phone cannot
  reach the TV (for example on mobile data instead of the home wifi).

# v0.12.2

- The TV page reloads only once Home Assistant answers again, so a restart no
  longer leaves the TV stuck on the browser's "page not found".

# v0.12.1

- Jarvis' voice reaches a 2019 Samsung TV: the TV page uses the old "addstream"
  event and drops an SDP line its browser cannot parse (tested against the TV).

# v0.12.0

Talk to Jarvis on the TV with the phone as microphone:

- The Jarvis card has a TV mode (`tv: true`, `tv_player: media_player.<your tv>`).
  The first tap starts the live conversation and opens the Jarvis app on the TV
  if it is not running; then hold the orb to talk. Jarvis' voice plays on the TV,
  over the home network (WebRTC phone -> TV, signalled through Home Assistant).
- The microphone is only on while you hold the orb, so Jarvis does not hear
  himself from the TV. If the TV does not answer, the voice falls back to the phone.

# v0.11.2

TV canvas on older TV browsers (Samsung 2019, Tizen 5):

- The orb card and the canvas page use only 2017-level JavaScript and CSS a TV
  understands (no optional chaining, object spread, inset or clamp-only sizes;
  a fallback when ResizeObserver is missing), so the orb shows and window titles
  no longer overlap the text.
- Value windows show the temperature of weather entities and thermostats
  (from their attributes), with a curve.

# v0.11.1

The release package now includes the TV canvas page (www/tv.html); v0.11.0
answered the canvas address with an error.

# v0.11.0

Jarvis' TV canvas: a full-screen page Jarvis owns, for a TV.

- /api/ha_agent/tv?key=<secret> shows the orb, which follows a live conversation
  on the phone (mood and text), and up to four windows Jarvis opens and closes
  with the new JarvisScreen tool.
- Window kinds: camera (live picture, still images if the stream fails), value
  (a device's value, big, with a curve of the last six hours that keeps updating)
  and note (text Jarvis writes). New kinds can be added.
- The TV needs no login: the secret key is in the diagnostic sensor "TV link".
  Cameras go through Home Assistant's camera proxy with short-lived tokens;
  values only for devices exposed to Assist.
- The live card reports its mood and text as it changes, so other screens follow.

# v0.10.1

Manifest lists automation, logbook and recorder as after-dependencies (used by
the read-only tools from v0.10.0).

# v0.10.0

Jarvis live can read the home's past and setup, read-only:

- JarvisHistory: how one exposed device changed over the last hours or days.
- JarvisLogbook: what happened and what caused it (automation, person, service),
  for exposed devices.
- JarvisAutomations: the automations, on/off and last run; with a search word
  also what they react to and do.

When Jarvis cannot answer or do something, it offers to put it on the
"Opgaver til Claude" list itself.

# v0.9.2

Jarvis live hands bigger Home Assistant changes (new automations, dashboards,
setup) to Claude: it adds a self-contained task to the to-do list "Opgaver til
Claude" instead of trying them itself.

# v0.9.1

- The greeting is given your own instructions directly, so they are followed
  from the first words.
- Live volume: the voice keeps playing while the phone's audio engine starts,
  then switches to the amplified path; the card shows "lyd ×2.0" when amplified.
- A dropped connection ends the conversation (closed channel, lost network, or
  leaving the page), and one tap on a dead conversation starts a new one.

# v0.9.0

- **Live instructions** text (up to 255 characters): your own instructions for
  Jarvis live, added from the next conversation.
- **Live greeting** switch (on by default): Jarvis speaks first when a live
  conversation starts, following your instructions.
- Jarvis live can give an exposed device an extra name when you ask
  ("call the LGB phone Louise's phone"); it refuses names that are taken and
  devices it cannot see.

# v0.8.2

New **Live volume** number (50–400 %, default 200 %): Jarvis live's voice is
amplified in the card, so it can be louder than the phone alone. Changes apply
during a conversation. **Reply volume** still only sets Sonos replies.

# v0.8.1

- Jarvis live is heard on phones: the speaker starts inside the tap, as Android
  and iOS require.
- Long answers scroll to the newest words and use a smaller font; Jarvis is told
  to answer in one or two sentences and that it is a voice conversation.

# v0.8.0

- New **Live voice** select: the voice Jarvis live speaks with (default marin).
- The Jarvis card shows its version and a small reload button in the corner.
- Tapping the orb opens Assist only when Jarvis live is off; a live failure is
  shown on the card instead, with Azure's reason.

# v0.7.0

**Jarvis live**: tap the orb for a free-flowing voice conversation through the
device's microphone and speaker, with your words and the answer shown as text
and the orb following the sound. Uses an Azure OpenAI realtime deployment (new
option **Realtime deployment**); Home Assistant runs every tool call through its
Assist API. Without that option the orb opens Assist as before.

# v0.6.0

Tap the Jarvis orb to talk: it opens Assist with the preferred pipeline and
starts listening (`pipeline_id` picks another; `tap_action` replaces it, and
`tap_action: {action: none}` turns it off for a TV). A hint under the orb says so.

## v0.5.0


New **Reply volume** number (10–100 %, default 60 %): how loud replies are
announced on the chosen reply speaker. It was fixed at 45 %.

## v0.4.0


Jarvis card: an animated orb for a dashboard or TV, shipped with the
integration and loaded in every dashboard automatically (`type:
custom:jarvis-card`). It shows whether the agent is idle, listening, thinking
or speaking, with the latest question and answer. A new **Conversation** sensor
gives the agent's state (idle/thinking), the latest question and answer, when it
was answered and on which speaker. Listening needs a voice satellite: set its
`assist_satellite` entity as the card's `satellite`.

## v0.3.0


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
